from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def resolve_timezone(tz_name: str) -> timezone | ZoneInfo:
    normalized = (tz_name or "UTC").strip()
    try:
        return ZoneInfo(normalized)
    except ZoneInfoNotFoundError:
        fallback_offsets = {
            "UTC": 0,
            "ASIA/JAKARTA": 7,
            "WIB": 7,
            "ASIA/MAKASSAR": 8,
            "WITA": 8,
            "ASIA/JAYAPURA": 9,
            "WIT": 9,
        }
        hours = fallback_offsets.get(normalized.upper())
        if hours is not None:
            return timezone(timedelta(hours=hours))
        return timezone.utc


@dataclass(frozen=True)
class Candle:
    timestamp: int
    close: float


@dataclass(frozen=True)
class Ticker:
    symbol: str
    last_price: float
    quote_volume: float
    price_change_percent: float
    high_price: float
    low_price: float


@dataclass(frozen=True)
class OrderBook:
    symbol: str
    bids: list[tuple[float, float]]
    asks: list[tuple[float, float]]

    def __post_init__(self) -> None:
        clean_bids = sorted(
            ((float(price), float(qty)) for price, qty in self.bids if price > 0 and qty > 0),
            key=lambda level: level[0],
            reverse=True,
        )
        clean_asks = sorted(
            ((float(price), float(qty)) for price, qty in self.asks if price > 0 and qty > 0),
            key=lambda level: level[0],
        )
        object.__setattr__(self, "bids", clean_bids)
        object.__setattr__(self, "asks", clean_asks)

    @property
    def best_bid(self) -> float:
        return self.bids[0][0] if self.bids else 0.0

    @property
    def best_ask(self) -> float:
        return self.asks[0][0] if self.asks else 0.0

    @property
    def is_crossed(self) -> bool:
        return self.best_bid > 0 and self.best_ask > 0 and self.best_bid >= self.best_ask

    @property
    def is_valid(self) -> bool:
        return self.best_bid > 0 and self.best_ask > 0 and self.best_bid < self.best_ask

    @property
    def mid_price(self) -> float:
        if not self.is_valid:
            return 0.0
        return (self.best_bid + self.best_ask) / 2

    @property
    def spread_percent(self) -> float:
        if self.mid_price <= 0:
            return 999.0
        return ((self.best_ask - self.best_bid) / self.mid_price) * 100

    @property
    def bid_depth_notional(self) -> float:
        return sum(price * qty for price, qty in self.bids)

    @property
    def ask_depth_notional(self) -> float:
        return sum(price * qty for price, qty in self.asks)

    @property
    def imbalance(self) -> float:
        total = self.bid_depth_notional + self.ask_depth_notional
        if total <= 0:
            return 0.0
        return (self.bid_depth_notional - self.ask_depth_notional) / total

    def near_bid_depth_notional(self, band_percent: float = 2.0) -> float:
        mid = self.mid_price
        if mid <= 0 or band_percent <= 0:
            return 0.0
        lower_bound = mid * (1 - band_percent / 100)
        return sum(price * qty for price, qty in self.bids if price >= lower_bound)

    def near_ask_depth_notional(self, band_percent: float = 2.0) -> float:
        mid = self.mid_price
        if mid <= 0 or band_percent <= 0:
            return 0.0
        upper_bound = mid * (1 + band_percent / 100)
        return sum(price * qty for price, qty in self.asks if price <= upper_bound)

    def near_imbalance(self, band_percent: float = 2.0) -> float:
        bid_depth = self.near_bid_depth_notional(band_percent)
        ask_depth = self.near_ask_depth_notional(band_percent)
        total = bid_depth + ask_depth
        if total <= 0:
            return 0.0
        return (bid_depth - ask_depth) / total


SignalAction = Literal["buy", "watch", "avoid", "sell", "hold"]


@dataclass(frozen=True)
class Signal:
    symbol: str
    action: SignalAction
    score: float
    reasons: list[str]
    metrics: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str
    notional: float = 0.0


@dataclass(frozen=True)
class ExitDecision:
    action: Literal["sell", "hold"]
    reason: str
    pnl_percent: float
    metrics: dict[str, Any] = field(default_factory=dict)
