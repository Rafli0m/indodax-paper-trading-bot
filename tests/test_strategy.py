from app.config import get_settings
from app.domain import OrderBook, Ticker
from app.strategy import MarketSelector, ScalpingStrategy


def make_settings():
    return get_settings()


def test_market_selector_prefers_liquid_non_major_idr_pairs():
    settings = make_settings()
    selector = MarketSelector(settings)
    tickers = [
        Ticker("BTCIDR", 1_300_000_000, 2_000_000_000, 1.2, 1_310_000_000, 1_290_000_000),
        Ticker("XYZIDR", 1000, 600_000_000, 1.2, 1100, 900),
        Ticker("ETHBTC", 0.05, 1_000_000_000, 1.2, 0.06, 0.04),
    ]

    selected = selector.select(tickers)

    assert [item.symbol for item in selected] == ["XYZIDR"]


def test_market_selector_rejects_stable_to_stable_pairs():
    settings = make_settings()
    selector = MarketSelector(settings)
    tickers = [
        Ticker("USDTIDR", 16_000, 2_000_000_000, 0.01, 16_050, 15_950),
        Ticker("DOGEIDR", 1800, 1_000_000_000, 0.4, 1900, 1700),
    ]

    selected = selector.select(tickers)

    assert [item.symbol for item in selected] == ["DOGEIDR"]


def test_market_selector_allows_non_major_pairs_when_preferred_list_is_empty():
    settings = make_settings()
    selector = MarketSelector(settings)
    tickers = [
        Ticker("FARTCOINIDR", 3500, 20_000_000_000, 4.0, 3900, 3200),
        Ticker("BTCIDR", 1_300_000_000, 2_000_000_000, 1.2, 1_310_000_000, 1_290_000_000),
    ]

    selected = selector.select(tickers)

    assert [item.symbol for item in selected] == ["FARTCOINIDR"]


def test_entry_signal_rejects_wide_spread():
    settings = make_settings()
    strategy = ScalpingStrategy(settings)
    ticker = Ticker("BTCIDR", 100_000_000, 10_000_000_000, 0.5, 101_000_000, 99_000_000)
    book = OrderBook("BTCIDR", bids=[(99_000_000, 1)], asks=[(101_000_000, 1)])

    signal = strategy.entry_signal(ticker, book, [100, 100.02, 100.03, 100.04, 100.05, 100.06])

    assert signal.action == "avoid"
    assert "spread terlalu lebar" in signal.reasons


def test_entry_signal_buys_when_liquid_tight_and_momentum_valid():
    settings = make_settings()
    strategy = ScalpingStrategy(settings)
    ticker = Ticker("ETHIDR", 36_000_000, 10_000_000_000, 0.5, 36_500_000, 35_500_000)
    book = OrderBook(
        "ETHIDR",
        bids=[(35_999_000, 1.5), (35_990_000, 1.2), (35_980_000, 1)],
        asks=[(36_000_000, 1.0), (36_010_000, 0.9), (36_020_000, 0.85)],
    )

    signal = strategy.entry_signal(
        ticker,
        book,
        [35_900_000, 35_950_000, 35_980_000, 35_990_000, 36_000_000, 36_050_000],
    )

    assert signal.action == "buy"
    assert signal.score >= 72


def test_aggressive_entry_allows_deeper_order_book_pullback():
    settings = make_settings()
    strategy = ScalpingStrategy(settings)
    ticker = Ticker("ADAIDR", 11_000_000, 900_000_000, -1.5, 11_300_000, 10_900_000)
    book = OrderBook(
        "ADAIDR",
        bids=[(10_990_000, 1.2), (10_980_000, 1.0), (10_970_000, 0.8)],
        asks=[(11_000_000, 1.2), (11_010_000, 1.0), (11_020_000, 0.8)],
    )

    signal = strategy.entry_signal(
        ticker,
        book,
        [11_000_000, 10_990_000, 10_985_000, 10_980_000, 10_975_000, 10_982_000],
    )

    assert signal.action == "buy"


def test_exit_uses_net_pnl_before_trailing_sell():
    settings = make_settings()
    strategy = ScalpingStrategy(settings)
    position = {
        "entry_price": 100.0,
        "entry_notional": 100_000.0,
        "quantity": 996.9,
        "peak_price": 101.0,
        "last_price": 100.0,
    }
    book = OrderBook("DOGEIDR", bids=[(100.337, 1000)], asks=[(100.4, 1000)])

    decision = strategy.exit_signal(position, book, [100, 100.1, 100.2, 100.3, 100.35, 100.337])

    assert decision.action == "hold"
    assert decision.metrics["pnl_percent"] > 0
    assert decision.metrics["net_pnl_percent"] < 0


def test_exit_sells_only_after_net_take_profit():
    settings = make_settings()
    strategy = ScalpingStrategy(settings)
    position = {
        "entry_price": 100.0,
        "entry_notional": 100_000.0,
        "quantity": 996.9,
        "peak_price": 101.1,
        "last_price": 100.0,
    }
    book = OrderBook("DOGEIDR", bids=[(101.1, 1000)], asks=[(101.2, 1000)])

    decision = strategy.exit_signal(position, book, [100, 100.2, 100.4, 100.6, 100.9, 101.1])

    assert decision.action == "sell"
    assert decision.metrics["net_pnl_percent"] >= settings.take_profit_net_percent
