from __future__ import annotations

import math
from datetime import datetime, timezone

from .config import Settings
from .domain import ExitDecision, OrderBook, Signal, Ticker
from .execution import estimate_market_sell


class MarketSelector:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.blocked_suffixes = (
            "DOWN",
            "BULL",
            "BEAR",
            "3L",
            "3S",
            "4L",
            "4S",
            "5L",
            "5S",
        )
        self.blocked_bases = {
            "USDT",
            "USDC",
            "FDUSD",
            "TUSD",
            "BUSD",
            "USDP",
            "DAI",
            "USDE",
            "USD1",
            "IDRT",
            "IDRX",
            "BIDR",
            "PYUSD",
            "USDD",
            "FRAX",
            "EURC",
            "EURT",
            "XSGD",
            "RLUSD",
            "PAXG",
            "XAUT",
        }

    def _is_leveraged_base(self, base: str) -> bool:
        if base.endswith("UP") and len(base) >= 5:
            return True
        return any(base.endswith(suffix) and len(base) > len(suffix) for suffix in self.blocked_suffixes)

    def select(self, tickers: list[Ticker]) -> list[Ticker]:
        candidates = []
        for ticker in tickers:
            if not ticker.symbol.endswith(self.settings.quote_asset):
                continue
            base = ticker.symbol.removesuffix(self.settings.quote_asset)
            if self.settings.preferred_bases and base not in self.settings.preferred_bases:
                continue
            if base in self.settings.excluded_bases:
                continue
            if base in self.blocked_bases:
                continue
            if self._is_leveraged_base(base):
                continue
            if ticker.last_price <= 0 or ticker.quote_volume < self.settings.min_quote_volume:
                continue
            if abs(ticker.price_change_percent) > 35:
                continue
            candidates.append(ticker)

        return sorted(candidates, key=lambda item: item.quote_volume, reverse=True)[
            : self.settings.symbol_scan_limit
        ]


