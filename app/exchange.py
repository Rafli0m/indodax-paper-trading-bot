from __future__ import annotations

import time
from typing import Protocol

import httpx

from .config import Settings
from .domain import OrderBook, Ticker


class MarketDataClient(Protocol):
    async def close(self) -> None: ...

    async def get_tickers(self) -> list[Ticker]: ...

    async def get_order_book(self, symbol: str, limit: int = 50) -> OrderBook: ...

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[float]: ...


class BinanceMarketData:
    def __init__(self, base_url: str, verify_ssl: bool = True) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=10.0, verify=verify_ssl)

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict | None = None) -> object:
        response = await self._client.get(path, params=params)
        response.raise_for_status()
        return response.json()

    async def get_tickers(self) -> list[Ticker]:
        payload = await self._get("/api/v3/ticker/24hr")
        tickers: list[Ticker] = []
        for item in payload:
            try:
                tickers.append(
                    Ticker(
                        symbol=str(item["symbol"]),
                        last_price=float(item["lastPrice"]),
                        quote_volume=float(item["quoteVolume"]),
                        price_change_percent=float(item["priceChangePercent"]),
                        high_price=float(item["highPrice"]),
                        low_price=float(item["lowPrice"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        return tickers

    async def get_order_book(self, symbol: str, limit: int = 50) -> OrderBook:
        payload = await self._get("/api/v3/depth", {"symbol": symbol, "limit": limit})
        bids = [(float(price), float(qty)) for price, qty in payload.get("bids", [])]
        asks = [(float(price), float(qty)) for price, qty in payload.get("asks", [])]
        return OrderBook(symbol=symbol, bids=bids, asks=asks)

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[float]:
        payload = await self._get("/api/v3/klines", {"symbol": symbol, "interval": interval, "limit": limit})
        closes: list[float] = []
        for row in payload:
            try:
                closes.append(float(row[4]))
            except (IndexError, TypeError, ValueError):
                continue
        return closes


class IndodaxMarketData:
    def __init__(self, base_url: str, quote_asset: str = "IDR", verify_ssl: bool = True) -> None:
        self.base_url = base_url.rstrip("/")
        self.quote_asset = quote_asset.upper()
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=10.0, verify=verify_ssl)
        self._pair_by_symbol: dict[str, str] = {}
        self._symbol_by_ticker_id: dict[str, str] = {}
        self._loaded_pairs = False

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict | None = None) -> object:
        response = await self._client.get(path, params=params)
        response.raise_for_status()
        return response.json()

    async def _ensure_pairs(self) -> None:
        if self._loaded_pairs:
            return

        payload = await self._get("/api/pairs")
        for item in payload:
            try:
                symbol = str(item.get("symbol", "")).upper()
                pair_id = str(item["id"]).lower()
                ticker_id = str(item.get("ticker_id", pair_id)).lower()
                base_currency = str(item.get("base_currency", "")).upper()
            except (KeyError, TypeError, ValueError):
                continue

            if not symbol or base_currency != self.quote_asset:
                continue
            self._pair_by_symbol[symbol] = pair_id
            self._symbol_by_ticker_id[ticker_id] = symbol
        self._loaded_pairs = True

    async def get_tickers(self) -> list[Ticker]:
        await self._ensure_pairs()
        payload = await self._get("/api/summaries")
        tickers_payload = payload.get("tickers", {}) if isinstance(payload, dict) else {}
        prices_24h = payload.get("prices_24h", {}) if isinstance(payload, dict) else {}

        tickers: list[Ticker] = []
        for ticker_id, item in tickers_payload.items():
            symbol = self._symbol_by_ticker_id.get(str(ticker_id).lower())
            if symbol is None:
                continue
            pair_id = self._pair_by_symbol.get(symbol)
            try:
                last_price = float(item["last"])
                quote_volume = float(item.get(f"vol_{self.quote_asset.lower()}", 0))
                high_price = float(item.get("high", last_price))
                low_price = float(item.get("low", last_price))
                previous_price = float(prices_24h.get(pair_id, last_price))
            except (TypeError, ValueError):
                continue

            change = ((last_price - previous_price) / previous_price * 100) if previous_price > 0 else 0.0
            tickers.append(
                Ticker(
                    symbol=symbol,
                    last_price=last_price,
                    quote_volume=quote_volume,
                    price_change_percent=change,
                    high_price=high_price,
                    low_price=low_price,
                )
            )
        return tickers

    async def get_order_book(self, symbol: str, limit: int = 50) -> OrderBook:
        await self._ensure_pairs()
        pair_id = self._pair_by_symbol[symbol.upper()]
        payload = await self._get(f"/api/depth/{pair_id}")
        bids = [(float(price), float(qty)) for price, qty in payload.get("buy", [])[:limit]]
        asks = [(float(price), float(qty)) for price, qty in payload.get("sell", [])[:limit]]
        return OrderBook(symbol=symbol.upper(), bids=bids, asks=asks)

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[float]:
        await self._ensure_pairs()
        now = int(time.time())
        minutes = max(limit * 2, 60)
        params = {
            "symbol": symbol.upper(),
            "tf": 1,
            "from": now - minutes * 60,
            "to": now,
        }
        payload = await self._get("/tradingview/history_v2", params)
        rows = payload if isinstance(payload, list) else payload.get("Data", [])
        closes: list[float] = []
        for row in rows[-limit:]:
            try:
                closes.append(float(row.get("Close", row.get("close"))))
            except (AttributeError, TypeError, ValueError):
                continue
        return closes


def create_market_data(settings: Settings) -> MarketDataClient:
    if settings.exchange == "indodax":
        return IndodaxMarketData(settings.exchange_base_url, settings.quote_asset, settings.http_verify_ssl)
    if settings.exchange == "binance":
        return BinanceMarketData(settings.exchange_base_url, settings.http_verify_ssl)
    raise ValueError(f"Unsupported exchange: {settings.exchange}")
