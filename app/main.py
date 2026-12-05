from __future__ import annotations

import logging
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, status as http_status
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles

from .bot import TradingBot
from .config import get_settings
from .exchange import create_market_data
from .repository import TradingRepository

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

settings = get_settings()
repository = TradingRepository(settings.db_path, settings.starting_balance)
market_data = create_market_data(settings)
bot = TradingBot(settings, repository, market_data)

app = FastAPI(title=settings.app_name)
security = HTTPBasic(auto_error=False)
static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


def require_dashboard_auth(credentials: HTTPBasicCredentials | None = Depends(security)) -> None:
    if not settings.dashboard_auth_enabled:
        return

    if credentials is None:
        raise HTTPException(
            status_code=http_status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Basic"},
        )

    username_ok = secrets.compare_digest(credentials.username, settings.dashboard_username)
    password_ok = secrets.compare_digest(credentials.password, settings.dashboard_password)
    if not (username_ok and password_ok):
        raise HTTPException(
            status_code=http_status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )


@app.on_event("startup")
async def startup() -> None:
    if settings.bot_autostart:
        await bot.start()


@app.on_event("shutdown")
async def shutdown() -> None:
    await bot.stop()
    await market_data.close()
    repository.close()


@app.get("/", dependencies=[Depends(require_dashboard_auth)])
async def dashboard() -> FileResponse:
    return FileResponse(static_dir / "index.html")


@app.get("/api/status", dependencies=[Depends(require_dashboard_auth)])
async def status() -> dict:
    account = repository.get_account()
    positions = repository.get_open_positions()
    unrealized = sum(float(position["unrealized_pnl"]) for position in positions)
    equity = float(account["balance_quote"]) + sum(
        float(position["entry_notional"]) + float(position["unrealized_pnl"]) for position in positions
    )
    return {
        "bot": bot.state(),
        "account": {
            **account,
            "equity_quote": equity,
            "unrealized_pnl": unrealized,
        },
        "stats_today": repository.trade_stats_today(),
        "open_positions": positions,
        "recent_trades": repository.recent_trades(20),
        "recent_signals": repository.recent_signals(40),
        "config": {
            "max_position_percent": settings.max_position_percent,
            "max_open_positions": settings.max_open_positions,
            "max_total_exposure_percent": settings.max_total_exposure_percent,
            "min_available_cash_percent": settings.min_available_cash_percent,
            "daily_max_loss_percent": settings.daily_max_loss_percent,
            "take_profit_percent": settings.take_profit_percent,
            "take_profit_net_percent": settings.take_profit_net_percent,
            "trailing_net_giveback_percent": settings.trailing_net_giveback_percent,
            "max_entry_correlation": settings.max_entry_correlation,
            "max_market_impact_percent": settings.max_market_impact_percent,
            "min_top_level_fill_percent": settings.min_top_level_fill_percent,
            "thin_book_liquidation_penalty_percent": settings.thin_book_liquidation_penalty_percent,
            "mode": settings.trading_mode,
            "exchange": settings.exchange,
            "quote_asset": settings.quote_asset,
        },
    }


@app.get("/api/positions", dependencies=[Depends(require_dashboard_auth)])
async def positions() -> list[dict]:
    return repository.get_open_positions()


@app.get("/api/trades", dependencies=[Depends(require_dashboard_auth)])
async def trades(limit: int = 50) -> list[dict]:
    return repository.recent_trades(limit)


@app.get("/api/signals", dependencies=[Depends(require_dashboard_auth)])
async def signals(limit: int = 100) -> list[dict]:
    return repository.recent_signals(limit)


@app.post("/api/bot/start", dependencies=[Depends(require_dashboard_auth)])
async def start_bot() -> dict:
    return await bot.start()


@app.post("/api/bot/stop", dependencies=[Depends(require_dashboard_auth)])
async def stop_bot() -> dict:
    return await bot.stop()
