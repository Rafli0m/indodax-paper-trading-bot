# Indodax IDR Paper Bot

Paper-trading bot for Indodax IDR market data. It scans busy IDR pairs, scores liquidity and order book conditions, simulates conservative scalping entries, manages exits, and shows decisions in a web dashboard.

This project does not guarantee profit. The default mode is paper trading only.

## Quick Start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`, then press Start.

## What It Does

- Selects IDR pairs with high quote volume, low spread, and enough order book depth.
- Scores entries using liquidity, spread, order book imbalance, short-term momentum, and volatility.
- Buys only in paper mode with market-style order book fill simulation, fee, and slippage estimates.
- Sells on net fee-adjusted profit, trailing weakness, or risk rules using simulated market fills.
- Holds a losing position only while recovery conditions remain valid.
- Stores account state, positions, trades, and signals in SQLite.

## Safety Defaults

- `EXCHANGE=indodax`
- `TRADING_MODE=paper`
- `EXCHANGE_BASE_URL=https://indodax.com`
- `QUOTE_ASSET=IDR`
- `STARTING_BALANCE=1000000`
- `MAX_POSITION_PERCENT=20`
- `MAX_OPEN_POSITIONS=5`
- `MIN_POSITION_NOTIONAL=50000`
- `PREFERRED_BASES=BTC,ETH,XRP,SOL,BNB,ADA,DOGE,TRX,LINK,LTC,BCH,AVAX,DOT,POL`
- `MAX_POSITION_PERCENT=10`
- `MAX_OPEN_POSITIONS=3`
- `DAILY_MAX_LOSS_PERCENT=3`
- `LIVE_TRADING_ENABLED=false`
- `DASHBOARD_AUTH_ENABLED=true`

Live trading is intentionally not wired to place real orders. Add a separate live broker adapter only after paper performance is validated.

## Tests

```powershell
pytest
```
