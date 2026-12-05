from __future__ import annotations

from .config import Settings
from .domain import RiskDecision, Signal


class RiskManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def can_open_position(
        self,
        account: dict,
        open_positions: list[dict],
        signal: Signal,
        realized_pnl_today: float,
    ) -> RiskDecision:
        if not self.settings.is_paper and not self.settings.live_trading_enabled:
            return RiskDecision(False, "live trading terkunci")

        if signal.action != "buy":
            return RiskDecision(False, "signal bukan buy")

        if any(position["symbol"] == signal.symbol for position in open_positions):
            return RiskDecision(False, "posisi symbol ini sudah terbuka")

        if len(open_positions) >= self.settings.max_open_positions:
            return RiskDecision(False, "jumlah posisi aktif sudah maksimum")

        start_balance = self.settings.starting_balance
        max_daily_loss = start_balance * self.settings.daily_max_loss_percent / 100
        if realized_pnl_today <= -max_daily_loss:
            return RiskDecision(False, "batas rugi harian tercapai")

        balance = float(account["balance_quote"])
        open_exposure = sum(float(position["entry_notional"]) for position in open_positions)
        unrealized = sum(float(position.get("unrealized_pnl", 0.0)) for position in open_positions)
        equity = balance + open_exposure + unrealized
        if equity <= 0:
            return RiskDecision(False, "equity tidak cukup untuk posisi baru")

        max_total_exposure = equity * self.settings.max_total_exposure_percent / 100
        remaining_exposure = max_total_exposure - open_exposure
        if remaining_exposure < self.settings.min_position_notional:
            return RiskDecision(False, "batas total exposure tercapai")

        required_cash_reserve = equity * self.settings.min_available_cash_percent / 100
        spendable_cash = balance - required_cash_reserve
        if spendable_cash < self.settings.min_position_notional:
            return RiskDecision(False, "cash reserve minimum tercapai")

        notional = equity * self.settings.max_position_percent / 100
        notional = min(notional, balance, remaining_exposure, spendable_cash)
        if notional < self.settings.min_position_notional:
            return RiskDecision(False, "saldo terlalu kecil untuk posisi baru")

        return RiskDecision(True, "risk check lolos", round(notional, 8))
