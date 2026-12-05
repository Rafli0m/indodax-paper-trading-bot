# Indodax IDR Paper Bot

Paper-trading bot for Indodax IDR market data. It scans liquid IDR pairs, scores near-mid order book liquidity and short-term momentum, simulates market-style fills with fees and slippage, manages fee-adjusted exits (hard take profit, trailing stop, hard stop loss, and time stop), and displays decisions in an authenticated web dashboard.

This project does not guarantee profit. Only paper trading mode is implemented.

## Quick Start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# Edit .env and change DASHBOARD_PASSWORD before starting
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Open `http://127.0.0.1:8000`, log in with your dashboard credentials, then press **Start**.

> **Important:** Always run with a single worker (`--workers 1`). Running multiple uvicorn workers would spawn concurrent bot loops sharing the same SQLite database.

## What It Does

- Selects liquid IDR pairs while excluding stablecoins, major pairs (configurable via `EXCLUDED_BASES`), and leveraged token suffixes (`BTCUP`, `ETHDOWN`, `3L`/`3S`, etc.) without blocking valid spot tickers like `JUP` or `SUPER`.
- Evaluates near-mid order book depth (`ORDER_BOOK_DEPTH_BAND_PERCENT`), spread, order book imbalance, short-term momentum, and 30-minute volatility, requiring at least `MIN_ENTRY_CANDLES` candles.
- Ranks passing `buy` candidates by entry score descending, filters timestamp-aligned return correlation against open positions, enforces portfolio risk & cash reserve rules, and checks simulated market impact.
- Executes atomic SQLite paper fills (balance + position + trade in one transaction) and manages exits via net take profit, trailing net giveback, recovery-aware stop loss, max drawdown cap, and scalping time stop (`MAX_HOLD_MINUTES`).
- Automatically prunes historical signals (`SIGNAL_RETENTION_LIMIT`) and computes daily stats in `DAILY_TIMEZONE` (default `Asia/Jakarta`).

## Safety Defaults

Aligned with `.env.example` and `app/config.py`:

- `EXCHANGE=indodax`
- `TRADING_MODE=paper` (locked; live mode raises a startup validation error)
- `EXCHANGE_BASE_URL=https://indodax.com`
- `QUOTE_ASSET=IDR`
- `STARTING_BALANCE=1000000`
- `MAX_POSITION_PERCENT=7.5`
- `MAX_OPEN_POSITIONS=4`
- `MAX_TOTAL_EXPOSURE_PERCENT=35`
- `MIN_AVAILABLE_CASH_PERCENT=20`
- `MIN_POSITION_NOTIONAL=50000`
- `DAILY_MAX_LOSS_PERCENT=3.0` (realized + unrealized daily loss)
- `TAKE_PROFIT_NET_PERCENT=1.20`
- `TRAILING_ACTIVATION_NET_PERCENT=0.45`
- `TRAILING_NET_GIVEBACK_PERCENT=0.20`
- `HARD_STOP_LOSS_NET_PERCENT=1.00`
- `HOLD_MAX_DRAWDOWN_NET_PERCENT=1.80`
- `MAX_HOLD_MINUTES=60`
- `EXCLUDED_BASES=BTC,ETH,BNB,SOL,XRP`
- `LIVE_TRADING_ENABLED=false`
- `DASHBOARD_AUTH_ENABLED=true`

## Security Notes

- Always change `DASHBOARD_PASSWORD` from `change-me` in `.env`.
- Keep the server bound to `127.0.0.1` or place it behind an HTTPS reverse proxy before exposing it beyond localhost.
- When `DASHBOARD_AUTH_ENABLED=true`, `/docs`, `/redoc`, and `/openapi.json` are disabled, static assets require Basic Auth, and state-changing `POST` endpoints require `X-Requested-With: XMLHttpRequest`.

## Tests

```powershell
pytest
```
