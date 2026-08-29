from datetime import datetime, timezone

import httpx
import pytest

from app.market import BinanceFuturesPriceFeed
from app.open_market_symbols import (
    clear_tracked_market_symbols,
    track_market_symbol,
    tracked_market_symbols,
)
from app.paper import PaperPortfolio


def test_restored_open_lot_registers_dynamic_symbol_and_keeps_risk_notional():
    clear_tracked_market_symbols()
    try:
        portfolio = PaperPortfolio.from_state({
            'cash_usdt': 10_000,
            'leverage': 1,
            'open_lots': {
                'ASTERUSDT': [{
                    'trade_id': 'old-aster',
                    'post_id': 'post-1',
                    'username': 'source',
                    'side': 'LONG',
                    'quantity': 100,
                    'original_quantity': 100,
                    'fill_price': 0.70,
                    'targets_hit': 0,
                }],
            },
        })

        assert tracked_market_symbols() == {'ASTERUSDT'}
        assert portfolio.positions['ASTERUSDT'] == 100
        # A missing current quote must not erase the position from exposure/risk
        # reporting while the market feed is being recovered.
        assert portfolio.used_margin({}) == pytest.approx(70.0)
        assert portfolio.gross_notional({}) == pytest.approx(70.0)
        assert portfolio.net_notional({}) == pytest.approx(70.0)
        # Unrealized P&L remains unscored without a real current mark.
        assert portfolio.unrealized_pnl({}) == 0.0
    finally:
        clear_tracked_market_symbols()


@pytest.mark.asyncio
async def test_tracked_dynamic_symbol_is_rest_refreshed_after_restart():
    clear_tracked_market_symbols()
    track_market_symbol('ASTERUSDT')
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/fapi/v1/premiumIndex'
        assert request.url.params['symbol'] == 'ASTERUSDT'
        return httpx.Response(200, json={
            'symbol': 'ASTERUSDT',
            'markPrice': '0.7042',
            'time': now_ms,
        })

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
        recovered = await feed.reconcile_tracked_symbols()
        second_pass = await feed.reconcile_tracked_symbols()
    finally:
        await feed.close()
        clear_tracked_market_symbols()

    assert recovered == 1
    assert second_pass == 0
    assert 'asterusdt' in feed.symbols
    snapshot = feed.get('ASTERUSDT')
    assert snapshot is not None
    assert snapshot.price == pytest.approx(0.7042)
