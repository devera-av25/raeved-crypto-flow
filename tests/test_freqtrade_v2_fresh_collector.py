from types import SimpleNamespace

import pytest

from app.execution.freqtrade import (
    FreqtradeClientError,
    FreqtradeObservationService,
    FreqtradePairFrame,
)


class PartialFailureClient:
    configured = True

    async def whitelist(self):
        return ['BTC/USDT:USDT', 'ETH/USDT:USDT']

    async def pair_candles(self, pair, timeframe, *, limit=2):
        if pair == 'ETH/USDT:USDT':
            raise FreqtradeClientError('simulated pair_candles failure')
        row = {
            'date': '2026-08-30T13:20:00+00:00',
            'close': 100.0,
            'enter_long': 0,
            'enter_short': 1,
            'raeved_signal_class': 'trend_continuation',
            'raeved_technical_strength': 80.0,
            'rsi': 45.0,
            'atr': 2.0,
            'ema_distance_atr': 0.50,
        }
        return FreqtradePairFrame(
            pair=pair,
            timeframe=timeframe,
            strategy='RaevedTechnicalObserver',
            columns=list(row),
            rows=[row],
        )


@pytest.mark.asyncio
async def test_v2_fresh_collector_keeps_successful_pairs_when_one_pair_fails():
    # Bypass the full service constructor so this test exercises only the new
    # V2 read-only collector and cannot accidentally involve V1 execution state.
    service = object.__new__(FreqtradeObservationService)
    service.client = PartialFailureClient()
    service.timeframe = '5m'
    service.concurrency = 2
    service.v2_research = SimpleNamespace(
        enabled=True,
        universe={'BTCUSDT', 'ETHUSDT'},
    )
    service._v2_collector = {}

    opportunities = await service._fresh_v2_opportunities()

    assert len(opportunities) == 1
    assert opportunities[0].pair == 'BTC/USDT:USDT'
    assert opportunities[0].key.endswith('|2026-08-30T13:20:00+00:00')
    assert opportunities[0].eligible_external is False
    assert opportunities[0].execution_state_verified is False

    collector = service._v2_collector
    assert collector['mode'] == 'fresh_read_only'
    assert collector['pairs_attempted'] == 2
    assert collector['pairs_succeeded'] == 1
    assert collector['active_signals'] == 1
    assert len(collector['errors']) == 1
    assert 'ETH/USDT:USDT' in collector['errors'][0]
