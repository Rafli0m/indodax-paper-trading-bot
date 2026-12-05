from tempfile import TemporaryDirectory

import pytest

from app.config import default_settings
from app.domain import OrderBook, Signal
from app.execution import estimate_market_buy, estimate_market_sell
from app.paper import PaperBroker
from app.repository import TradingRepository


def test_market_buy_sweeps_multiple_ask_levels():
    settings = default_settings()
    book = OrderBook(
        "DOGEIDR",
        bids=[(100.0, 1000)],
        asks=[(101.0, 100), (102.0, 1000)],
    )

    fill = estimate_market_buy(settings, book, 20_000)

    assert fill.complete is True
    assert fill.levels_used == 2
    assert fill.average_price > 101.0
    assert fill.market_impact_percent > 0


def test_market_buy_rejects_zero_notional():
    settings = default_settings()
    book = OrderBook("DOGEIDR", bids=[(100.0, 1000)], asks=[(101.0, 1000)])

    fill = estimate_market_buy(settings, book, 0.0)

    assert fill.complete is False
    assert fill.filled_quantity == 0.0
    assert fill.average_price == 0.0


def test_market_sell_sweeps_multiple_bid_levels_and_calculates_net_quote():
    settings = default_settings()
    book = OrderBook(
        "DOGEIDR",
        bids=[(100.0, 10), (99.0, 100)],
        asks=[(101.0, 100)],
    )

    fill = estimate_market_sell(settings, book, 50)

    assert fill.complete is True
    assert fill.levels_used == 2
    assert fill.average_price < 100.0
    assert fill.net_quote == fill.gross_quote - fill.fee


def test_market_buy_guard_metrics_identify_excessive_impact():
    settings = default_settings()
    book = OrderBook(
        "DOGEIDR",
        bids=[(100.0, 1000)],
        asks=[(101.0, 1), (106.0, 1000)],
    )

    fill = estimate_market_buy(settings, book, 20_000)

    assert fill.complete is True
    assert fill.market_impact_percent > settings.max_market_impact_percent


def test_paper_market_buy_and_sell_use_order_book_average_fill_and_block_double_sell():
    settings = default_settings()
    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", 100_000)
        try:
            broker = PaperBroker(settings, repo)
            signal = Signal("DOGEIDR", "buy", 85, ["test buy"])
            buy_book = OrderBook(
                "DOGEIDR",
                bids=[(100.0, 1000)],
                asks=[(101.0, 100), (102.0, 1000)],
            )
            sell_book = OrderBook(
                "DOGEIDR",
                bids=[(103.0, 1000)],
                asks=[(104.0, 1000)],
            )

            broker.buy_market(signal, buy_book, 20_000)
            position = repo.get_open_positions()[0]
            pnl = broker.sell_market(position, sell_book, "test sell")
            balance_after_sell = repo.get_account()["balance_quote"]

            with pytest.raises(ValueError, match="already closed"):
                broker.sell_market(position, sell_book, "duplicate sell")

            assert repo.get_account()["balance_quote"] == balance_after_sell
            assert repo.get_open_positions() == []
            closed = repo.get_position(int(position["id"]))
            assert closed is not None
            assert closed["status"] == "closed"
            assert closed["unrealized_pnl"] == 0.0
            trades = repo.recent_trades()
            assert len(trades) == 2
            assert trades[-1]["reason"].startswith("paper market buy")
            assert trades[0]["reason"].startswith("paper market sell")
            assert pnl != 0
        finally:
            repo.close()


def test_mark_position_preserves_unrealized_pnl_when_bid_book_empty():
    settings = default_settings()
    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", 100_000)
        try:
            broker = PaperBroker(settings, repo)
            signal = Signal("DOGEIDR", "buy", 85, ["test buy"])
            buy_book = OrderBook("DOGEIDR", bids=[(100.0, 1000)], asks=[(100.5, 1000)])
            broker.buy_market(signal, buy_book, 20_000)
            pos = repo.get_open_positions()[0]

            valid_book = OrderBook("DOGEIDR", bids=[(101.0, 1000)], asks=[(101.5, 1000)])
            broker.mark_position(pos, valid_book, "valid mark")
            marked = repo.get_open_positions()[0]
            expected_unrealized = marked["unrealized_pnl"]

            empty_book = OrderBook("DOGEIDR", bids=[], asks=[(101.5, 1000)])
            broker.mark_position(marked, empty_book, "order book bid kosong")
            preserved = repo.get_open_positions()[0]

            assert preserved["unrealized_pnl"] == expected_unrealized
            assert preserved["last_price"] == 101.0
            assert preserved["hold_reason"] == "order book bid kosong"
        finally:
            repo.close()
