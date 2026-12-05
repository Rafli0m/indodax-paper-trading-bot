from dataclasses import replace
from tempfile import TemporaryDirectory

import pytest

from app.config import default_settings
from app.domain import Signal
from app.paper import PaperBroker
from app.repository import TradingRepository
from app.risk import RiskManager


def test_settings_rejects_live_trading_mode():
    with pytest.raises(ValueError, match="TRADING_MODE must remain 'paper'"):
        replace(default_settings(), trading_mode="live", live_trading_enabled=True)


def test_risk_allows_conservative_position_size():
    settings = default_settings()
    risk = RiskManager(settings)
    signal = Signal("DOGEIDR", "buy", 80, ["test"])
    account = {"balance_quote": 1_000_000}

    decision = risk.can_open_position(account, [], signal, 0)

    assert decision.allowed is True
    assert decision.notional == 75_000


def test_risk_blocks_when_total_exposure_limit_is_reached():
    settings = default_settings()
    risk = RiskManager(settings)
    signal = Signal("DOGEIDR", "buy", 80, ["test"])
    account = {"balance_quote": 660_000}
    open_positions = [{"symbol": "ADAIDR", "entry_notional": 340_000, "unrealized_pnl": 0}]

    decision = risk.can_open_position(account, open_positions, signal, 0)

    assert decision.allowed is False
    assert decision.reason == "batas total exposure tercapai"


def test_risk_blocks_when_cash_reserve_would_be_used():
    settings = replace(default_settings(), max_total_exposure_percent=120)
    risk = RiskManager(settings)
    signal = Signal("DOGEIDR", "buy", 80, ["test"])
    account = {"balance_quote": 60_000}
    open_positions = [{"symbol": "ADAIDR", "entry_notional": 240_000, "unrealized_pnl": 0}]

    decision = risk.can_open_position(account, open_positions, signal, 0)

    assert decision.allowed is False
    assert decision.reason == "cash reserve minimum tercapai"


def test_risk_counts_unrealized_loss_in_daily_loss_limit():
    settings = replace(default_settings(), daily_max_loss_percent=3.0)
    risk = RiskManager(settings)
    signal = Signal("DOGEIDR", "buy", 80, ["test"])
    account = {"balance_quote": 800_000}
    # Realized -10k + Unrealized -25k = -35k <= -30k (3% of 1M)
    open_positions = [{"symbol": "ADAIDR", "entry_notional": 200_000, "unrealized_pnl": -25_000}]

    decision = risk.can_open_position(account, open_positions, signal, -10_000)

    assert decision.allowed is False
    assert decision.reason == "batas rugi harian tercapai"


def test_paper_buy_and_sell_updates_account_and_trade_history():
    settings = default_settings()
    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", 100_000)
        try:
            broker = PaperBroker(settings, repo)
            signal = Signal("DOGEIDR", "buy", 85, ["test buy"])

            broker.buy(signal, ask_price=100_000_000, notional=50_000)
            position = repo.get_open_positions()[0]
            pnl = broker.sell(position, bid_price=101_000_000, reason="test sell")

            account = repo.get_account()
            trades = repo.recent_trades()

            assert repo.get_open_positions() == []
            assert len(trades) == 2
            assert account["balance_quote"] > 99_000
            assert pnl != 0
        finally:
            repo.close()


def test_paper_buy_rejects_zero_balance_without_creating_position():
    settings = default_settings()
    with TemporaryDirectory() as tmp:
        repo = TradingRepository(f"{tmp}/bot.sqlite3", 0.0)
        try:
            broker = PaperBroker(settings, repo)
            signal = Signal("DOGEIDR", "buy", 85, ["test buy"])
            with pytest.raises(ValueError, match="insufficient quote balance"):
                broker.buy(signal, ask_price=1000.0, notional=50_000)
            assert repo.get_open_positions() == []
        finally:
            repo.close()
