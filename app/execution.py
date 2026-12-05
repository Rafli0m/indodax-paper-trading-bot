from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .config import Settings
from .domain import OrderBook


@dataclass(frozen=True)
class MarketFill:
    side: Literal["buy", "sell"]
    symbol: str
    requested_notional: float
    requested_quantity: float
    filled_quantity: float
    gross_quote: float
    fee: float
    net_quote: float
    average_price: float
    reference_price: float
    market_impact_percent: float
    top_level_notional: float
    top_level_fill_percent: float
    levels_used: int
    complete: bool
    extrapolated_quantity: float = 0.0

    def metrics(self, prefix: str = "market_fill") -> dict:
        return {
            f"{prefix}_side": self.side,
            f"{prefix}_average_price": self.average_price,
            f"{prefix}_reference_price": self.reference_price,
            f"{prefix}_filled_quantity": self.filled_quantity,
            f"{prefix}_gross_quote": self.gross_quote,
            f"{prefix}_fee": self.fee,
            f"{prefix}_net_quote": self.net_quote,
            f"{prefix}_impact_percent": self.market_impact_percent,
            f"{prefix}_top_level_notional": self.top_level_notional,
            f"{prefix}_top_level_fill_percent": self.top_level_fill_percent,
            f"{prefix}_levels_used": self.levels_used,
            f"{prefix}_complete": self.complete,
            f"{prefix}_extrapolated_quantity": self.extrapolated_quantity,
        }


def estimate_market_buy(settings: Settings, book: OrderBook, notional: float) -> MarketFill:
    spend = max(0.0, float(notional))
    slippage_multiplier = 1 + settings.slippage_percent / 100
    asks = sorted(
        ((price * slippage_multiplier, qty) for price, qty in book.asks if price > 0 and qty > 0),
        key=lambda level: level[0],
    )
    reference_price = asks[0][0] if asks else 0.0
    top_level_notional = asks[0][0] * asks[0][1] if asks else 0.0

    if spend <= 0 or not asks:
        return MarketFill(
            side="buy",
            symbol=book.symbol,
            requested_notional=spend,
            requested_quantity=0.0,
            filled_quantity=0.0,
            gross_quote=0.0,
            fee=0.0,
            net_quote=0.0,
            average_price=0.0,
            reference_price=reference_price,
            market_impact_percent=999.0,
            top_level_notional=top_level_notional,
            top_level_fill_percent=0.0,
            levels_used=0,
            complete=False,
        )

    fee_total = spend * settings.fee_percent / 100
    quote_budget = max(0.0, spend - fee_total)
    if quote_budget <= 0:
        return MarketFill(
            side="buy",
            symbol=book.symbol,
            requested_notional=spend,
            requested_quantity=0.0,
            filled_quantity=0.0,
            gross_quote=0.0,
            fee=0.0,
            net_quote=0.0,
            average_price=0.0,
            reference_price=reference_price,
            market_impact_percent=999.0,
            top_level_notional=top_level_notional,
            top_level_fill_percent=0.0,
            levels_used=0,
            complete=False,
        )

    remaining_quote = quote_budget
    filled_quantity = 0.0
    gross_quote = 0.0
    levels_used = 0

    for price, quantity in asks:
        if remaining_quote <= 0:
            break
        level_quote = price * quantity
        take_quote = min(remaining_quote, level_quote)
        if take_quote <= 0:
            continue
        filled_quantity += take_quote / price
        gross_quote += take_quote
        remaining_quote -= take_quote
        levels_used += 1

    complete = filled_quantity > 0 and remaining_quote <= max(quote_budget * 1e-9, 1e-8)
    applied_fee = fee_total if complete else (fee_total * (gross_quote / quote_budget) if quote_budget > 0 else 0.0)
    net_quote = spend if complete else gross_quote + applied_fee
    average_price = gross_quote / filled_quantity if filled_quantity > 0 else 0.0
    market_impact = _buy_impact(reference_price, average_price)
    top_level_fill = _percent(min(quote_budget, top_level_notional), quote_budget)

    return MarketFill(
        side="buy",
        symbol=book.symbol,
        requested_notional=spend,
        requested_quantity=0.0,
        filled_quantity=filled_quantity,
        gross_quote=gross_quote,
        fee=applied_fee,
        net_quote=net_quote,
        average_price=average_price,
        reference_price=reference_price,
        market_impact_percent=market_impact,
        top_level_notional=top_level_notional,
        top_level_fill_percent=top_level_fill,
        levels_used=levels_used,
        complete=complete,
    )


