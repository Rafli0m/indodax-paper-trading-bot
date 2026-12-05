from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .config import Settings
from .domain import Candle, OrderBook, Signal, Ticker, utc_now_iso
from .exchange import MarketDataClient
from .execution import estimate_market_buy
from .paper import PaperBroker
from .repository import TradingRepository
from .risk import RiskManager
from .strategy import MarketSelector, ScalpingStrategy

logger = logging.getLogger(__name__)

_HOLD_SIGNAL_THROTTLE_SECONDS = 300.0
_SCAN_CONCURRENCY = 5


class TradingBot:
    def __init__(
        self,
        settings: Settings,
        repository: TradingRepository,
        market_data: MarketDataClient,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.market_data = market_data
        self.selector = MarketSelector(settings)
        self.strategy = ScalpingStrategy(settings)
        self.risk = RiskManager(settings)
        self.broker = PaperBroker(settings, repository)
        self._lifecycle_lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._last_hold_logged: dict[int, tuple[str, float]] = {}
        self.running = False
        self.last_cycle_at: str | None = None
        self.last_error: str | None = None

    async def start(self) -> dict[str, Any]:
        async with self._lifecycle_lock:
            if self.running and self._task and not self._task.done():
                return self.state()
            self.running = True
            self.last_error = None
            self._task = asyncio.create_task(self._run(), name="trading-bot-loop")
            return self.state()

    async def stop(self) -> dict[str, Any]:
        async with self._lifecycle_lock:
            self.running = False
            task = self._task
            self._task = None
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            return self.state()

    def state(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "exchange": self.settings.exchange,
            "mode": self.settings.trading_mode,
            "last_cycle_at": self.last_cycle_at,
            "last_error": self.last_error,
            "scan_interval_seconds": self.settings.scan_interval_seconds,
        }

    async def _run(self) -> None:
        while self.running:
            try:
                await self.run_once()
                await asyncio.sleep(self.settings.scan_interval_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Bot cycle failed")
                self.last_error = str(exc)
                await asyncio.sleep(min(self.settings.scan_interval_seconds, 10))

    async def run_once(self) -> None:
        candle_limit = max(30, self.settings.correlation_lookback + 1)
        candles_cache: dict[str, list[Candle]] = {}
        cycle_errors: list[str] = []

        await self._manage_open_positions(candles_cache, candle_limit, cycle_errors)
        await self._scan_for_entries(candles_cache, candle_limit, cycle_errors)
        self.repository.prune_signals(self.settings.signal_retention_limit)

        self.last_cycle_at = utc_now_iso()
        self.last_error = cycle_errors[-1] if cycle_errors else None

    async def _fetch_candles(
        self,
        symbol: str,
        limit: int,
        cache: dict[str, list[Candle]] | None = None,
    ) -> list[Candle]:
        if cache is not None and symbol in cache and len(cache[symbol]) >= limit:
            return cache[symbol][-limit:]

        if hasattr(self.market_data, "get_candles"):
            candles = await self.market_data.get_candles(symbol, limit=limit)
        else:
            closes = await self.market_data.get_closes(symbol, limit=limit)
            candles = [Candle(timestamp=idx * 60, close=close) for idx, close in enumerate(closes)]

        if cache is not None:
            cache[symbol] = candles
        return candles

    async def _manage_open_positions(
        self,
        candles_cache: dict[str, list[Candle]],
        candle_limit: int,
        cycle_errors: list[str],
    ) -> None:
        positions = self.repository.get_open_positions()
        active_ids = {int(pos["id"]) for pos in positions}
        for stale_id in list(self._last_hold_logged):
            if stale_id not in active_ids:
                self._last_hold_logged.pop(stale_id, None)

        for position in positions:
            position_id = int(position["id"])
            symbol = str(position["symbol"])
            try:
                book = await self.market_data.get_order_book(symbol)
                candles = await self._fetch_candles(symbol, candle_limit, candles_cache)
                closes = [candle.close for candle in candles]
                decision = self.strategy.exit_signal(position, book, closes)
                self.broker.mark_position(position, book, decision.reason)

                if decision.action == "sell":
                    refreshed = self.repository.get_position(position_id)
                    if refreshed and refreshed["status"] == "open":
                        self.broker.sell_market(refreshed, book, decision.reason)
                        self._last_hold_logged.pop(position_id, None)
                        self.repository.add_signal(
                            Signal(
                                symbol=symbol,
                                action="sell",
                                score=100,
                                reasons=[decision.reason],
                                metrics=decision.metrics,
                            )
                        )
                else:
                    self._log_hold_signal_throttled(position_id, symbol, decision.reason, decision.metrics)
            except Exception as exc:
                cycle_errors.append(f"{symbol}: {exc}")
                logger.exception("Position management failed for %s", symbol)

    def _log_hold_signal_throttled(
        self,
        position_id: int,
        symbol: str,
        reason: str,
        metrics: dict[str, Any],
    ) -> None:
        now = time.monotonic()
        previous = self._last_hold_logged.get(position_id)
        if previous is not None and previous[0] == reason and (now - previous[1]) < _HOLD_SIGNAL_THROTTLE_SECONDS:
            return
        self._last_hold_logged[position_id] = (reason, now)
        self.repository.add_signal(
            Signal(
                symbol=symbol,
                action="hold",
                score=50,
                reasons=[reason],
                metrics=metrics,
            )
        )

    async def _scan_for_entries(
        self,
        candles_cache: dict[str, list[Candle]],
        candle_limit: int,
        cycle_errors: list[str],
    ) -> None:
        open_positions = self.repository.get_open_positions()
        if len(open_positions) >= self.settings.max_open_positions:
            return

        tickers = await self.market_data.get_tickers()
        open_symbols = {str(position["symbol"]) for position in open_positions}
        candidates = [ticker for ticker in self.selector.select(tickers) if ticker.symbol not in open_symbols]
        if not candidates:
            return

        semaphore = asyncio.Semaphore(_SCAN_CONCURRENCY)

        async def evaluate(ticker: Ticker) -> tuple[Ticker, OrderBook, list[Candle], Signal] | None:
            async with semaphore:
                try:
                    book, candles = await asyncio.gather(
                        self.market_data.get_order_book(ticker.symbol),
                        self._fetch_candles(ticker.symbol, candle_limit, candles_cache),
                    )
                    closes = [candle.close for candle in candles]
                    signal = self.strategy.entry_signal(ticker, book, closes)
                    return ticker, book, candles, signal
                except Exception as exc:
                    cycle_errors.append(f"{ticker.symbol}: {exc}")
                    logger.exception("Entry scan failed for %s", ticker.symbol)
                    return None

        evaluated = await asyncio.gather(*(evaluate(ticker) for ticker in candidates))

        buy_candidates: list[tuple[Ticker, OrderBook, list[Candle], Signal]] = []
        for item in evaluated:
            if item is None:
                continue
            _, _, _, signal = item
            if signal.action == "buy":
                buy_candidates.append(item)
            else:
                self.repository.add_signal(signal)

        buy_candidates.sort(key=lambda item: item[3].score, reverse=True)

        for ticker, book, candles, signal in buy_candidates:
            open_positions = self.repository.get_open_positions()
            if len(open_positions) >= self.settings.max_open_positions:
                return
            if any(str(pos["symbol"]) == ticker.symbol for pos in open_positions):
                continue

            try:
                correlation_allowed, correlation_reason, correlation_metrics = await self._correlation_allows_entry(
                    ticker.symbol,
                    candles,
                    open_positions,
                    candles_cache=candles_cache,
                )
                if not correlation_allowed:
                    self.repository.add_signal(
                        Signal(
                            symbol=ticker.symbol,
                            action="watch",
                            score=signal.score,
                            reasons=[correlation_reason],
                            metrics={**signal.metrics, **correlation_metrics},
                        )
                    )
                    continue

                account = self.repository.get_account()
                decision = self.risk.can_open_position(
                    account,
                    open_positions,
                    signal,
                    self.repository.realized_pnl_today(self.settings.daily_timezone),
                )
                if not decision.allowed:
                    self.repository.add_signal(
                        Signal(
                            symbol=ticker.symbol,
                            action="watch",
                            score=signal.score,
                            reasons=[decision.reason],
                            metrics=signal.metrics,
                        )
                    )
                    continue

                fill = estimate_market_buy(self.settings, book, decision.notional)
                market_allowed, market_reason = self._market_buy_allows_entry(fill)
                if not market_allowed:
                    self.repository.add_signal(
                        Signal(
                            symbol=ticker.symbol,
                            action="watch",
                            score=signal.score,
                            reasons=[market_reason],
                            metrics={**signal.metrics, **fill.metrics("market_buy")},
                        )
                    )
                    continue

                self.broker.buy_market(signal, book, decision.notional, fill)
                self.repository.add_signal(
                    Signal(
                        symbol=signal.symbol,
                        action="buy",
                        score=signal.score,
                        reasons=signal.reasons,
                        metrics={**signal.metrics, **correlation_metrics, **fill.metrics("market_buy")},
                    )
                )
            except Exception as exc:
                cycle_errors.append(f"{ticker.symbol}: {exc}")
                logger.exception("Entry execution failed for %s", ticker.symbol)

    def _market_buy_allows_entry(self, fill) -> tuple[bool, str]:
        if not fill.complete:
            return False, "order book tidak cukup untuk market buy"

        if fill.market_impact_percent > self.settings.max_market_impact_percent:
            return (
                False,
                f"market impact buy terlalu besar ({fill.market_impact_percent:.2f}%)",
            )

        if fill.top_level_fill_percent < self.settings.min_top_level_fill_percent:
            return (
                False,
                f"top depth market buy terlalu tipis ({fill.top_level_fill_percent:.1f}%)",
            )

        return True, "market buy aman"

    async def _correlation_allows_entry(
        self,
        symbol: str,
        candidate_series: list[Candle] | list[float],
        open_positions: list[dict],
        *,
        candles_cache: dict[str, list[Candle]] | None = None,
    ) -> tuple[bool, str, dict[str, Any]]:
        if not open_positions:
            return True, "tidak ada posisi pembanding korelasi", {"max_entry_correlation": 0.0}

        candidate_candles = self._normalize_candles(candidate_series)
        min_sample_size = max(5, self.settings.correlation_lookback // 2)
        if len(candidate_candles) < min_sample_size + 1:
            return False, "data korelasi kandidat kurang", {"correlation_blocked": True}

        candle_limit = max(30, self.settings.correlation_lookback + 1)
        correlations: dict[str, float] = {}
        skipped_sparse: list[str] = []
        max_symbol = ""
        max_correlation = -1.0

        for position in open_positions:
            other_symbol = str(position["symbol"])
            if other_symbol == symbol:
                continue

            other_candles = await self._fetch_candles(other_symbol, candle_limit, candles_cache)
            aligned = self._aligned_returns(candidate_candles, other_candles)
            if aligned is None or len(aligned[0]) < min_sample_size:
                skipped_sparse.append(other_symbol)
                logger.warning(
                    "Insufficient aligned candles for correlation between %s and %s",
                    symbol,
                    other_symbol,
                )
                continue

            left_returns, right_returns = aligned
            correlation = self._pearson(left_returns, right_returns)
            correlations[other_symbol] = correlation
            if correlation > max_correlation:
                max_correlation = correlation
                max_symbol = other_symbol

        metrics: dict[str, Any] = {
            "correlation_blocked": False,
            "max_entry_correlation": max_correlation if correlations else 0.0,
            "max_correlation_symbol": max_symbol,
            "correlations": correlations,
            "correlation_skipped_symbols": skipped_sparse,
        }
        if correlations and max_correlation > self.settings.max_entry_correlation:
            metrics["correlation_blocked"] = True
            return (
                False,
                f"korelasi harga terlalu tinggi dengan {max_symbol} ({max_correlation:.2f})",
                metrics,
            )

        return True, "korelasi harga aman", metrics

    def _normalize_candles(self, series: list[Candle] | list[float]) -> list[Candle]:
        if not series:
            return []
        if isinstance(series[0], Candle):
            return list(series)  # type: ignore[arg-type]
        return [Candle(timestamp=idx * 60, close=float(value)) for idx, value in enumerate(series)]  # type: ignore[arg-type]

    def _aligned_returns(
        self,
        left: list[Candle],
        right: list[Candle],
    ) -> tuple[list[float], list[float]] | None:
        left_by_ts = {c.timestamp: c.close for c in left if c.close > 0}
        right_by_ts = {c.timestamp: c.close for c in right if c.close > 0}
        common_ts = sorted(set(left_by_ts).intersection(right_by_ts))
        window_ts = common_ts[-(self.settings.correlation_lookback + 1) :]
        if len(window_ts) < 2:
            return None

        left_returns: list[float] = []
        right_returns: list[float] = []
        for prev_ts, curr_ts in zip(window_ts, window_ts[1:]):
            l_prev, l_curr = left_by_ts[prev_ts], left_by_ts[curr_ts]
            r_prev, r_curr = right_by_ts[prev_ts], right_by_ts[curr_ts]
            if l_prev <= 0 or r_prev <= 0:
                continue
            left_returns.append((l_curr - l_prev) / l_prev)
            right_returns.append((r_curr - r_prev) / r_prev)

        return left_returns, right_returns

    def _pearson(self, left: list[float], right: list[float]) -> float:
        if len(left) != len(right) or not left:
            return 0.0

        left_mean = sum(left) / len(left)
        right_mean = sum(right) / len(right)
        numerator = sum((a - left_mean) * (b - right_mean) for a, b in zip(left, right))
        left_variance = sum((a - left_mean) ** 2 for a in left)
        right_variance = sum((b - right_mean) ** 2 for b in right)
        denominator = (left_variance * right_variance) ** 0.5
        if denominator <= 0:
            return 0.0
        return numerator / denominator
