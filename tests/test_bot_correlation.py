from dataclasses import replace
from tempfile import TemporaryDirectory

import pytest

from app.bot import TradingBot
from app.config import default_settings
from app.domain import Candle, OrderBook, Signal, Ticker
from app.repository import TradingRepository


class FakeMarketData:
    def __init__(self, candles_by_symbol, tickers=None, books_by_symbol=None):
        self.candles_by_symbol = candles_by_symbol
        self.tickers = tickers or []
        self.books_by_symbol = books_by_symbol or {}
        self.order_book_calls: list[str] = []
        self.candle_calls: list[str] = []

    async def close(self):
        return None

    async def get_tickers(self):
        return self.tickers

    async def get_order_book(self, symbol: str, limit: int = 50):
        self.order_book_calls.append(symbol)
        return self.books_by_symbol[symbol]

    async def get_candles(self, symbol: str, interval: str = "1m", limit: int = 30):
        self.candle_calls.append(symbol)
        return self.candles_by_symbol[symbol][-limit:]

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30):
        return [c.close for c in await self.get_candles(symbol, interval=interval, limit=limit)]


def candles_from_returns(start: float, returns: list[float], start_ts: int = 1_700_000_000, step: int = 60) -> list[Candle]:
    candles = [Candle(timestamp=start_ts, close=start)]
    for idx, item in enumerate(returns, start=1):
        candles.append(Candle(timestamp=start_ts + idx * step, close=candles[-1].close * (1 + item)))
    return candles


@pytest.mark.anyio
async def test_correlation_filter_blocks_highly_correlated_entry():
    settings = default_settings()
    returns = [0.001 + (index % 5) * 0.0002 for index in range(settings.correlation_lookback)]
    candidate_candles = candles_from_returns(100.0, returns)
    market_data = FakeMarketData({"ADAIDR": candles_from_returns(200.0, returns)})

    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", settings.starting_balance)
        try:
            bot = TradingBot(settings, repo, market_data)

            allowed, reason, metrics = await bot._correlation_allows_entry(
                "DOGEIDR",
                candidate_candles,
                [{"symbol": "ADAIDR"}],
            )

            assert allowed is False
            assert "korelasi harga terlalu tinggi" in reason
            assert metrics["correlation_blocked"] is True
        finally:
            repo.close()


@pytest.mark.anyio
async def test_correlation_filter_aligns_by_timestamp_across_gaps():
    settings = default_settings()
    returns = [0.002 if index % 2 == 0 else -0.001 for index in range(settings.correlation_lookback)]
    base_candles = candles_from_returns(100.0, returns, start_ts=1_700_000_000)
    # Shift other symbol by 10 minutes earlier, keeping overlapping timestamps identical in pattern
    # If misaligned by index, alternating signs would flip correlation to -1; aligned by timestamp it stays +1.
    shifted_returns = [0.0001] * 1 + returns
    other_candles = candles_from_returns(200.0, shifted_returns, start_ts=1_700_000_000 - 60)
    # Force exact same closes on overlapping timestamps
    other_by_ts = {c.timestamp: Candle(c.timestamp, c.close * 2) for c in base_candles}
    aligned_other = [Candle(1_700_000_000 - 60, 199.0)] + [other_by_ts[c.timestamp] for c in base_candles]
    market_data = FakeMarketData({"ADAIDR": aligned_other})

    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", settings.starting_balance)
        try:
            bot = TradingBot(settings, repo, market_data)
            allowed, _, metrics = await bot._correlation_allows_entry(
                "DOGEIDR",
                base_candles,
                [{"symbol": "ADAIDR"}],
            )
            assert allowed is False
            assert metrics["max_entry_correlation"] > 0.99
        finally:
            repo.close()


@pytest.mark.anyio
async def test_correlation_filter_allows_low_correlation_entry():
    settings = default_settings()
    candidate_returns = [0.001 + (index % 5) * 0.0002 for index in range(settings.correlation_lookback)]
    other_returns = [0.002 if index % 2 == 0 else -0.001 for index in range(settings.correlation_lookback)]
    candidate_candles = candles_from_returns(100.0, candidate_returns)
    market_data = FakeMarketData({"ADAIDR": candles_from_returns(200.0, other_returns)})

    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", settings.starting_balance)
        try:
            bot = TradingBot(settings, repo, market_data)

            allowed, reason, metrics = await bot._correlation_allows_entry(
                "DOGEIDR",
                candidate_candles,
                [{"symbol": "ADAIDR"}],
            )

            assert allowed is True
            assert reason == "korelasi harga aman"
            assert metrics["correlation_blocked"] is False
        finally:
            repo.close()


@pytest.mark.anyio
async def test_run_once_skips_already_open_symbol_and_prunes_signals():
    settings = replace(default_settings(), signal_retention_limit=100)
    returns = [0.0004] * 30
    candles = candles_from_returns(10_000.0, returns)
    book = OrderBook(
        "ADAIDR",
        bids=[(9_999.0, 5_000), (9_990.0, 5_000)],
        asks=[(10_000.0, 3_000), (10_010.0, 3_000)],
    )
    market_data = FakeMarketData(
        candles_by_symbol={"ADAIDR": candles},
        tickers=[Ticker("ADAIDR", 10_000.0, 2_000_000_000.0, 0.5, 10_200.0, 9_800.0)],
        books_by_symbol={"ADAIDR": book},
    )

    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", settings.starting_balance)
        try:
            repo.add_position("ADAIDR", 10.0, 10_000.0, 100_000.0, 310.0, 80.0)
            for idx in range(120):
                repo.add_signal(Signal("DOGEIDR", "watch", 50.0, [f"seed {idx}"]))

            bot = TradingBot(settings, repo, market_data)
            bot.last_error = "stale error"
            await bot.run_once()

            # ADAIDR was only fetched once during _manage_open_positions, never re-scanned in _scan_for_entries
            assert market_data.order_book_calls == ["ADAIDR"]
            assert market_data.candle_calls == ["ADAIDR"]
            assert bot.last_error is None
            assert len(repo.recent_signals(500)) <= 100
        finally:
            repo.close()
