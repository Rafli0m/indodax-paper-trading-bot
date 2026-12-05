from dataclasses import replace
from datetime import datetime, timedelta, timezone

from app.config import default_settings
from app.domain import OrderBook, Ticker
from app.strategy import MarketSelector, ScalpingStrategy


def make_settings(**overrides):
    return replace(default_settings(), **overrides)


def make_rising_closes(start: float, count: int = 12, step_pct: float = 0.0005) -> list[float]:
    closes = [start]
    for _ in range(count - 1):
        closes.append(closes[-1] * (1 + step_pct))
    return closes


def test_market_selector_prefers_liquid_non_major_idr_pairs():
    selector = MarketSelector(make_settings())
    tickers = [
        Ticker("BTCIDR", 1_300_000_000, 2_000_000_000, 1.2, 1_310_000_000, 1_290_000_000),
        Ticker("XYZIDR", 1000, 600_000_000, 1.2, 1100, 900),
        Ticker("ETHBTC", 0.05, 1_000_000_000, 1.2, 0.06, 0.04),
    ]

    selected = selector.select(tickers)

    assert [item.symbol for item in selected] == ["XYZIDR"]


def test_market_selector_rejects_stable_to_stable_pairs():
    selector = MarketSelector(make_settings())
    tickers = [
        Ticker("USDTIDR", 16_000, 2_000_000_000, 0.01, 16_050, 15_950),
        Ticker("IDRXIDR", 1.0, 2_000_000_000, 0.01, 1.01, 0.99),
        Ticker("DOGEIDR", 1800, 1_000_000_000, 0.4, 1900, 1700),
    ]

    selected = selector.select(tickers)

    assert [item.symbol for item in selected] == ["DOGEIDR"]


def test_market_selector_allows_jup_and_super_while_blocking_leveraged_tokens():
    selector = MarketSelector(make_settings())
    tickers = [
        Ticker("JUPIDR", 10_000, 1_000_000_000, 1.5, 10_500, 9_500),
        Ticker("SUPERIDR", 12_000, 900_000_000, 1.2, 12_500, 11_500),
        Ticker("BTCUPIDR", 50_000, 2_000_000_000, 2.0, 52_000, 48_000),
        Ticker("ETHDOWNIDR", 40_000, 2_000_000_000, -2.0, 42_000, 38_000),
        Ticker("SOL3LIDR", 30_000, 2_000_000_000, 3.0, 31_000, 29_000),
        Ticker("ADA3SIDR", 20_000, 2_000_000_000, -3.0, 21_000, 19_000),
    ]

    selected = selector.select(tickers)

    assert [item.symbol for item in selected] == ["JUPIDR", "SUPERIDR"]


def test_entry_signal_rejects_empty_or_insufficient_candles():
    strategy = ScalpingStrategy(make_settings())
    ticker = Ticker("DOGEIDR", 2_000, 5_000_000_000, 0.5, 2_050, 1_950)
    book = OrderBook(
        "DOGEIDR",
        bids=[(1_999, 60_000), (1_995, 50_000)],
        asks=[(2_000, 40_000), (2_005, 40_000)],
    )

    signal = strategy.entry_signal(ticker, book, [])

    assert signal.action == "avoid"
    assert "data candle tidak cukup" in signal.reasons


def test_entry_signal_rejects_wide_spread():
    strategy = ScalpingStrategy(make_settings())
    ticker = Ticker("DOGEIDR", 100_000_000, 10_000_000_000, 0.5, 101_000_000, 99_000_000)
    book = OrderBook("DOGEIDR", bids=[(99_000_000, 1)], asks=[(101_000_000, 1)])

    signal = strategy.entry_signal(ticker, book, make_rising_closes(100_000_000))

    assert signal.action == "avoid"
    assert "spread terlalu lebar" in signal.reasons


def test_entry_signal_ignores_far_spoof_order_book_walls():
    strategy = ScalpingStrategy(make_settings(order_book_depth_band_percent=2.0))
    ticker = Ticker("DOGEIDR", 1_000, 5_000_000_000, 0.5, 1_050, 950)
    # Near-mid depth is tiny (1M IDR), huge spoof walls sit 50% away from mid.
    book = OrderBook(
        "DOGEIDR",
        bids=[(999, 1_000), (500, 500_000)],
        asks=[(1_000, 1_000), (1_500, 500_000)],
    )

    signal = strategy.entry_signal(ticker, book, make_rising_closes(1_000))

    assert signal.action == "avoid"
    assert "kedalaman order book dekat mid kurang" in signal.reasons


