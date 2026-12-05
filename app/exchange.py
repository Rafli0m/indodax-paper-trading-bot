from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Protocol

import httpx

from .config import Settings
from .domain import Candle, OrderBook, Ticker

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_INDODAX_INTERVAL_MAP = {
    "1m": ("1", 60),
    "5m": ("5", 300),
    "15m": ("15", 900),
    "30m": ("30", 1800),
    "1h": ("60", 3600),
    "4h": ("240", 14400),
    "1d": ("1D", 86400),
}


class MarketDataClient(Protocol):
    async def close(self) -> None: ...

    async def get_tickers(self) -> list[Ticker]: ...

    async def get_order_book(self, symbol: str, limit: int = 50) -> OrderBook: ...

    async def get_candles(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[Candle]: ...

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[float]: ...


class _RetryingHttpClient:
    def __init__(
        self,
        base_url: str,
        verify_ssl: bool = True,
        timeout: float = 10.0,
        max_retries: int = 3,
        base_backoff_seconds: float = 0.5,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_retries = max(1, max_retries)
        self.base_backoff_seconds = base_backoff_seconds
        if not verify_ssl:
            logger.warning("HTTP_VERIFY_SSL=false disables TLS verification for %s", self.base_url)
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=timeout, verify=verify_ssl)

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                response = await self._client.get(path, params=params)
                if response.status_code in _RETRYABLE_STATUS_CODES and attempt < self.max_retries - 1:
                    delay = self._retry_delay(response, attempt)
                    logger.warning(
                        "Retryable HTTP %s on %s (attempt %d/%d), sleeping %.2fs",
                        response.status_code,
                        path,
                        attempt + 1,
                        self.max_retries,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                response.raise_for_status()
                return response.json()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt >= self.max_retries - 1:
                    raise
                delay = self.base_backoff_seconds * (2**attempt)
                logger.warning(
                    "HTTP transport error on %s (%s), retry %d/%d in %.2fs",
                    path,
                    exc,
                    attempt + 1,
                    self.max_retries,
                    delay,
                )
                await asyncio.sleep(delay)
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"Request failed unexpectedly for {path}")

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return max(0.1, min(float(retry_after), 15.0))
            except ValueError:
                pass
        return self.base_backoff_seconds * (2**attempt)


class BinanceMarketData(_RetryingHttpClient):
    def __init__(self, base_url: str, verify_ssl: bool = True) -> None:
        super().__init__(base_url=base_url, verify_ssl=verify_ssl)

    async def get_tickers(self) -> list[Ticker]:
        payload = await self._get("/api/v3/ticker/24hr")
        if not isinstance(payload, list):
            return []
        tickers: list[Ticker] = []
        for item in payload:
            try:
                tickers.append(
                    Ticker(
                        symbol=str(item["symbol"]).upper(),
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
        payload = await self._get("/api/v3/depth", {"symbol": symbol.upper(), "limit": limit})
        if not isinstance(payload, dict):
            return OrderBook(symbol=symbol.upper(), bids=[], asks=[])
        bids = [(float(price), float(qty)) for price, qty in payload.get("bids", [])]
        asks = [(float(price), float(qty)) for price, qty in payload.get("asks", [])]
        return OrderBook(symbol=symbol.upper(), bids=bids, asks=asks)

    async def get_candles(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[Candle]:
        payload = await self._get(
            "/api/v3/klines",
            {"symbol": symbol.upper(), "interval": interval, "limit": limit},
        )
        if not isinstance(payload, list):
            return []
        candles: list[Candle] = []
        for row in payload:
            try:
                timestamp = int(row[0]) // 1000
                close = float(row[4])
                if close > 0:
                    candles.append(Candle(timestamp=timestamp, close=close))
            except (IndexError, TypeError, ValueError):
                continue
        return candles

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[float]:
        return [candle.close for candle in await self.get_candles(symbol, interval=interval, limit=limit)]


class IndodaxMarketData(_RetryingHttpClient):
    def __init__(
        self,
        base_url: str,
        quote_asset: str = "IDR",
        verify_ssl: bool = True,
        pairs_ttl_seconds: float = 900.0,
    ) -> None:
        super().__init__(base_url=base_url, verify_ssl=verify_ssl)
        self.quote_asset = quote_asset.upper()
        self.pairs_ttl_seconds = pairs_ttl_seconds
        self._pair_by_symbol: dict[str, str] = {}
        self._symbol_by_ticker_id: dict[str, str] = {}
        self._pairs_loaded_at: float = 0.0

    async def _ensure_pairs(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._pair_by_symbol and (now - self._pairs_loaded_at) < self.pairs_ttl_seconds:
            return

        payload = await self._get("/api/pairs")
        if not isinstance(payload, list):
            return

        pair_by_symbol: dict[str, str] = {}
        symbol_by_ticker_id: dict[str, str] = {}
        for item in payload:
            if not isinstance(item, dict):
                continue
            try:
                symbol = str(item.get("symbol", "")).upper()
                pair_id = str(item["id"]).lower()
                ticker_id = str(item.get("ticker_id", pair_id)).lower()
                base_currency = str(item.get("base_currency", "")).upper()
            except (KeyError, TypeError, ValueError):
                continue

            if not symbol or base_currency != self.quote_asset:
                continue
            pair_by_symbol[symbol] = pair_id
            symbol_by_ticker_id[ticker_id] = symbol

        if pair_by_symbol:
            self._pair_by_symbol = pair_by_symbol
            self._symbol_by_ticker_id = symbol_by_ticker_id
            self._pairs_loaded_at = now

    async def get_tickers(self) -> list[Ticker]:
        await self._ensure_pairs()
        payload = await self._get("/api/summaries")
        tickers_payload = payload.get("tickers", {}) if isinstance(payload, dict) else {}
        prices_24h = payload.get("prices_24h", {}) if isinstance(payload, dict) else {}

        tickers: list[Ticker] = []
        for ticker_id, item in tickers_payload.items():
            if not isinstance(item, dict):
                continue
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
            except (KeyError, TypeError, ValueError):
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
        symbol_upper = symbol.upper()
        await self._ensure_pairs()
        pair_id = self._pair_by_symbol.get(symbol_upper)
        if pair_id is None:
            await self._ensure_pairs(force=True)
            pair_id = self._pair_by_symbol.get(symbol_upper)
        if pair_id is None:
            raise ValueError(f"Unknown Indodax symbol: {symbol_upper}")

        payload = await self._get(f"/api/depth/{pair_id}")
        if not isinstance(payload, dict):
            return OrderBook(symbol=symbol_upper, bids=[], asks=[])
        bids = [(float(price), float(qty)) for price, qty in payload.get("buy", [])[:limit]]
        asks = [(float(price), float(qty)) for price, qty in payload.get("sell", [])[:limit]]
        return OrderBook(symbol=symbol_upper, bids=bids, asks=asks)

    async def get_candles(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[Candle]:
        await self._ensure_pairs()
        tf, step_seconds = _INDODAX_INTERVAL_MAP.get(interval.lower(), ("1", 60))
        now = int(time.time())
        lookback_bars = max(limit * 2, 60)
        params = {
            "symbol": symbol.upper(),
            "tf": tf,
            "from": now - lookback_bars * step_seconds,
            "to": now,
        }
        payload = await self._get("/tradingview/history_v2", params)
        if isinstance(payload, list):
            rows = payload
        elif isinstance(payload, dict):
            rows = payload.get("Data") or payload.get("data") or []
        else:
            rows = []

        by_timestamp: dict[int, float] = {}
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            try:
                raw_close = row.get("Close", row.get("close"))
                if raw_close is None:
                    continue
                close = float(raw_close)
                if close <= 0:
                    continue
                raw_time = row.get("Time", row.get("time"))
                ts = int(float(raw_time)) if raw_time is not None else index
                by_timestamp[ts] = close
            except (TypeError, ValueError):
                continue

        ordered = [Candle(timestamp=ts, close=by_timestamp[ts]) for ts in sorted(by_timestamp)]
        return ordered[-limit:]

    async def get_closes(self, symbol: str, interval: str = "1m", limit: int = 30) -> list[float]:
        return [candle.close for candle in await self.get_candles(symbol, interval=interval, limit=limit)]


def create_market_data(settings: Settings) -> MarketDataClient:
    if settings.exchange == "indodax":
        return IndodaxMarketData(settings.exchange_base_url, settings.quote_asset, settings.http_verify_ssl)
    if settings.exchange == "binance":
        return BinanceMarketData(settings.exchange_base_url, settings.http_verify_ssl)
    raise ValueError(f"Unsupported exchange: {settings.exchange}")
