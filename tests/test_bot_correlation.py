from tempfile import TemporaryDirectory

import pytest

from app.bot import TradingBot
from app.config import get_settings
from app.repository import TradingRepository


class FakeMarketData:
    def __init__(self, closes_by_symbol):
        self.closes_by_symbol = closes_by_symbol

    async def close(self):
        return None

    async def get_tickers(self):
        return []

    async def get_order_book(self, symbol: str, limit: int = 50):
        raise NotImplementedError

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30):
        return self.closes_by_symbol[symbol][-limit:]


def closes_from_returns(start: float, returns: list[float]) -> list[float]:
    closes = [start]
    for item in returns:
        closes.append(closes[-1] * (1 + item))
    return closes


@pytest.mark.anyio
async def test_correlation_filter_blocks_highly_correlated_entry():
    settings = get_settings()
    returns = [0.001 + (index % 5) * 0.0002 for index in range(settings.correlation_lookback)]
    candidate_closes = closes_from_returns(100.0, returns)
    market_data = FakeMarketData({"ADAIDR": closes_from_returns(200.0, returns)})

    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", settings.starting_balance)
        try:
            bot = TradingBot(settings, repo, market_data)

            allowed, reason, metrics = await bot._correlation_allows_entry(
                "DOGEIDR",
                candidate_closes,
                [{"symbol": "ADAIDR"}],
            )

            assert allowed is False
            assert "korelasi harga terlalu tinggi" in reason
            assert metrics["correlation_blocked"] is True
        finally:
            repo.close()


@pytest.mark.anyio
async def test_correlation_filter_allows_low_correlation_entry():
    settings = get_settings()
    candidate_returns = [0.001 + (index % 5) * 0.0002 for index in range(settings.correlation_lookback)]
    other_returns = [0.002 if index % 2 == 0 else -0.001 for index in range(settings.correlation_lookback)]
    candidate_closes = closes_from_returns(100.0, candidate_returns)
    market_data = FakeMarketData({"ADAIDR": closes_from_returns(200.0, other_returns)})

    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", settings.starting_balance)
        try:
            bot = TradingBot(settings, repo, market_data)

            allowed, reason, metrics = await bot._correlation_allows_entry(
                "DOGEIDR",
                candidate_closes,
                [{"symbol": "ADAIDR"}],
            )

            assert allowed is True
            assert reason == "korelasi harga aman"
            assert metrics["correlation_blocked"] is False
        finally:
            repo.close()
