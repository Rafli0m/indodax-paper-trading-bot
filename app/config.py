from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _strip_matching_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def _load_env_file(path: str | Path | None = None) -> None:
    env_path = Path(path) if path is not None else PROJECT_ROOT / ".env"
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), _strip_matching_quotes(value.strip()))


def _get_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _get_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return float(value)


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or not value.strip():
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
    order_book_depth_band_percent: float
    preferred_bases: tuple[str, ...]
    excluded_bases: tuple[str, ...]
    max_spread_percent: float
    entry_score_threshold: float
    entry_min_imbalance: float
    max_short_momentum_drop_percent: float
    max_volatility_percent: float
    min_entry_candles: int
    recovery_min_imbalance: float
    recovery_min_momentum_percent: float
    take_profit_net_percent: float
    trailing_activation_net_percent: float
    trailing_net_giveback_percent: float
    hard_stop_loss_net_percent: float
    hold_max_drawdown_net_percent: float
    max_hold_minutes: int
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
    signal_retention_limit: int
    daily_timezone: str
    live_trading_enabled: bool
    bot_autostart: bool
    dashboard_auth_enabled: bool
    dashboard_username: str
    dashboard_password: str

    def __post_init__(self) -> None:
        if self.trading_mode.lower() != "paper" or self.live_trading_enabled:
            raise ValueError(
                "Live trading adapter is not implemented; TRADING_MODE must remain 'paper' and LIVE_TRADING_ENABLED must remain false"
            )
        if self.exchange.lower() not in {"indodax", "binance"}:
            raise ValueError(f"Unsupported EXCHANGE: {self.exchange}")
        if self.starting_balance <= 0:
            raise ValueError("STARTING_BALANCE must be > 0")
        if self.max_open_positions < 1:
            raise ValueError("MAX_OPEN_POSITIONS must be >= 1")
        if self.max_position_percent <= 0 or self.max_position_percent > 100:
            raise ValueError("MAX_POSITION_PERCENT must be in (0, 100]")
        if self.daily_max_loss_percent <= 0 or self.daily_max_loss_percent > 100:
            raise ValueError("DAILY_MAX_LOSS_PERCENT must be in (0, 100]")
        if self.min_position_notional <= 0:
            raise ValueError("MIN_POSITION_NOTIONAL must be > 0")
        if self.min_order_book_notional <= 0:
            raise ValueError("MIN_ORDER_BOOK_NOTIONAL must be > 0")
        if self.order_book_depth_band_percent <= 0:
            raise ValueError("ORDER_BOOK_DEPTH_BAND_PERCENT must be > 0")
        if self.max_spread_percent <= 0:
            raise ValueError("MAX_SPREAD_PERCENT must be > 0")
        if self.max_volatility_percent <= 0:
            raise ValueError("MAX_VOLATILITY_PERCENT must be > 0")
        if self.min_entry_candles < 2:
            raise ValueError("MIN_ENTRY_CANDLES must be >= 2")
        if self.take_profit_net_percent <= 0:
            raise ValueError("TAKE_PROFIT_NET_PERCENT must be > 0")
        if self.trailing_activation_net_percent <= 0:
            raise ValueError("TRAILING_ACTIVATION_NET_PERCENT must be > 0")
        if self.trailing_net_giveback_percent <= 0:
            raise ValueError("TRAILING_NET_GIVEBACK_PERCENT must be > 0")
        if self.hard_stop_loss_net_percent <= 0:
            raise ValueError("HARD_STOP_LOSS_NET_PERCENT must be > 0")
        if self.hold_max_drawdown_net_percent < self.hard_stop_loss_net_percent:
            raise ValueError("HOLD_MAX_DRAWDOWN_NET_PERCENT must be >= HARD_STOP_LOSS_NET_PERCENT")
        if self.max_hold_minutes < 0:
            raise ValueError("MAX_HOLD_MINUTES must be >= 0")
        if self.fee_percent < 0 or self.slippage_percent < 0:
            raise ValueError("FEE_PERCENT and SLIPPAGE_PERCENT must be >= 0")
        if self.thin_book_liquidation_penalty_percent < 0 or self.thin_book_liquidation_penalty_percent >= 100:
            raise ValueError("THIN_BOOK_LIQUIDATION_PENALTY_PERCENT must be in [0, 100)")
        if self.correlation_lookback < 5:
            raise ValueError("CORRELATION_LOOKBACK must be >= 5")
        if self.symbol_scan_limit < 1:
            raise ValueError("SYMBOL_SCAN_LIMIT must be >= 1")
        if self.scan_interval_seconds < 1:
            raise ValueError("SCAN_INTERVAL_SECONDS must be >= 1")
        if self.signal_retention_limit < 100:
            raise ValueError("SIGNAL_RETENTION_LIMIT must be >= 100")

    @property
    def is_paper(self) -> bool:
        return self.trading_mode.lower() == "paper"