class ScalpingStrategy:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def entry_signal(self, ticker: Ticker, book: OrderBook, closes: list[float]) -> Signal:
        metrics = self._metrics(ticker, book, closes)
        reasons: list[str] = []

        if not book.is_valid:
            return Signal(ticker.symbol, "avoid", 0, ["order book kosong atau tidak valid"], metrics)

        if len(closes) < self.settings.min_entry_candles:
            return Signal(ticker.symbol, "avoid", 0, ["data candle tidak cukup"], metrics)

        if metrics["spread_percent"] > self.settings.max_spread_percent:
            reasons.append("spread terlalu lebar")

        if metrics["min_depth_notional"] < self.settings.min_order_book_notional:
            reasons.append("kedalaman order book dekat mid kurang")

        if metrics["short_momentum_percent"] < -self.settings.max_short_momentum_drop_percent:
            reasons.append("momentum pendek masih turun")

        if metrics["volatility_percent"] > self.settings.max_volatility_percent:
            reasons.append("volatilitas 30 menit terlalu tinggi")

        score = self._entry_score(metrics)
        if reasons:
            return Signal(ticker.symbol, "avoid", score, reasons, metrics)

        if (
            score >= self.settings.entry_score_threshold
            and metrics["order_book_imbalance"] >= self.settings.entry_min_imbalance
        ):
            reasons.extend(
                [
                    "market likuid",
                    "spread rendah",
                    "order book mendukung entry cepat",
                    "momentum pendek valid",
                ]
            )
            return Signal(ticker.symbol, "buy", score, reasons, metrics)

        reasons.append("kondisi belum cukup kuat untuk entry")
        return Signal(ticker.symbol, "watch", score, reasons, metrics)

    def exit_signal(self, position: dict, book: OrderBook, closes: list[float]) -> ExitDecision:
        entry_price = float(position["entry_price"])
        entry_notional = float(position["entry_notional"])
        quantity = float(position["quantity"])
        prev_last_price = float(position.get("last_price", entry_price))
        prev_unrealized = float(position.get("unrealized_pnl", 0.0))

        if entry_price <= 0 or entry_notional <= 0 or quantity <= 0:
            return ExitDecision("hold", "data posisi tidak valid", 0.0, {})

        if not book.bids or book.best_bid <= 0:
            prior_net_pnl_percent = (prev_unrealized / entry_notional) * 100
            return ExitDecision(
                "hold",
                "order book bid kosong, menunggu data valid",
                prior_net_pnl_percent,
                {
                    "current_price": prev_last_price,
                    "entry_price": entry_price,
                    "net_pnl_percent": prior_net_pnl_percent,
                    "spread_percent": book.spread_percent,
                    "order_book_imbalance": 0.0,
                },
            )

        current_price = book.best_bid
        peak_price = max(float(position.get("peak_price", entry_price)), current_price)
        pnl_percent = ((current_price - entry_price) / entry_price) * 100
        drawdown_from_peak = ((peak_price - current_price) / peak_price) * 100 if peak_price > 0 else 0.0
        short_momentum = self._momentum(closes[-6:]) if len(closes) >= 6 else 0.0

        sell_fill = estimate_market_sell(self.settings, book, quantity, allow_incomplete=True)
        estimated_net_value = sell_fill.net_quote
        net_pnl = estimated_net_value - entry_notional
        net_pnl_percent = (net_pnl / entry_notional) * 100

        stored_peak_net = position.get("peak_net_pnl_percent")
        if stored_peak_net is not None:
            peak_net_pnl_percent = max(float(stored_peak_net), net_pnl_percent)
        else:
            peak_exit_price = peak_price * (1 - self.settings.slippage_percent / 100)
            peak_exit_gross = quantity * peak_exit_price
            peak_exit_fee = peak_exit_gross * self.settings.fee_percent / 100
            peak_price_net_pct = ((peak_exit_gross - peak_exit_fee - entry_notional) / entry_notional) * 100
            peak_net_pnl_percent = max(peak_price_net_pct, net_pnl_percent)

        net_giveback_percent = max(0.0, peak_net_pnl_percent - net_pnl_percent)
        hold_minutes = self._hold_minutes(position.get("opened_at"))

        band = self.settings.order_book_depth_band_percent
        near_bid_depth = book.near_bid_depth_notional(band) if book.is_valid else book.bid_depth_notional
        near_ask_depth = book.near_ask_depth_notional(band) if book.is_valid else book.ask_depth_notional
        near_imbalance = book.near_imbalance(band) if book.is_valid else book.imbalance

        metrics = {
            "current_price": current_price,
            "entry_price": entry_price,
            "peak_price": peak_price,
            "pnl_percent": pnl_percent,
            "estimated_exit_price": sell_fill.average_price,
            "estimated_exit_fee": sell_fill.fee,
            "estimated_net_value": estimated_net_value,
            "net_pnl": net_pnl,
            "net_pnl_percent": net_pnl_percent,
            "peak_net_pnl_percent": peak_net_pnl_percent,
            "net_giveback_percent": net_giveback_percent,
            "drawdown_from_peak_percent": drawdown_from_peak,
            "hold_minutes": hold_minutes,
            "spread_percent": book.spread_percent,
            "order_book_imbalance": near_imbalance,
            "short_momentum_percent": short_momentum,
            **sell_fill.metrics("market_sell"),
        }

        if net_pnl_percent >= self.settings.take_profit_net_percent and sell_fill.complete:
            return ExitDecision("sell", "take profit net tercapai setelah fee/slippage", net_pnl_percent, metrics)

        if net_pnl_percent >= self.settings.take_profit_net_percent and not sell_fill.complete:
            return ExitDecision("hold", "hold profit karena market sell book belum cukup", net_pnl_percent, metrics)

        if (
            peak_net_pnl_percent >= self.settings.trailing_activation_net_percent
            and net_pnl_percent > 0
            and net_giveback_percent >= self.settings.trailing_net_giveback_percent
            and sell_fill.complete
        ):
            return ExitDecision("sell", "trailing exit net profit melemah dari puncak", net_pnl_percent, metrics)

        if net_pnl_percent <= -self.settings.hold_max_drawdown_net_percent:
            reason = "max drawdown net hold tercapai"
            if not sell_fill.complete:
                reason = "emergency market sell thin book: max drawdown net hold tercapai"
            return ExitDecision("sell", reason, net_pnl_percent, metrics)

        recovery_valid = (
            book.spread_percent <= self.settings.max_spread_percent
            and near_imbalance >= self.settings.recovery_min_imbalance
            and short_momentum >= self.settings.recovery_min_momentum_percent
            and min(near_bid_depth, near_ask_depth) >= self.settings.min_order_book_notional * 0.5
        )

        if net_pnl_percent <= -self.settings.hard_stop_loss_net_percent and not recovery_valid:
            reason = "sinyal recovery gagal saat posisi rugi net"
            if not sell_fill.complete:
                reason = "emergency market sell thin book: sinyal recovery gagal saat posisi rugi net"
            return ExitDecision("sell", reason, net_pnl_percent, metrics)

        if self.settings.max_hold_minutes > 0 and hold_minutes >= self.settings.max_hold_minutes:
            if net_pnl_percent >= 0 and sell_fill.complete:
                return ExitDecision("sell", "batas waktu hold tercapai dalam kondisi profit/impas", net_pnl_percent, metrics)
            if net_pnl_percent < 0 and not recovery_valid:
                reason = "batas waktu hold tercapai tanpa sinyal recovery"
                if not sell_fill.complete:
                    reason = "emergency market sell thin book: batas waktu hold tercapai tanpa sinyal recovery"
                return ExitDecision("sell", reason, net_pnl_percent, metrics)

        if net_pnl_percent < 0 and recovery_valid:
            return ExitDecision(
                "hold",
                "hold karena order book dan momentum masih memungkinkan recovery",
                net_pnl_percent,
                metrics,
            )

        if net_pnl_percent > 0:
            return ExitDecision("hold", "hold menunggu trailing/take profit", net_pnl_percent, metrics)

        return ExitDecision("hold", "belum ada sinyal exit", net_pnl_percent, metrics)

    def _metrics(self, ticker: Ticker, book: OrderBook, closes: list[float]) -> dict:
        band = self.settings.order_book_depth_band_percent
        bid_depth = book.near_bid_depth_notional(band)
        ask_depth = book.near_ask_depth_notional(band)
        return {
            "last_price": ticker.last_price,
            "quote_volume": ticker.quote_volume,
            "price_change_percent": ticker.price_change_percent,
            "spread_percent": book.spread_percent,
            "bid_depth_notional": bid_depth,
            "ask_depth_notional": ask_depth,
            "full_bid_depth_notional": book.bid_depth_notional,
            "full_ask_depth_notional": book.ask_depth_notional,
            "min_depth_notional": min(bid_depth, ask_depth),
            "order_book_imbalance": book.near_imbalance(band),
            "candle_count": len(closes),
            "short_momentum_percent": self._momentum(closes[-6:]) if len(closes) >= 6 else 0.0,
            "volatility_percent": self._volatility(closes[-30:]),
        }

    def _entry_score(self, metrics: dict) -> float:
        vol_base = max(self.settings.min_quote_volume, 1.0)
        vol_ratio = max(1e-9, metrics["quote_volume"] / vol_base)
        volume_score = max(0.0, min(20.0, 8.0 + math.log10(vol_ratio) * 6.0))

        spread_score = max(
            0.0,
            min(20.0, 20.0 * (1 - metrics["spread_percent"] / self.settings.max_spread_percent)),
        )

        depth_ratio = max(1e-9, metrics["min_depth_notional"] / self.settings.min_order_book_notional)
        depth_score = max(0.0, min(20.0, 8.0 + math.log10(depth_ratio) * 12.0))

        imbalance_score = max(
            0.0,
            min(20.0, (metrics["order_book_imbalance"] + 0.20) / 0.70 * 20.0),
        )

        momentum = metrics["short_momentum_percent"]
        if 0.05 <= momentum <= 0.80:
            momentum_score = 15.0
        elif 0.80 < momentum <= 1.80:
            momentum_score = 9.0
        elif 0.0 <= momentum < 0.05:
            momentum_score = 6.0
        elif -0.05 <= momentum < 0.0:
            momentum_score = 2.0
        elif momentum > 1.80:
            momentum_score = 4.0
        else:
            momentum_score = 0.0

        volatility_score = max(
            0.0,
            min(5.0, 5.0 * (1 - metrics["volatility_percent"] / self.settings.max_volatility_percent)),
        )
        return round(
            volume_score + spread_score + depth_score + imbalance_score + momentum_score + volatility_score,
            2,
        )

    def _hold_minutes(self, opened_at: str | None) -> float:
        if not opened_at:
            return 0.0
        try:
            opened_dt = datetime.fromisoformat(str(opened_at))
            if opened_dt.tzinfo is None:
                opened_dt = opened_dt.replace(tzinfo=timezone.utc)
            delta = datetime.now(timezone.utc) - opened_dt.astimezone(timezone.utc)
            return max(0.0, delta.total_seconds() / 60.0)
        except ValueError:
            return 0.0

    def _momentum(self, closes: list[float]) -> float:
        if len(closes) < 2 or closes[0] <= 0:
            return 0.0
        return ((closes[-1] - closes[0]) / closes[0]) * 100

    def _volatility(self, closes: list[float]) -> float:
        if len(closes) < 2:
            return 0.0
        avg = sum(closes) / len(closes)
        if avg <= 0:
            return 0.0
        return ((max(closes) - min(closes)) / avg) * 100
