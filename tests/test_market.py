import httpx
import pytest

from app.market import BinancePublicPriceFeed


@pytest.mark.asyncio
async def test_dynamic_pair_discovery_uses_public_ticker():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/api/v3/ticker/price'
        assert request.url.params['symbol'] == 'LTCUSDT'
        return httpx.Response(200, json={'symbol': 'LTCUSDT', 'price': '123.45'})

    feed = BinancePublicPriceFeed(
        'wss://stream.binance.com:9443/ws',
        ['btcusdt'],
        rest_base='https://api.binance.com',
    )
    await feed.client.aclose()
    feed.client = httpx.AsyncClient(
        base_url='https://api.binance.com',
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
async def test_dynamic_pair_discovery_skips_unsupported_pair():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={'code': -1121, 'msg': 'Invalid symbol.'})

    feed = BinancePublicPriceFeed(
        'wss://stream.binance.com:9443/ws',
        [],
        rest_base='https://api.binance.com',
    )
    await feed.client.aclose()
    feed.client = httpx.AsyncClient(
        base_url='https://api.binance.com',
        transport=httpx.MockTransport(handler),
    )

    try:
        snap = await feed.ensure_price('NOTREALUSDT')
    finally:
        await feed.close()

    assert snap is None
    assert 'notrealusdt' not in feed.symbols
