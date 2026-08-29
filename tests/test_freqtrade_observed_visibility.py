from datetime import datetime, timezone

import pytest

from app.execution.freqtrade import FreqtradeJournal, FreqtradeOpportunity


def _collision_opportunity() -> FreqtradeOpportunity:
    return FreqtradeOpportunity(
        key='SOL/USDT:USDT|LONG|trend_continuation|2026-08-29T02:15:00+00:00',
        pair='SOL/USDT:USDT',
        symbol='SOLUSDT',
        side='LONG',
        signal_class='trend_continuation',
        strategy='RaevedTechnicalObserver',
        timeframe='5m',
        candle_at=datetime(2026, 8, 29, 2, 15, tzinfo=timezone.utc),
        close_price=104.17,
        technical_strength=80,
        indicators={'rsi': 58.0, 'atr': 0.75},
        coordination_state='no_raeved_position',
        coordination_reason='none',
        execution_collision=True,
        execution_collision_trade_id='12',
        execution_collision_side='LONG',
        execution_collision_reason=(
            'Freqtrade already has open trade 12 on SOL/USDT:USDT; standard dry/live '
            'execution cannot open another independent trade for the same pair.'
        ),
        execution_state_verified=True,
        eligible_external=False,
    )


@pytest.mark.asyncio
async def test_observed_intent_persists_signal_class_and_collision_reason(tmp_path):
    journal = FreqtradeJournal(str(tmp_path / 'raeved.db'))
    intent = await journal.create_observed_intent(_collision_opportunity())

    assert intent['state'] == 'observed'
    assert intent['technical_assessment']['technical_strength'] == 80
    assert intent['technical_assessment']['signal_class'] == 'trend_continuation'
    assert intent['technical_assessment']['indicators']['rsi'] == 58.0
    assert intent['decision']['eligible_external'] is False
    assert intent['decision']['execution_collision'] is True
    assert 'already has open trade 12' in intent['decision']['execution_block_reason']