def test_entry_signal_buys_when_liquid_tight_positive_imbalance_and_momentum():
    strategy = ScalpingStrategy(make_settings())
    ticker = Ticker("DOGEIDR", 36_000_000, 10_000_000_000, 0.8, 36_500_000, 35_500_000)
    book = OrderBook(
        "DOGEIDR",
        bids=[(35_999_000, 2.5), (35_990_000, 2.0), (35_980_000, 1.5)],
        asks=[(36_000_000, 1.2), (36_010_000, 1.0), (36_020_000, 0.9)],
    )

    signal = strategy.entry_signal(ticker, book, make_rising_closes(35_850_000, count=12, step_pct=0.0005))

    assert signal.action == "buy"
    assert signal.score >= strategy.settings.entry_score_threshold


def test_exit_uses_net_pnl_before_trailing_sell():
    strategy = ScalpingStrategy(make_settings())
    position = {
        "entry_price": 100.0,
        "entry_notional": 100_000.0,
        "quantity": 996.9,
        "peak_price": 101.0,
        "peak_net_pnl_percent": 0.60,
        "last_price": 100.0,
    }
    book = OrderBook("DOGEIDR", bids=[(100.337, 1000)], asks=[(100.4, 1000)])

    decision = strategy.exit_signal(position, book, [100, 100.1, 100.2, 100.3, 100.35, 100.337])

    assert decision.action == "hold"
    assert decision.metrics["pnl_percent"] > 0
    assert decision.metrics["net_pnl_percent"] < 0


def test_exit_triggers_trailing_stop_after_activation_and_giveback():
    strategy = ScalpingStrategy(
        make_settings(
            take_profit_net_percent=1.20,
            trailing_activation_net_percent=0.45,
            trailing_net_giveback_percent=0.20,
        )
    )
    position = {
        "entry_price": 100.0,
        "entry_notional": 100_000.0,
        "quantity": 996.9,
        "peak_price": 101.6,
        "peak_net_pnl_percent": 0.85,
        "last_price": 101.0,
    }
    # At bid 101.0, net_pnl_percent is ~+0.32% (> 0, below 1.20% TP, giveback ~0.53% >= 0.20%).
    book = OrderBook("DOGEIDR", bids=[(101.0, 2000)], asks=[(101.1, 2000)])

    decision = strategy.exit_signal(position, book, [101.6, 101.5, 101.4, 101.2, 101.1, 101.0])

    assert decision.action == "sell"
    assert "trailing exit" in decision.reason


def test_exit_sells_on_hard_net_take_profit():
    strategy = ScalpingStrategy(make_settings(take_profit_net_percent=1.20))
    position = {
        "entry_price": 100.0,
        "entry_notional": 100_000.0,
        "quantity": 996.9,
        "peak_price": 102.1,
        "peak_net_pnl_percent": 1.40,
        "last_price": 102.0,
    }
    book = OrderBook("DOGEIDR", bids=[(102.1, 2000)], asks=[(102.2, 2000)])

    decision = strategy.exit_signal(position, book, [100, 100.4, 100.9, 101.3, 101.7, 102.1])

    assert decision.action == "sell"
    assert decision.metrics["net_pnl_percent"] >= strategy.settings.take_profit_net_percent


def test_exit_holds_safely_when_bid_book_is_empty():
    strategy = ScalpingStrategy(make_settings())
    position = {
        "entry_price": 100.0,
        "entry_notional": 100_000.0,
        "quantity": 996.9,
        "peak_price": 100.5,
        "last_price": 100.0,
        "unrealized_pnl": -500.0,
    }
    empty_bid_book = OrderBook("DOGEIDR", bids=[], asks=[(100.5, 1000)])

    decision = strategy.exit_signal(position, empty_bid_book, [100] * 6)

    assert decision.action == "hold"
    assert "bid kosong" in decision.reason
    assert decision.pnl_percent == -0.5


def test_exit_time_stop_closes_stale_losing_position_without_recovery():
    strategy = ScalpingStrategy(make_settings(max_hold_minutes=60, hard_stop_loss_net_percent=1.0))
    stale_opened_at = (datetime.now(timezone.utc) - timedelta(minutes=75)).isoformat()
    position = {
        "entry_price": 100.0,
        "entry_notional": 100_000.0,
        "quantity": 996.9,
        "peak_price": 100.0,
        "last_price": 100.0,
        "opened_at": stale_opened_at,
    }
    # Slight loss (-0.7% net, above -1.0% SL) + wide spread / weak book so recovery_valid=False.
    book = OrderBook("DOGEIDR", bids=[(100.0, 2000)], asks=[(101.0, 2000)])

    decision = strategy.exit_signal(position, book, [100.5, 100.4, 100.3, 100.2, 100.1, 100.0])

    assert decision.action == "sell"
    assert "batas waktu hold" in decision.reason
