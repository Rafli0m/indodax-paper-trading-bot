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
        if not self.settings.is_paper:
            return RiskDecision(False, "live trading belum tersedia")

        if signal.action != "buy":
            return RiskDecision(False, "signal bukan buy")

        if any(position["symbol"] == signal.symbol for position in open_positions):
            return RiskDecision(False, "posisi symbol ini sudah terbuka")

        if len(open_positions) >= self.settings.max_open_positions:
            return RiskDecision(False, "jumlah posisi aktif sudah maksimum")

        balance = float(account["balance_quote"])
        unrealized = sum(float(position.get("unrealized_pnl", 0.0)) for position in open_positions)
        open_exposure = sum(
            max(0.0, float(position["entry_notional"]) + float(position.get("unrealized_pnl", 0.0)))
            for position in open_positions
        )
        equity = balance + open_exposure
        if equity <= 0:
            return RiskDecision(False, "equity tidak cukup untuk posisi baru")

        effective_daily_pnl = realized_pnl_today + unrealized
        start_of_day_equity = max(self.settings.min_position_notional, equity - effective_daily_pnl)
        daily_loss_base = min(self.settings.starting_balance, start_of_day_equity)
        max_daily_loss = daily_loss_base * self.settings.daily_max_loss_percent / 100
        if effective_daily_pnl <= -max_daily_loss:
            return RiskDecision(False, "batas rugi harian tercapai")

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
