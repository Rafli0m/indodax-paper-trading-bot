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
        if notional <= 0:
            raise ValueError("market buy notional must be positive")

        account = self.repository.get_account()
        balance = float(account["balance_quote"])
        spend = min(float(notional), balance)
        if spend <= 0:
            raise ValueError("insufficient quote balance for market buy")

        if fill is None or abs(spend - fill.requested_notional) > 1e-8:
            fill = estimate_market_buy(self.settings, book, spend)
        if not fill.complete or fill.filled_quantity <= 0 or fill.average_price <= 0:
            raise ValueError("market buy cannot be filled from visible order book")

        return self.repository.execute_buy_atomic(
            symbol=signal.symbol,
            quantity=fill.filled_quantity,
            entry_price=fill.average_price,
            entry_notional=spend,
            fee=fill.fee,
            signal_score=signal.score,
            reason="paper market buy: " + "; ".join(signal.reasons[:3]),
        )

    def sell_market(self, position: dict, book: OrderBook, reason: str, fill: MarketFill | None = None) -> float:
        quantity = float(position["quantity"])
        if quantity <= 0:
            raise ValueError("position quantity must be positive")
        fill = fill or estimate_market_sell(self.settings, book, quantity, allow_incomplete=True)
        if fill.filled_quantity <= 0 or fill.average_price <= 0:
            raise ValueError("market sell cannot be filled")
        pnl = fill.net_quote - float(position["entry_notional"])

        closed = self.repository.execute_sell_atomic(
            position_id=int(position["id"]),
            symbol=str(position["symbol"]),
            quantity=quantity,
            exit_price=fill.average_price,
            net_quote=fill.net_quote,
            fee=fill.fee,
            pnl=pnl,
            reason="paper market sell: " + reason,
        )
        if not closed:
            raise ValueError(f"position {position['id']} is already closed")
        return pnl

    def buy(self, signal: Signal, ask_price: float, notional: float) -> int:
        if ask_price <= 0 or notional <= 0:
            raise ValueError("ask_price and notional must be positive")
        synthetic_book = OrderBook(signal.symbol, bids=[], asks=[(ask_price, notional / ask_price)])
        return self.buy_market(signal, synthetic_book, notional)

    def sell(self, position: dict, bid_price: float, reason: str) -> float:
        quantity = float(position["quantity"])
        if bid_price <= 0 or quantity <= 0:
            raise ValueError("bid_price and quantity must be positive")
        synthetic_book = OrderBook(str(position["symbol"]), bids=[(bid_price, quantity)], asks=[])
        return self.sell_market(position, synthetic_book, reason)

    def mark_position(self, position: dict, book: OrderBook, hold_reason: str) -> None:
        position_id = int(position["id"])
        prev_last_price = float(position["last_price"])
        prev_peak_price = float(position["peak_price"])
        prev_unrealized = float(position.get("unrealized_pnl", 0.0))
        prev_peak_net = position.get("peak_net_pnl_percent")
        prev_peak_net_val = float(prev_peak_net) if prev_peak_net is not None else None

        if not book.bids or book.best_bid <= 0:
            self.repository.update_position_mark(
                position_id,
                prev_last_price,
                prev_peak_price,
                prev_unrealized,
                hold_reason,
                peak_net_pnl_percent=prev_peak_net_val,
            )
            return

        quantity = float(position["quantity"])
        entry_notional = float(position["entry_notional"])
        fill = estimate_market_sell(self.settings, book, quantity, allow_incomplete=True)
        if fill.filled_quantity <= 0:
            self.repository.update_position_mark(
                position_id,
                prev_last_price,
                prev_peak_price,
                prev_unrealized,
                hold_reason,
                peak_net_pnl_percent=prev_peak_net_val,
            )
            return

        liquidation_value = fill.net_quote
        unrealized = liquidation_value - entry_notional
        net_pnl_percent = (unrealized / entry_notional * 100) if entry_notional > 0 else 0.0
        current_price = book.best_bid
        peak = max(prev_peak_price, current_price)
        peak_net = net_pnl_percent if prev_peak_net_val is None else max(prev_peak_net_val, net_pnl_percent)
        self.repository.update_position_mark(
            position_id,
            current_price,
            peak,
            unrealized,
            hold_reason,
            peak_net_pnl_percent=peak_net,
        )
