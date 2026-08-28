from datetime import datetime, timezone

import pytest

from app.execution.freqtrade import (
    FreqtradeObservationService,
    FreqtradePairFrame,
    assess_frame,
    to_freqtrade_pair,
    to_raeved_symbol,
)
from app.paper import FuturesPaperExecutor


def _frame(**latest):
    row = {
        'date': '2026-08-28T05:00:00+00:00',
        'close': 100,
        'enter_long': 0,
        'enter_short': 0,
        **latest,
    }
    return FreqtradePairFrame(
        pair='BTC/USDT:USDT',
        timeframe='5m',
        strategy='RaevedTechnicalStrategy',
        columns=list(row),
        rows=[row],
        last_analyzed=datetime.now(timezone.utc),
    )


def test_usdm_symbol_mapping_is_explicit_and_reversible():
    assert to_freqtrade_pair('BTCUSDT') == 'BTC/USDT:USDT'
    assert to_raeved_symbol('BTC/USDT:USDT') == 'BTCUSDT'
    with pytest.raises(ValueError):
        to_raeved_symbol('ETH/BTC')


def test_pair_frame_accepts_freqtrade_columns_plus_row_arrays():
    frame = FreqtradePairFrame.from_api({
        'pair': 'ETH/USDT:USDT',
        'timeframe': '5m',
        'strategy': 'TestStrategy',
        'columns': ['date', 'close', 'enter_long'],
        'data': [['2026-08-28T05:00:00+00:00', 4000, 1]],
    })

    assert frame.latest['close'] == 4000
    assert frame.latest['enter_long'] == 1


def test_active_same_side_freqtrade_entry_confirms_raeved():
    result = assess_frame(
        _frame(enter_long=1, ema_fast=101, ema_slow=99, rsi=60),
        requested_side='LONG',
        planned_entry_price=100,
        planned_stop_loss=97,
    )

    assert result.alignment == 'confirm'
    assert result.strategy_signal_side == 'LONG'
    assert result.trend_side == 'LONG'


def test_active_opposite_freqtrade_entry_is_conflict():
    result = assess_frame(
        _frame(enter_short=1),
        requested_side='LONG',
        planned_entry_price=100,
        planned_stop_loss=97,
    )

    assert result.alignment == 'conflict'
    assert result.strategy_signal_side == 'SHORT'


def test_aligned_trade_proposes_wider_stop_when_raeved_stop_is_inside_atr_floor():
    result = assess_frame(
        _frame(enter_long=1, atr=4),
        requested_side='LONG',
        planned_entry_price=100,
        planned_stop_loss=98,
        minimum_stop_atr_multiple=1.0,
    )

    assert result.alignment == 'adjust'
    assert result.proposed_stop_loss == 96
    assert 'below 1.00 ATR' in result.reason


class FakeFreqtradeClient:
    configured = True

    async def close(self):
        return None

    async def whitelist(self):
        return ['BTC/USDT:USDT']

    async def health(self):
        return {'last_process': '2026-08-28T05:00:00+00:00'}

    async def show_config(self):
        return {'dry_run': True, 'trading_mode': 'futures', 'strategy': 'RaevedTechnicalStrategy'}

    async def pair_candles(self, pair, timeframe, *, limit=3):
        return _frame(enter_long=1, ema_fast=101, ema_slow=99, rsi=60)


@pytest.mark.asyncio
async def test_freqtrade_only_opportunity_remains_eligible_without_raeved_position():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    service = FreqtradeObservationService(FakeFreqtradeClient(), paper, timeframe='5m')

    opportunities = await service.poll_opportunities()

    assert len(opportunities) == 1
    assert opportunities[0].side == 'LONG'
    assert opportunities[0].coordination_state == 'no_raeved_position'
    assert opportunities[0].eligible_external is True