def default_settings() -> Settings:
    """Return deterministic code defaults independent of environment variables or .env."""
    return Settings(
        app_name="Indodax IDR Paper Bot",
        exchange="indodax",
        trading_mode="paper",
        starting_balance=1_000_000.0,
        quote_asset="IDR",
        exchange_base_url="https://indodax.com",
        http_verify_ssl=True,
        db_path="data/indodax_paper.sqlite3",
        max_position_percent=7.5,
        max_open_positions=4,
        daily_max_loss_percent=3.0,
        min_quote_volume=250_000_000.0,
        min_position_notional=50_000.0,
        min_order_book_notional=25_000_000.0,
        order_book_depth_band_percent=2.0,
        preferred_bases=(),
        excluded_bases=("BTC", "ETH", "BNB", "SOL", "XRP"),
        max_spread_percent=0.35,
        entry_score_threshold=68.0,
        entry_min_imbalance=0.02,
        max_short_momentum_drop_percent=0.05,
        max_volatility_percent=5.0,
        min_entry_candles=10,
        recovery_min_imbalance=-0.12,
        recovery_min_momentum_percent=-0.20,
        take_profit_net_percent=1.20,
        trailing_activation_net_percent=0.45,
        trailing_net_giveback_percent=0.20,
        hard_stop_loss_net_percent=1.00,
        hold_max_drawdown_net_percent=1.80,
        max_hold_minutes=60,
        fee_percent=0.31,
        slippage_percent=0.05,
        max_total_exposure_percent=35.0,
        min_available_cash_percent=20.0,
        max_market_impact_percent=0.30,
        min_top_level_fill_percent=35.0,
        thin_book_liquidation_penalty_percent=1.0,
        correlation_lookback=30,
        max_entry_correlation=0.70,
        symbol_scan_limit=20,
        scan_interval_seconds=15,
        signal_retention_limit=5000,
        daily_timezone="Asia/Jakarta",
        live_trading_enabled=False,
        bot_autostart=False,
        dashboard_auth_enabled=True,
        dashboard_username="admin",
        dashboard_password="change-me",
    )


