from datetime import datetime, timedelta, timezone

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
async def test_historical_price_uses_latest_aggregate_trade_before_post_time():
    post_time = datetime(2026, 8, 27, 0, 0, 5, tzinfo=timezone.utc)
    target_ms = int(post_time.timestamp() * 1000)

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/fapi/v1/aggTrades'
        assert request.url.params['symbol'] == 'BTCUSDT'
        assert int(request.url.params['endTime']) == target_ms
        return httpx.Response(200, json=[
            {'a': 1, 'p': '100.0', 'q': '1', 'f': 1, 'l': 1, 'T': target_ms - 900, 'm': False},
            {'a': 2, 'p': '101.25', 'q': '1', 'f': 2, 'l': 2, 'T': target_ms - 125, 'm': False},
        ])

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
        snap, method = await feed.historical_price('BTCUSDT', post_time)
    finally:
        await feed.close()

    assert snap is not None
    assert snap.price == 101.25
    assert snap.event_time == datetime.fromtimestamp((target_ms - 125) / 1000, tz=timezone.utc)
    assert method == 'agg_trade_at_or_before_post'


@pytest.mark.asyncio
async def test_historical_price_falls_back_to_mark_kline_open():
    post_time = datetime(2026, 8, 27, 0, 0, 45, tzinfo=timezone.utc)

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == '/fapi/v1/aggTrades':
            return httpx.Response(200, json=[])
        assert request.url.path == '/fapi/v1/markPriceKlines'
        return httpx.Response(200, json=[
            [1787788800000, '99.50', '101.0', '99.0', '100.25', '0', 1787788859999],
        ])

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
        snap, method = await feed.historical_price('BTCUSDT', post_time)
    finally:
        await feed.close()

    assert snap is not None
    assert snap.price == 99.50
    assert method == 'mark_1m_open'


@pytest.mark.asyncio
async def test_mark_price_klines_are_parsed_and_briefly_cached():
    calls = 0
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=3)
    open_ms = int(start.replace(second=0, microsecond=0).timestamp() * 1000)

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path == '/fapi/v1/markPriceKlines'
        assert request.url.params['symbol'] == 'BTCUSDT'
        assert request.url.params['interval'] == '1m'
        assert int(request.url.params['limit']) == 1500
        return httpx.Response(200, json=[
            [open_ms, '100', '102', '99', '101', '0', open_ms + 59999],
            [open_ms + 60000, '101', '103', '100', '102', '0', open_ms + 119999],
        ])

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
        bars, truncated = await feed.mark_price_klines('BTCUSDT', start, end)
        cached, cached_truncated = await feed.mark_price_klines('BTCUSDT', start, end)
    finally:
        await feed.close()

    assert truncated is False
    assert cached_truncated is False
    assert calls == 1
    assert len(bars) == 2
    assert bars[0]['open'] == 100
    assert bars[0]['high'] == 102
    assert bars[0]['low'] == 99
    assert bars[0]['close'] == 101
    assert cached == bars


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
