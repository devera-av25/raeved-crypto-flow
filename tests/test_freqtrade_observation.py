from datetime import datetime, timezone

import pytest

from app.execution.freqtrade import (
    FreqtradeClientError,
    FreqtradeObservationService,
    FreqtradeOpenTrade,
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


def test_open_trade_parser_normalizes_short_status_payload():
    trade = FreqtradeOpenTrade.from_api({
        'trade_id': 17,
        'pair': 'BTC/USDT:USDT',
        'is_short': True,
        'is_open': True,
        'open_rate': 99.5,
        'amount': 0.1,
        'leverage': 2,
        'open_date': '2026-08-28T04:00:00Z',
    })

    assert trade.trade_id == '17'
    assert trade.side == 'SHORT'
    assert trade.pair == 'BTC/USDT:USDT'
    assert trade.open_date is not None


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

    def __init__(self, open_trades=None):
        self.open_trades = list(open_trades or [])

    async def close(self):
        return None

    async def whitelist(self):
        return ['BTC/USDT:USDT']

    async def status(self):
        return list(self.open_trades)

    async def health(self):
        return {'last_process': '2026-08-28T05:00:00+00:00'}

    async def show_config(self):
        return {'dry_run': True, 'trading_mode': 'futures', 'strategy': 'RaevedTechnicalStrategy'}

    async def pair_candles(self, pair, timeframe, *, limit=3):
        return _frame(enter_long=1, ema_fast=101, ema_slow=99, rsi=60)


@pytest.mark.asyncio
async def test_freqtrade_only_opportunity_remains_eligible_without_raeved_position():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    service = FreqtradeObservationService(
        FakeFreqtradeClient(),
        paper,
        timeframe='5m',
        persistence_enabled=False,
    )

    opportunities = await service.poll_opportunities()

    assert len(opportunities) == 1
    assert opportunities[0].side == 'LONG'
    assert opportunities[0].coordination_state == 'no_raeved_position'
    assert opportunities[0].execution_state_verified is True
    assert opportunities[0].execution_collision is False
    assert opportunities[0].eligible_external is True


@pytest.mark.asyncio
async def test_raeved_paper_overlap_is_advisory_and_does_not_hard_block():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    paper.portfolio.open_lots['BTCUSDT'] = [{'quantity': 1.0, 'side': 'SHORT'}]
    service = FreqtradeObservationService(
        FakeFreqtradeClient(),
        paper,
        timeframe='5m',
        persistence_enabled=False,
    )

    opportunities = await service.poll_opportunities()

    assert opportunities[0].coordination_state == 'opposing_position_conflict'
    assert opportunities[0].research_opposing_lots == 1
    assert opportunities[0].execution_collision is False
    assert opportunities[0].eligible_external is True


@pytest.mark.asyncio
async def test_actual_freqtrade_open_trade_is_hard_pair_collision_regardless_of_side():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    client = FakeFreqtradeClient([
        FreqtradeOpenTrade(
            trade_id='9',
            pair='BTC/USDT:USDT',
            side='SHORT',
            is_open=True,
        )
    ])
    service = FreqtradeObservationService(
        client,
        paper,
        timeframe='5m',
        persistence_enabled=False,
    )

    opportunities = await service.poll_opportunities()

    assert opportunities[0].side == 'LONG'
    assert opportunities[0].execution_collision is True
    assert opportunities[0].execution_collision_trade_id == '9'
    assert opportunities[0].execution_collision_side == 'SHORT'
    assert opportunities[0].eligible_external is False


class UnavailableStatusClient(FakeFreqtradeClient):
    async def status(self):
        raise FreqtradeClientError('status unavailable')


@pytest.mark.asyncio
async def test_unverified_freqtrade_trade_state_is_conservatively_not_eligible():
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    service = FreqtradeObservationService(
        UnavailableStatusClient(),
        paper,
        timeframe='5m',
        persistence_enabled=False,
    )

    opportunities = await service.poll_opportunities()

    assert len(opportunities) == 1
    assert opportunities[0].execution_state_verified is False
    assert opportunities[0].execution_collision is False
    assert opportunities[0].eligible_external is False
    assert service.last_trade_state_error == 'status unavailable'
