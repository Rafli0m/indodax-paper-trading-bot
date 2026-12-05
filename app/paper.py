from __future__ import annotations

from .config import Settings
from .domain import OrderBook, Signal
from .execution import MarketFill, estimate_market_buy, estimate_market_sell
from .repository import TradingRepository


class PaperBroker:
    def __init__(self, settings: Settings, repository: TradingRepository) -> None:
        self.settings = settings
        self.repository = repository

    def buy_market(self, signal: Signal, book: OrderBook, notional: float, fill: MarketFill | None = None) -> int:
        fill = fill or estimate_market_buy(self.settings, book, notional)
        if not fill.complete:
            raise ValueError("market buy cannot be filled from visible order book")

        account = self.repository.get_account()
        balance = float(account["balance_quote"])
        spend = min(notional, balance)
        if abs(spend - fill.requested_notional) > 1e-8:
            fill = estimate_market_buy(self.settings, book, spend)
            if not fill.complete:
                raise ValueError("market buy cannot be filled from visible order book")

        self.repository.update_account(balance - spend)
        position_id = self.repository.add_position(
            symbol=signal.symbol,
            quantity=fill.filled_quantity,
            entry_price=fill.average_price,
            entry_notional=spend,
            fee=fill.fee,
            signal_score=signal.score,
        )
        self.repository.add_trade(
            symbol=signal.symbol,
            side="buy",
            quantity=fill.filled_quantity,
            price=fill.average_price,
            notional=spend,
            fee=fill.fee,
            pnl=0.0,
            reason="paper market buy: " + "; ".join(signal.reasons[:3]),
        )
        return position_id

    def sell_market(self, position: dict, book: OrderBook, reason: str, fill: MarketFill | None = None) -> float:
        quantity = float(position["quantity"])
        fill = fill or estimate_market_sell(self.settings, book, quantity, allow_incomplete=True)
        if fill.filled_quantity <= 0:
            raise ValueError("market sell cannot be filled")
        pnl = fill.net_quote - float(position["entry_notional"])

        account = self.repository.get_account()
        self.repository.update_account(float(account["balance_quote"]) + fill.net_quote, realized_delta=pnl)
        self.repository.close_position(int(position["id"]), fill.average_price, pnl, fill.fee, reason)
        self.repository.add_trade(
            symbol=position["symbol"],
            side="sell",
            quantity=quantity,
            price=fill.average_price,
            notional=fill.net_quote,
            fee=fill.fee,
            pnl=pnl,
            reason="paper market sell: " + reason,
        )
        return pnl

    def buy(self, signal: Signal, ask_price: float, notional: float) -> int:
        synthetic_book = OrderBook(signal.symbol, bids=[], asks=[(ask_price, notional / ask_price)])
        return self.buy_market(signal, synthetic_book, notional)

    def sell(self, position: dict, bid_price: float, reason: str) -> float:
        quantity = float(position["quantity"])
        synthetic_book = OrderBook(str(position["symbol"]), bids=[(bid_price, quantity)], asks=[])
        return self.sell_market(position, synthetic_book, reason)

    def mark_position(self, position: dict, book: OrderBook, hold_reason: str) -> None:
        quantity = float(position["quantity"])
        fill = estimate_market_sell(self.settings, book, quantity, allow_incomplete=True)
        liquidation_value = fill.net_quote
        unrealized = liquidation_value - float(position["entry_notional"])
        current_price = book.best_bid if book.best_bid > 0 else float(position["last_price"])
        peak = max(float(position["peak_price"]), current_price)
        self.repository.update_position_mark(int(position["id"]), current_price, peak, unrealized, hold_reason)
