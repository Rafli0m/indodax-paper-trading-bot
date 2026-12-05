from __future__ import annotations

import math

from .config import Settings
from .domain import ExitDecision, OrderBook, Signal, Ticker
from .execution import estimate_market_sell


class MarketSelector:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.blocked_fragments = (
            "UP",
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
        }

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
            if any(fragment in base for fragment in self.blocked_fragments):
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

        if book.best_bid <= 0 or book.best_ask <= 0:
            return Signal(ticker.symbol, "avoid", 0, ["order book kosong"], metrics)

        if metrics["spread_percent"] > self.settings.max_spread_percent:
            reasons.append("spread terlalu lebar")

        if metrics["min_depth_notional"] < self.settings.min_order_book_notional:
            reasons.append("kedalaman order book kurang")

        if metrics["short_momentum_percent"] < -self.settings.max_short_momentum_drop_percent:
            reasons.append("momentum pendek masih turun")

        if metrics["volatility_percent"] > self.settings.max_volatility_percent:
            reasons.append("volatilitas 30 menit terlalu tinggi")

        score = self._entry_score(metrics)
        if reasons:
            return Signal(ticker.symbol, "avoid", score, reasons, metrics)

        if (
            score >= self.settings.entry_score_threshold
            and metrics["order_book_imbalance"] > self.settings.entry_min_imbalance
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
        current_price = book.best_bid if book.best_bid > 0 else float(position["last_price"])
        entry_price = float(position["entry_price"])
        entry_notional = float(position["entry_notional"])
        quantity = float(position["quantity"])
        peak_price = max(float(position["peak_price"]), current_price)
        pnl_percent = ((current_price - entry_price) / entry_price) * 100
        drawdown_from_peak = ((peak_price - current_price) / peak_price) * 100 if peak_price else 0
        short_momentum = self._momentum(closes[-6:]) if len(closes) >= 6 else 0.0
        sell_fill = estimate_market_sell(self.settings, book, quantity, allow_incomplete=True)
        estimated_net_value = sell_fill.net_quote
        net_pnl = estimated_net_value - entry_notional
        net_pnl_percent = (net_pnl / entry_notional * 100) if entry_notional > 0 else 0.0
        peak_exit_price = peak_price * (1 - self.settings.slippage_percent / 100)
        peak_exit_gross = quantity * peak_exit_price
        peak_exit_fee = peak_exit_gross * self.settings.fee_percent / 100
        peak_net_pnl = peak_exit_gross - peak_exit_fee - entry_notional
        peak_net_pnl_percent = (peak_net_pnl / entry_notional * 100) if entry_notional > 0 else 0.0
        net_giveback_percent = peak_net_pnl_percent - net_pnl_percent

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
            "spread_percent": book.spread_percent,
            "order_book_imbalance": book.imbalance,
            "short_momentum_percent": short_momentum,
            **sell_fill.metrics("market_sell"),
        }

        if net_pnl_percent >= self.settings.take_profit_net_percent and sell_fill.complete:
            return ExitDecision("sell", "take profit net tercapai setelah fee/slippage", net_pnl_percent, metrics)

        if net_pnl_percent >= self.settings.take_profit_net_percent and not sell_fill.complete:
            return ExitDecision("hold", "hold profit karena market sell book belum cukup", net_pnl_percent, metrics)

        if (
            peak_net_pnl_percent >= self.settings.take_profit_net_percent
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
            and book.imbalance >= self.settings.recovery_min_imbalance
            and short_momentum >= self.settings.recovery_min_momentum_percent
            and min(book.bid_depth_notional, book.ask_depth_notional) >= self.settings.min_order_book_notional * 0.5
        )

        if net_pnl_percent <= -self.settings.hard_stop_loss_net_percent and not recovery_valid:
            reason = "sinyal recovery gagal saat posisi rugi net"
            if not sell_fill.complete:
                reason = "emergency market sell thin book: sinyal recovery gagal saat posisi rugi net"
            return ExitDecision("sell", reason, net_pnl_percent, metrics)

        if net_pnl_percent < 0 and recovery_valid:
            return ExitDecision("hold", "hold karena order book dan momentum masih memungkinkan recovery", net_pnl_percent, metrics)

        return ExitDecision("hold", "belum ada sinyal exit", net_pnl_percent, metrics)

    def _metrics(self, ticker: Ticker, book: OrderBook, closes: list[float]) -> dict:
        return {
            "last_price": ticker.last_price,
            "quote_volume": ticker.quote_volume,
            "price_change_percent": ticker.price_change_percent,
            "spread_percent": book.spread_percent,
            "bid_depth_notional": book.bid_depth_notional,
            "ask_depth_notional": book.ask_depth_notional,
            "min_depth_notional": min(book.bid_depth_notional, book.ask_depth_notional),
            "order_book_imbalance": book.imbalance,
            "short_momentum_percent": self._momentum(closes[-6:]) if len(closes) >= 6 else 0.0,
            "volatility_percent": self._volatility(closes),
        }

    def _entry_score(self, metrics: dict) -> float:
        volume_score = min(20.0, math.log10(max(metrics["quote_volume"], 1) / 1_000_000) * 10)
        spread_score = max(0.0, 20.0 * (1 - metrics["spread_percent"] / self.settings.max_spread_percent))
        depth_score = min(25.0, 25.0 * metrics["min_depth_notional"] / self.settings.min_order_book_notional)
        imbalance_score = max(0.0, min(15.0, (metrics["order_book_imbalance"] + 0.25) * 30))

        momentum = metrics["short_momentum_percent"]
        if -0.03 <= momentum <= 0.9:
            momentum_score = 15.0
        elif 0.9 < momentum <= 1.8:
            momentum_score = 9.0
        elif momentum < -0.03:
            momentum_score = 3.0
        else:
            momentum_score = 5.0

        volatility_score = max(0.0, 5.0 * (1 - metrics["volatility_percent"] / self.settings.max_volatility_percent))
        return round(volume_score + spread_score + depth_score + imbalance_score + momentum_score + volatility_score, 2)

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
