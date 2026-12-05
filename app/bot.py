from __future__ import annotations

import asyncio
import logging
from typing import Any

from .config import Settings
from .domain import Signal
from .exchange import MarketDataClient
from .execution import estimate_market_buy
from .paper import PaperBroker
from .repository import TradingRepository
from .risk import RiskManager
from .strategy import MarketSelector, ScalpingStrategy

logger = logging.getLogger(__name__)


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
        self._task: asyncio.Task | None = None
        self.running = False
        self.last_cycle_at: str | None = None
        self.last_error: str | None = None

    async def start(self) -> dict[str, Any]:
        if self.running:
            return self.state()
        self.running = True
        self.last_error = None
        self._task = asyncio.create_task(self._run(), name="trading-bot-loop")
        return self.state()

    async def stop(self) -> dict[str, Any]:
        self.running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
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
        from .domain import utc_now_iso

        await self._manage_open_positions()
        await self._scan_for_entries()
        self.last_cycle_at = utc_now_iso()

    async def _manage_open_positions(self) -> None:
        positions = self.repository.get_open_positions()
        for position in positions:
            try:
                book = await self.market_data.get_order_book(position["symbol"])
                closes = await self.market_data.get_closes(position["symbol"])
                decision = self.strategy.exit_signal(position, book, closes)
                self.broker.mark_position(position, book, decision.reason)

                if decision.action == "sell":
                    refreshed = self.repository.get_position(int(position["id"]))
                    if refreshed and refreshed["status"] == "open":
                        self.broker.sell_market(refreshed, book, decision.reason)
                        self.repository.add_signal(
                            Signal(
                                symbol=position["symbol"],
                                action="sell",
                                score=100,
                                reasons=[decision.reason],
                                metrics=decision.metrics,
                            )
                        )
                else:
                    self.repository.add_signal(
                        Signal(
                            symbol=position["symbol"],
                            action="hold",
                            score=50,
                            reasons=[decision.reason],
                            metrics=decision.metrics,
                        )
                    )
            except Exception as exc:
                self.last_error = f"{position['symbol']}: {exc}"
                logger.exception("Position management failed for %s", position["symbol"])

    async def _scan_for_entries(self) -> None:
        open_positions = self.repository.get_open_positions()
        if len(open_positions) >= self.settings.max_open_positions:
            return

        tickers = await self.market_data.get_tickers()
        candidates = self.selector.select(tickers)

        for ticker in candidates:
            open_positions = self.repository.get_open_positions()
            if len(open_positions) >= self.settings.max_open_positions:
                return

            try:
                book = await self.market_data.get_order_book(ticker.symbol)
                closes = await self.market_data.get_closes(
                    ticker.symbol,
                    limit=max(30, self.settings.correlation_lookback + 1),
                )
                signal = self.strategy.entry_signal(ticker, book, closes)
                self.repository.add_signal(signal)

                if signal.action != "buy":
                    continue

                correlation_allowed, correlation_reason, correlation_metrics = await self._correlation_allows_entry(
                    ticker.symbol,
                    closes,
                    open_positions,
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
                    self.repository.realized_pnl_today(),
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
            except Exception as exc:
                self.last_error = f"{ticker.symbol}: {exc}"
                logger.exception("Entry scan failed for %s", ticker.symbol)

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
        candidate_closes: list[float],
        open_positions: list[dict],
    ) -> tuple[bool, str, dict[str, Any]]:
        if not open_positions:
            return True, "tidak ada posisi pembanding korelasi", {"max_entry_correlation": 0.0}

        candidate_returns = self._price_returns(candidate_closes)
        if candidate_returns is None:
            return False, "data korelasi kandidat kurang", {"correlation_blocked": True}

        correlations: dict[str, float] = {}
        max_symbol = ""
        max_correlation = -1.0
        for position in open_positions:
            other_symbol = str(position["symbol"])
            other_closes = await self.market_data.get_closes(
                other_symbol,
                limit=max(30, self.settings.correlation_lookback + 1),
            )
            other_returns = self._price_returns(other_closes)
            if other_returns is None:
                return False, f"data korelasi {other_symbol} kurang", {"correlation_blocked": True}

            sample_size = min(len(candidate_returns), len(other_returns))
            min_sample_size = max(5, self.settings.correlation_lookback // 2)
            if sample_size < min_sample_size:
                return False, "data korelasi kurang", {"correlation_blocked": True}

            correlation = self._pearson(
                candidate_returns[-sample_size:],
                other_returns[-sample_size:],
            )
            correlations[other_symbol] = correlation
            if correlation > max_correlation:
                max_correlation = correlation
                max_symbol = other_symbol

        metrics: dict[str, Any] = {
            "correlation_blocked": False,
            "max_entry_correlation": max_correlation,
            "max_correlation_symbol": max_symbol,
            "correlations": correlations,
        }
        if max_correlation > self.settings.max_entry_correlation:
            metrics["correlation_blocked"] = True
            return (
                False,
                f"korelasi harga terlalu tinggi dengan {max_symbol} ({max_correlation:.2f})",
                metrics,
            )

        return True, "korelasi harga aman", metrics

    def _price_returns(self, closes: list[float]) -> list[float] | None:
        if len(closes) < self.settings.correlation_lookback + 1:
            return None
        window = closes[-(self.settings.correlation_lookback + 1) :]
        returns: list[float] = []
        for previous, current in zip(window, window[1:]):
            if previous <= 0:
                return None
            returns.append((current - previous) / previous)
        return returns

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
