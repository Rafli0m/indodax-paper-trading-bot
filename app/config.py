from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_env_file(path: str = ".env") -> None:
    env_path = Path(path)
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _get_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _get_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    return float(value)


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    return int(value)


def _get_csv(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(item.strip().upper() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    app_name: str
    exchange: str
    trading_mode: str
    starting_balance: float
    quote_asset: str
    exchange_base_url: str
    http_verify_ssl: bool
    db_path: str
    max_position_percent: float
    max_open_positions: int
    daily_max_loss_percent: float
    min_quote_volume: float
    min_position_notional: float
    min_order_book_notional: float
    preferred_bases: tuple[str, ...]
    excluded_bases: tuple[str, ...]
    max_spread_percent: float
    entry_score_threshold: float
    entry_min_imbalance: float
    max_short_momentum_drop_percent: float
    max_volatility_percent: float
    recovery_min_imbalance: float
    recovery_min_momentum_percent: float
    take_profit_percent: float
    trailing_stop_percent: float
    take_profit_net_percent: float
    trailing_net_giveback_percent: float
    hard_stop_loss_percent: float
    hold_max_drawdown_percent: float
    hard_stop_loss_net_percent: float
    hold_max_drawdown_net_percent: float
    fee_percent: float
    slippage_percent: float
    max_total_exposure_percent: float
    min_available_cash_percent: float
    max_market_impact_percent: float
    min_top_level_fill_percent: float
    thin_book_liquidation_penalty_percent: float
    correlation_lookback: int
    max_entry_correlation: float
    symbol_scan_limit: int
    scan_interval_seconds: int
    live_trading_enabled: bool
    bot_autostart: bool
    dashboard_auth_enabled: bool
    dashboard_username: str
    dashboard_password: str

    @property
    def is_paper(self) -> bool:
        return self.trading_mode.lower() == "paper"


def get_settings() -> Settings:
    _load_env_file()
    return Settings(
        app_name=os.getenv("APP_NAME", "Indodax IDR Paper Bot"),
        exchange=os.getenv("EXCHANGE", "indodax").lower(),
        trading_mode=os.getenv("TRADING_MODE", "paper").lower(),
        starting_balance=_get_float("STARTING_BALANCE", _get_float("STARTING_BALANCE_USDT", 1_000_000.0)),
        quote_asset=os.getenv("QUOTE_ASSET", "IDR").upper(),
        exchange_base_url=os.getenv("EXCHANGE_BASE_URL", os.getenv("BINANCE_BASE_URL", "https://indodax.com")).rstrip("/"),
        http_verify_ssl=_get_bool("HTTP_VERIFY_SSL", True),
        db_path=os.getenv("DB_PATH", "data/indodax_paper.sqlite3"),
        max_position_percent=_get_float("MAX_POSITION_PERCENT", 10.0),
        max_open_positions=_get_int("MAX_OPEN_POSITIONS", 3),
        daily_max_loss_percent=_get_float("DAILY_MAX_LOSS_PERCENT", 3.0),
        min_quote_volume=_get_float("MIN_QUOTE_VOLUME", _get_float("MIN_QUOTE_VOLUME_USDT", 500_000_000.0)),
        min_position_notional=_get_float("MIN_POSITION_NOTIONAL", 50_000.0),
        min_order_book_notional=_get_float("MIN_ORDER_BOOK_NOTIONAL", 25_000_000.0),
        preferred_bases=_get_csv(
            "PREFERRED_BASES",
            "",
        ),
        excluded_bases=_get_csv("EXCLUDED_BASES", "BTC,ETH,BNB,SOL,XRP"),
        max_spread_percent=_get_float("MAX_SPREAD_PERCENT", 0.35),
        entry_score_threshold=_get_float("ENTRY_SCORE_THRESHOLD", 72.0),
        entry_min_imbalance=_get_float("ENTRY_MIN_IMBALANCE", -0.12),
        max_short_momentum_drop_percent=_get_float("MAX_SHORT_MOMENTUM_DROP_PERCENT", 0.08),
        max_volatility_percent=_get_float("MAX_VOLATILITY_PERCENT", 3.0),
        recovery_min_imbalance=_get_float("RECOVERY_MIN_IMBALANCE", -0.05),
        recovery_min_momentum_percent=_get_float("RECOVERY_MIN_MOMENTUM_PERCENT", -0.12),
        take_profit_percent=_get_float("TAKE_PROFIT_PERCENT", 0.6),
        trailing_stop_percent=_get_float("TRAILING_STOP_PERCENT", 0.35),
        take_profit_net_percent=_get_float("TAKE_PROFIT_NET_PERCENT", 0.35),
        trailing_net_giveback_percent=_get_float("TRAILING_NET_GIVEBACK_PERCENT", 0.20),
        hard_stop_loss_percent=_get_float("HARD_STOP_LOSS_PERCENT", 2.0),
        hold_max_drawdown_percent=_get_float("HOLD_MAX_DRAWDOWN_PERCENT", 4.0),
        hard_stop_loss_net_percent=_get_float("HARD_STOP_LOSS_NET_PERCENT", 1.8),
        hold_max_drawdown_net_percent=_get_float("HOLD_MAX_DRAWDOWN_NET_PERCENT", 3.0),
        fee_percent=_get_float("FEE_PERCENT", 0.31),
        slippage_percent=_get_float("SLIPPAGE_PERCENT", 0.05),
        max_total_exposure_percent=_get_float("MAX_TOTAL_EXPOSURE_PERCENT", 35.0),
        min_available_cash_percent=_get_float("MIN_AVAILABLE_CASH_PERCENT", 20.0),
        max_market_impact_percent=_get_float("MAX_MARKET_IMPACT_PERCENT", 0.30),
        min_top_level_fill_percent=_get_float("MIN_TOP_LEVEL_FILL_PERCENT", 35.0),
        thin_book_liquidation_penalty_percent=_get_float("THIN_BOOK_LIQUIDATION_PENALTY_PERCENT", 1.0),
        correlation_lookback=_get_int("CORRELATION_LOOKBACK", 30),
        max_entry_correlation=_get_float("MAX_ENTRY_CORRELATION", 0.70),
        symbol_scan_limit=_get_int("SYMBOL_SCAN_LIMIT", 12),
        scan_interval_seconds=_get_int("SCAN_INTERVAL_SECONDS", 20),
        live_trading_enabled=_get_bool("LIVE_TRADING_ENABLED", False),
        bot_autostart=_get_bool("BOT_AUTOSTART", False),
        dashboard_auth_enabled=_get_bool("DASHBOARD_AUTH_ENABLED", True),
        dashboard_username=os.getenv("DASHBOARD_USERNAME", "admin"),
        dashboard_password=os.getenv("DASHBOARD_PASSWORD", "change-me"),
    )
