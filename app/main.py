from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status as http_status
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from .bot import TradingBot
from .config import Settings, get_settings
from .exchange import MarketDataClient, create_market_data
from .repository import TradingRepository

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
_ALLOWED_STATIC_FILES = {
    "app.js",
    "styles.css",
    "assets/brand-logo.jpg",
    "assets/hero-visual.jpg",
    "assets/empty-radar.jpg",
    "assets/favicon.svg",
    "assets/icons.svg",
}


def create_app(
    settings: Settings | None = None,
    repository: TradingRepository | None = None,
    market_data: MarketDataClient | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    security = HTTPBasic(auto_error=False)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        owns_repo = repository is None
        owns_market_data = market_data is None
        repo = repository or TradingRepository(app_settings.db_path, app_settings.starting_balance)
        client = market_data or create_market_data(app_settings)
        bot = TradingBot(app_settings, repo, client)

        application.state.settings = app_settings
        application.state.repository = repo
        application.state.market_data = client
        application.state.bot = bot

        if app_settings.dashboard_auth_enabled and app_settings.dashboard_password == "change-me":
            logger.warning(
                "DASHBOARD_PASSWORD is still set to the default 'change-me'. Change it in .env before exposing this server."
            )

        if app_settings.bot_autostart:
            await bot.start()

        try:
            yield
        finally:
            await bot.stop()
            if owns_market_data:
                await client.close()
            if owns_repo:
                repo.close()

    docs_enabled = not app_settings.dashboard_auth_enabled
    application = FastAPI(
        title=app_settings.app_name,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'",
        )
        return response

    def require_dashboard_auth(credentials: HTTPBasicCredentials | None = Depends(security)) -> None:
        if not app_settings.dashboard_auth_enabled:
            return

        if credentials is None:
            raise HTTPException(
                status_code=http_status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
                headers={"WWW-Authenticate": "Basic"},
            )

        username_ok = secrets.compare_digest(
            credentials.username.encode("utf-8"),
            app_settings.dashboard_username.encode("utf-8"),
        )
        password_ok = secrets.compare_digest(
            credentials.password.encode("utf-8"),
            app_settings.dashboard_password.encode("utf-8"),
        )
        if not (username_ok and password_ok):
            raise HTTPException(
                status_code=http_status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials",
                headers={"WWW-Authenticate": "Basic"},
            )

    def require_csrf_header(x_requested_with: str | None = Header(default=None)) -> None:
        if x_requested_with != "XMLHttpRequest":
            raise HTTPException(
                status_code=http_status.HTTP_403_FORBIDDEN,
                detail="Missing required X-Requested-With header",
            )

    @application.get("/", dependencies=[Depends(require_dashboard_auth)])
    async def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @application.get("/static/{asset_path:path}", dependencies=[Depends(require_dashboard_auth)])
    async def static_asset(asset_path: str) -> FileResponse:
        normalized = asset_path.replace("\\", "/").lstrip("/")
        if normalized not in _ALLOWED_STATIC_FILES:
            raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="Asset not found")
        target = (STATIC_DIR / normalized).resolve()
        if not target.is_file() or STATIC_DIR.resolve() not in target.parents:
            raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="Asset not found")
        return FileResponse(target)

    @application.get("/api/status", dependencies=[Depends(require_dashboard_auth)])
    async def status(request: Request) -> dict:
        repo: TradingRepository = request.app.state.repository
        bot: TradingBot = request.app.state.bot

        def load_snapshot() -> dict:
            account = repo.get_account()
            positions = repo.get_open_positions()
            unrealized = sum(float(position["unrealized_pnl"]) for position in positions)
            open_value = sum(
                max(0.0, float(position["entry_notional"]) + float(position["unrealized_pnl"]))
                for position in positions
            )
            equity = float(account["balance_quote"]) + open_value
            return {
                "bot": bot.state(),
                "account": {
                    **account,
                    "equity_quote": equity,
                    "unrealized_pnl": unrealized,
                },
                "stats_today": repo.trade_stats_today(app_settings.daily_timezone),
                "open_positions": positions,
                "recent_trades": repo.recent_trades(20),
                "recent_signals": repo.recent_signals(40),
                "config": {
                    "max_position_percent": app_settings.max_position_percent,
                    "max_open_positions": app_settings.max_open_positions,
                    "max_total_exposure_percent": app_settings.max_total_exposure_percent,
                    "min_available_cash_percent": app_settings.min_available_cash_percent,
                    "daily_max_loss_percent": app_settings.daily_max_loss_percent,
                    "take_profit_net_percent": app_settings.take_profit_net_percent,
                    "trailing_activation_net_percent": app_settings.trailing_activation_net_percent,
                    "trailing_net_giveback_percent": app_settings.trailing_net_giveback_percent,
                    "hard_stop_loss_net_percent": app_settings.hard_stop_loss_net_percent,
                    "hold_max_drawdown_net_percent": app_settings.hold_max_drawdown_net_percent,
                    "max_hold_minutes": app_settings.max_hold_minutes,
                    "max_entry_correlation": app_settings.max_entry_correlation,
                    "max_market_impact_percent": app_settings.max_market_impact_percent,
                    "min_top_level_fill_percent": app_settings.min_top_level_fill_percent,
                    "thin_book_liquidation_penalty_percent": app_settings.thin_book_liquidation_penalty_percent,
                    "daily_timezone": app_settings.daily_timezone,
                    "mode": app_settings.trading_mode,
                    "exchange": app_settings.exchange,
                    "quote_asset": app_settings.quote_asset,
                },
            }

        return await asyncio.to_thread(load_snapshot)

    @application.get("/api/positions", dependencies=[Depends(require_dashboard_auth)])
    async def positions(request: Request) -> list[dict]:
        repo: TradingRepository = request.app.state.repository
        return await asyncio.to_thread(repo.get_open_positions)

    @application.get("/api/trades", dependencies=[Depends(require_dashboard_auth)])
    async def trades(request: Request, limit: int = Query(default=50, ge=1, le=500)) -> list[dict]:
        repo: TradingRepository = request.app.state.repository
        return await asyncio.to_thread(repo.recent_trades, limit)

    @application.get("/api/signals", dependencies=[Depends(require_dashboard_auth)])
    async def signals(request: Request, limit: int = Query(default=100, ge=1, le=500)) -> list[dict]:
        repo: TradingRepository = request.app.state.repository
        return await asyncio.to_thread(repo.recent_signals, limit)

    @application.post(
        "/api/bot/start",
        dependencies=[Depends(require_dashboard_auth), Depends(require_csrf_header)],
    )
    async def start_bot(request: Request) -> dict:
        bot: TradingBot = request.app.state.bot
        return await bot.start()

    @application.post(
        "/api/bot/stop",
        dependencies=[Depends(require_dashboard_auth), Depends(require_csrf_header)],
    )
    async def stop_bot(request: Request) -> dict:
        bot: TradingBot = request.app.state.bot
        return await bot.stop()

    return application


app = create_app()