def get_settings(load_env: bool = True, env_path: str | Path | None = None) -> Settings:
    if load_env:
        _load_env_file(env_path)
    defaults = default_settings()
    return Settings(
        app_name=os.getenv("APP_NAME", defaults.app_name),
        exchange=os.getenv("EXCHANGE", defaults.exchange).lower(),
        trading_mode=os.getenv("TRADING_MODE", defaults.trading_mode).lower(),
        starting_balance=_get_float(
            "STARTING_BALANCE",
            _get_float("STARTING_BALANCE_USDT", defaults.starting_balance),
        ),
        quote_asset=os.getenv("QUOTE_ASSET", defaults.quote_asset).upper(),
        exchange_base_url=os.getenv(
            "EXCHANGE_BASE_URL",
            os.getenv("BINANCE_BASE_URL", defaults.exchange_base_url),
        ).rstrip("/"),
        http_verify_ssl=_get_bool("HTTP_VERIFY_SSL", defaults.http_verify_ssl),
        db_path=os.getenv("DB_PATH", defaults.db_path),
        max_position_percent=_get_float("MAX_POSITION_PERCENT", defaults.max_position_percent),
        max_open_positions=_get_int("MAX_OPEN_POSITIONS", defaults.max_open_positions),
        daily_max_loss_percent=_get_float("DAILY_MAX_LOSS_PERCENT", defaults.daily_max_loss_percent),
        min_quote_volume=_get_float(
            "MIN_QUOTE_VOLUME",
            _get_float("MIN_QUOTE_VOLUME_USDT", defaults.min_quote_volume),
        ),
        min_position_notional=_get_float("MIN_POSITION_NOTIONAL", defaults.min_position_notional),
        min_order_book_notional=_get_float("MIN_ORDER_BOOK_NOTIONAL", defaults.min_order_book_notional),
        order_book_depth_band_percent=_get_float(
            "ORDER_BOOK_DEPTH_BAND_PERCENT",
            defaults.order_book_depth_band_percent,
        ),
        preferred_bases=_get_csv("PREFERRED_BASES", ",".join(defaults.preferred_bases)),
        excluded_bases=_get_csv("EXCLUDED_BASES", ",".join(defaults.excluded_bases)),
        max_spread_percent=_get_float("MAX_SPREAD_PERCENT", defaults.max_spread_percent),
        entry_score_threshold=_get_float("ENTRY_SCORE_THRESHOLD", defaults.entry_score_threshold),
        entry_min_imbalance=_get_float("ENTRY_MIN_IMBALANCE", defaults.entry_min_imbalance),
        max_short_momentum_drop_percent=_get_float(
            "MAX_SHORT_MOMENTUM_DROP_PERCENT",
            defaults.max_short_momentum_drop_percent,
        ),
        max_volatility_percent=_get_float("MAX_VOLATILITY_PERCENT", defaults.max_volatility_percent),
        min_entry_candles=_get_int("MIN_ENTRY_CANDLES", defaults.min_entry_candles),
        recovery_min_imbalance=_get_float("RECOVERY_MIN_IMBALANCE", defaults.recovery_min_imbalance),
        recovery_min_momentum_percent=_get_float(
            "RECOVERY_MIN_MOMENTUM_PERCENT",
            defaults.recovery_min_momentum_percent,
        ),
        take_profit_net_percent=_get_float("TAKE_PROFIT_NET_PERCENT", defaults.take_profit_net_percent),
        trailing_activation_net_percent=_get_float(
            "TRAILING_ACTIVATION_NET_PERCENT",
            defaults.trailing_activation_net_percent,
        ),
        trailing_net_giveback_percent=_get_float(
            "TRAILING_NET_GIVEBACK_PERCENT",
            defaults.trailing_net_giveback_percent,
        ),
        hard_stop_loss_net_percent=_get_float("HARD_STOP_LOSS_NET_PERCENT", defaults.hard_stop_loss_net_percent),
        hold_max_drawdown_net_percent=_get_float(
            "HOLD_MAX_DRAWDOWN_NET_PERCENT",
            defaults.hold_max_drawdown_net_percent,
        ),
        max_hold_minutes=_get_int("MAX_HOLD_MINUTES", defaults.max_hold_minutes),
        fee_percent=_get_float("FEE_PERCENT", defaults.fee_percent),
        slippage_percent=_get_float("SLIPPAGE_PERCENT", defaults.slippage_percent),
        max_total_exposure_percent=_get_float(
            "MAX_TOTAL_EXPOSURE_PERCENT",
            defaults.max_total_exposure_percent,
        ),
        min_available_cash_percent=_get_float(
            "MIN_AVAILABLE_CASH_PERCENT",
            defaults.min_available_cash_percent,
        ),
        max_market_impact_percent=_get_float("MAX_MARKET_IMPACT_PERCENT", defaults.max_market_impact_percent),
        min_top_level_fill_percent=_get_float(
            "MIN_TOP_LEVEL_FILL_PERCENT",
            defaults.min_top_level_fill_percent,
        ),
        thin_book_liquidation_penalty_percent=_get_float(
            "THIN_BOOK_LIQUIDATION_PENALTY_PERCENT",
            defaults.thin_book_liquidation_penalty_percent,
        ),
        correlation_lookback=_get_int("CORRELATION_LOOKBACK", defaults.correlation_lookback),
        max_entry_correlation=_get_float("MAX_ENTRY_CORRELATION", defaults.max_entry_correlation),
        symbol_scan_limit=_get_int("SYMBOL_SCAN_LIMIT", defaults.symbol_scan_limit),
        scan_interval_seconds=_get_int("SCAN_INTERVAL_SECONDS", defaults.scan_interval_seconds),
        signal_retention_limit=_get_int("SIGNAL_RETENTION_LIMIT", defaults.signal_retention_limit),
        daily_timezone=os.getenv("DAILY_TIMEZONE", defaults.daily_timezone),
        live_trading_enabled=_get_bool("LIVE_TRADING_ENABLED", defaults.live_trading_enabled),
        bot_autostart=_get_bool("BOT_AUTOSTART", defaults.bot_autostart),
        dashboard_auth_enabled=_get_bool("DASHBOARD_AUTH_ENABLED", defaults.dashboard_auth_enabled),
        dashboard_username=os.getenv("DASHBOARD_USERNAME", defaults.dashboard_username),
        dashboard_password=os.getenv("DASHBOARD_PASSWORD", defaults.dashboard_password),
    )
