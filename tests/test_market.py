import httpx
import pytest

from app.market import BinanceFuturesPriceFeed


@pytest.mark.asyncio
async def test_dynamic_futures_contract_discovery_uses_premium_index():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/fapi/v1/premiumIndex'
        assert request.url.params['symbol'] == 'LTCUSDT'
        return httpx.Response(200, json={'symbol': 'LTCUSDT', 'markPrice': '123.45'})

    feed = BinanceFuturesPriceFeed(
        'wss://fstream.binance.com/ws',
        ['btcusdt'],
        rest_base='https://fapi.binance.com',
    )
    await feed.client.aclose()
    feed.client = httpx.AsyncClient(
        base_url='https://fapi.binance.com',
        transport=httpx.MockTransport(handler),
    )

    try:
        snap = await feed.ensure_price('LTCUSDT')
    finally:
        await feed.close()

    assert snap is not None
    assert snap.symbol == 'LTCUSDT'
    assert snap.price == 123.45
    assert feed.get('ltcusdt') is not None
    assert 'ltcusdt' in feed.symbols


@pytest.mark.asyncio
async def test_refresh_price_replaces_cached_futures_mark_price():
    prices = iter(['100.0', '101.5'])

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            'symbol': 'BTCUSDT',
            'markPrice': next(prices),
            'time': 1787750000000,
        })

    feed = BinanceFuturesPriceFeed(
        'wss://fstream.binance.com/ws',
        [],
        rest_base='https://fapi.binance.com',
    )
    await feed.client.aclose()
    feed.client = httpx.AsyncClient(
        base_url='https://fapi.binance.com',
        transport=httpx.MockTransport(handler),
    )

    try:
        first = await feed.refresh_price('BTCUSDT')
        second = await feed.refresh_price('BTCUSDT')
    finally:
        await feed.close()

    assert first is not None and first.price == 100.0
    assert second is not None and second.price == 101.5
    assert feed.get('btcusdt').price == 101.5


@pytest.mark.asyncio
async def test_dynamic_futures_discovery_skips_unknown_contract():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/fapi/v1/premiumIndex'
        return httpx.Response(400, json={'code': -1121, 'msg': 'Invalid symbol.'})

    feed = BinanceFuturesPriceFeed(
        'wss://fstream.binance.com/ws',
        [],
        rest_base='https://fapi.binance.com',
    )
    await feed.client.aclose()
    feed.client = httpx.AsyncClient(
        base_url='https://fapi.binance.com',
        transport=httpx.MockTransport(handler),
    )

    try:
        snap = await feed.ensure_price('NOTREALUSDT')
    finally:
        await feed.close()

    assert snap is None
    assert 'notrealusdt' not in feed.symbols
