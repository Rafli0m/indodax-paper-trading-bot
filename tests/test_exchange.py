import httpx
import pytest

from app.exchange import IndodaxMarketData


@pytest.mark.anyio
async def test_indodax_get_candles_handles_timestamps_interval_and_non_list_payload():
    seen_params = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/pairs":
            return httpx.Response(
                200,
                json=[{"id": "dogeidr", "symbol": "DOGEIDR", "ticker_id": "doge_idr", "base_currency": "idr"}],
            )
        if request.url.path == "/tradingview/history_v2":
            seen_params.update(dict(request.url.params))
            if request.url.params.get("symbol") == "EMPTYIDR":
                return httpx.Response(200, json="no_data")
            return httpx.Response(
                200,
                json=[
                    {"Time": 1700000120, "Close": 102.0},
                    {"Time": 1700000000, "Close": 100.0},
                    {"Time": 1700000060, "Close": 101.0},
                ],
            )
        return httpx.Response(404)

    client = IndodaxMarketData("https://indodax.com")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://indodax.com",
        transport=httpx.MockTransport(handler),
    )
    try:
        candles = await client.get_candles("DOGEIDR", interval="5m", limit=3)
        assert [c.timestamp for c in candles] == [1700000000, 1700000060, 1700000120]
        assert [c.close for c in candles] == [100.0, 101.0, 102.0]
        assert seen_params["tf"] == "5"

        empty = await client.get_candles("EMPTYIDR", interval="1m", limit=5)
        assert empty == []
    finally:
        await client.close()


@pytest.mark.anyio
async def test_indodax_unknown_symbol_raises_clear_value_error():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/pairs":
            return httpx.Response(
                200,
                json=[{"id": "dogeidr", "symbol": "DOGEIDR", "ticker_id": "doge_idr", "base_currency": "idr"}],
            )
        return httpx.Response(404)

    client = IndodaxMarketData("https://indodax.com")
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://indodax.com",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(ValueError, match="Unknown Indodax symbol"):
            await client.get_order_book("UNKNOWNIDR")
    finally:
        await client.close()


@pytest.mark.anyio
async def test_http_client_retries_on_429_and_succeeds():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "0.01"})
        return httpx.Response(
            200,
            json=[{"id": "dogeidr", "symbol": "DOGEIDR", "ticker_id": "doge_idr", "base_currency": "idr"}],
        )

    client = IndodaxMarketData("https://indodax.com")
    client.base_backoff_seconds = 0.01
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        base_url="https://indodax.com",
        transport=httpx.MockTransport(handler),
    )
    try:
        await client._ensure_pairs()
        assert attempts == 2
        assert client._pair_by_symbol["DOGEIDR"] == "dogeidr"
    finally:
        await client.close()
