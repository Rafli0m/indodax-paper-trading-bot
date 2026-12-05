from tempfile import TemporaryDirectory

from app.config import get_settings
from app.domain import OrderBook, Signal
from app.execution import estimate_market_buy, estimate_market_sell
from app.paper import PaperBroker
from app.repository import TradingRepository


def test_market_buy_sweeps_multiple_ask_levels():
    settings = get_settings()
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


def test_market_sell_sweeps_multiple_bid_levels_and_calculates_net_quote():
    settings = get_settings()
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
    settings = get_settings()
    book = OrderBook(
        "DOGEIDR",
        bids=[(100.0, 1000)],
        asks=[(101.0, 1), (106.0, 1000)],
    )

    fill = estimate_market_buy(settings, book, 20_000)

    assert fill.complete is True
    assert fill.market_impact_percent > settings.max_market_impact_percent


def test_paper_market_buy_and_sell_use_order_book_average_fill():
    settings = get_settings()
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
            trades = repo.recent_trades()

            assert repo.get_open_positions() == []
            assert len(trades) == 2
            assert trades[-1]["reason"].startswith("paper market buy")
            assert trades[0]["reason"].startswith("paper market sell")
            assert pnl != 0
        finally:
            repo.close()