def estimate_market_sell(
    settings: Settings,
    book: OrderBook,
    quantity: float,
    *,
    allow_incomplete: bool = False,
) -> MarketFill:
    requested_quantity = max(0.0, float(quantity))
    slippage_multiplier = 1 - settings.slippage_percent / 100
    bids = sorted(
        ((price * slippage_multiplier, qty) for price, qty in book.bids if price > 0 and qty > 0),
        key=lambda level: level[0],
        reverse=True,
    )
    reference_price = bids[0][0] if bids else 0.0
    top_level_notional = bids[0][0] * bids[0][1] if bids else 0.0

    if requested_quantity <= 0 or not bids:
        return MarketFill(
            side="sell",
            symbol=book.symbol,
            requested_notional=0.0,
            requested_quantity=requested_quantity,
            filled_quantity=0.0,
            gross_quote=0.0,
            fee=0.0,
            net_quote=0.0,
            average_price=0.0,
            reference_price=reference_price,
            market_impact_percent=999.0,
            top_level_notional=top_level_notional,
            top_level_fill_percent=0.0,
            levels_used=0,
            complete=False,
            extrapolated_quantity=0.0,
        )

    remaining_quantity = requested_quantity
    filled_quantity = 0.0
    gross_quote = 0.0
    levels_used = 0
    last_visible_price = 0.0

    for price, available_quantity in bids:
        if remaining_quantity <= 0:
            break
        take_quantity = min(remaining_quantity, available_quantity)
        if take_quantity <= 0:
            continue
        filled_quantity += take_quantity
        gross_quote += take_quantity * price
        remaining_quantity -= take_quantity
        levels_used += 1
        last_visible_price = price

    complete = filled_quantity > 0 and remaining_quantity <= max(requested_quantity * 1e-9, 1e-12)
    extrapolated_quantity = 0.0
    if not complete and allow_incomplete and last_visible_price > 0:
        penalty_multiplier = 1 - settings.thin_book_liquidation_penalty_percent / 100
        fallback_price = last_visible_price * penalty_multiplier
        extrapolated_quantity = remaining_quantity
        filled_quantity += remaining_quantity
        gross_quote += remaining_quantity * fallback_price
        remaining_quantity = 0.0

    fee = gross_quote * settings.fee_percent / 100
    net_quote = gross_quote - fee
    average_price = gross_quote / filled_quantity if filled_quantity > 0 else 0.0
    market_impact = _sell_impact(reference_price, average_price)
    top_level_fill = _percent(min(requested_quantity, bids[0][1]), requested_quantity)

    return MarketFill(
        side="sell",
        symbol=book.symbol,
        requested_notional=0.0,
        requested_quantity=requested_quantity,
        filled_quantity=filled_quantity,
        gross_quote=gross_quote,
        fee=fee,
        net_quote=net_quote,
        average_price=average_price,
        reference_price=reference_price,
        market_impact_percent=market_impact,
        top_level_notional=top_level_notional,
        top_level_fill_percent=top_level_fill,
        levels_used=levels_used,
        complete=complete,
        extrapolated_quantity=extrapolated_quantity,
    )


def _buy_impact(reference_price: float, average_price: float) -> float:
    if reference_price <= 0 or average_price <= 0:
        return 999.0
    return max(0.0, (average_price - reference_price) / reference_price * 100)


def _sell_impact(reference_price: float, average_price: float) -> float:
    if reference_price <= 0 or average_price <= 0:
        return 999.0
    return max(0.0, (reference_price - average_price) / reference_price * 100)


def _percent(value: float, base: float) -> float:
    if base <= 0:
        return 0.0
    return value / base * 100
