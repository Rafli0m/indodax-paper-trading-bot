import base64
from dataclasses import replace
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app.config import default_settings
from app.main import create_app


class DummyMarketData:
    async def close(self):
        return None

    async def get_tickers(self):
        return []

    async def get_order_book(self, symbol: str, limit: int = 50):
        raise NotImplementedError

    async def get_candles(self, symbol: str, interval: str = "1m", limit: int = 30):
        return []

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30):
        return []


def basic_auth_header(username: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def test_dashboard_auth_protects_routes_static_docs_and_handles_unicode():
    with TemporaryDirectory() as tmp:
        settings = replace(
            default_settings(),
            db_path=f"{tmp}/api.sqlite3",
            dashboard_auth_enabled=True,
            dashboard_username="admin",
            dashboard_password="secret-password",
        )
        app = create_app(settings=settings, market_data=DummyMarketData())
        with TestClient(app) as client:
            assert client.get("/").status_code == 401
            assert client.get("/api/status").status_code == 401
            assert client.get("/static/app.js").status_code == 401
            assert client.get("/static/index.html").status_code == 401
            assert client.get("/docs").status_code == 404
            assert client.get("/openapi.json").status_code == 404

            # Non-ASCII credentials must return 401, never 500 TypeError.
            unicode_res = client.get("/api/status", headers=basic_auth_header("üser", "päss"))
            assert unicode_res.status_code == 401

            auth = basic_auth_header("admin", "secret-password")
            ok_res = client.get("/api/status", headers=auth)
            assert ok_res.status_code == 200
            assert ok_res.headers["X-Frame-Options"] == "DENY"
            assert ok_res.headers["X-Content-Type-Options"] == "nosniff"
            assert client.get("/static/app.js", headers=auth).status_code == 200
            assert client.get("/static/styles.css", headers=auth).status_code == 200
            assert client.get("/static/assets/brand-logo.jpg", headers=auth).status_code == 200
            assert client.get("/static/assets/hero-visual.jpg", headers=auth).status_code == 200
            assert client.get("/static/assets/empty-radar.jpg", headers=auth).status_code == 200
            assert client.get("/static/assets/favicon.svg", headers=auth).status_code == 200
            assert client.get("/static/assets/icons.svg", headers=auth).status_code == 200
            assert client.get("/static/assets/brand-logo.jpg").status_code == 401
            assert client.get("/static/index.html", headers=auth).status_code == 404
            assert client.get("/static/../config.py", headers=auth).status_code == 404


def test_api_enforces_csrf_header_and_query_limit_bounds():
    with TemporaryDirectory() as tmp:
        settings = replace(
            default_settings(),
            db_path=f"{tmp}/api.sqlite3",
            dashboard_auth_enabled=True,
            dashboard_username="admin",
            dashboard_password="secret-password",
        )
        app = create_app(settings=settings, market_data=DummyMarketData())
        auth = basic_auth_header("admin", "secret-password")
        with TestClient(app) as client:
            # Negative or huge limit must be rejected by validation (422).
            assert client.get("/api/signals?limit=-1", headers=auth).status_code == 422
            assert client.get("/api/trades?limit=999999", headers=auth).status_code == 422
            assert client.get("/api/signals?limit=25", headers=auth).status_code == 200

            # POST without CSRF header is blocked (403).
            assert client.post("/api/bot/start", headers=auth).status_code == 403
            assert client.post("/api/bot/stop", headers=auth).status_code == 403

            # POST with CSRF header succeeds.
            csrf_headers = {**auth, "X-Requested-With": "XMLHttpRequest"}
            start_res = client.post("/api/bot/start", headers=csrf_headers)
            assert start_res.status_code == 200
            assert start_res.json()["running"] is True

            stop_res = client.post("/api/bot/stop", headers=csrf_headers)
            assert stop_res.status_code == 200
            assert stop_res.json()["running"] is False
