from datetime import datetime, timezone

import pytest

from app.execution.freqtrade import FreqtradeClient, FreqtradeJournal, FreqtradeOpportunity


def _opportunity(**overrides):
    values = {
        'key': 'BTC/USDT:USDT|LONG|2026-08-28T05:00:00+00:00',
        'pair': 'BTC/USDT:USDT',
        'symbol': 'BTCUSDT',
        'side': 'LONG',
        'strategy': 'RaevedTechnicalObserver',
        'timeframe': '5m',
        'candle_at': datetime(2026, 8, 28, 5, 0, tzinfo=timezone.utc),
        'close_price': 100.0,
        'technical_strength': 85,
        'coordination_state': 'no_raeved_position',
        'coordination_reason': 'No research overlap.',
        'execution_collision': False,
        'execution_collision_reason': 'No open Freqtrade trade exists for this pair.',
        'execution_state_verified': True,
        'eligible_external': True,
    }
    values.update(overrides)
    return FreqtradeOpportunity(**values)


@pytest.mark.asyncio
async def test_opportunity_and_observed_intent_survive_journal_restart(tmp_path):
    path = tmp_path / 'raeved.db'
    first = FreqtradeJournal(str(path))
    opportunity = _opportunity()

    await first.upsert_opportunity(opportunity)
    intent = await first.create_observed_intent(opportunity)

    second = FreqtradeJournal(str(path))
    opportunities = await second.list_opportunities()
    intents = await second.list_intents()
    events = await second.list_events(intent['id'])

    assert len(opportunities) == 1
    assert opportunities[0]['key'] == opportunity.key
    assert opportunities[0]['eligible_external'] is True
    assert len(intents) == 1
    assert intents[0]['state'] == 'observed'
    assert len(events) == 1
    assert events[0]['to_state'] == 'observed'


@pytest.mark.asyncio
async def test_duplicate_opportunity_candle_is_idempotent_for_intent_creation(tmp_path):
    journal = FreqtradeJournal(str(tmp_path / 'raeved.db'))
    opportunity = _opportunity()

    await journal.upsert_opportunity(opportunity)
    first = await journal.create_observed_intent(opportunity)
    updated = opportunity.model_copy(update={
        'technical_strength': 90,
        'execution_collision': True,
        'execution_collision_trade_id': '44',
        'execution_collision_side': 'SHORT',
        'execution_collision_reason': 'Pair already occupied.',
        'eligible_external': False,
    })
    await journal.upsert_opportunity(updated)
    second = await journal.create_observed_intent(updated)

    summary = await journal.summary()
    assert first['id'] == second['id']
    assert second['decision']['eligible_external'] is False
    assert second['decision']['execution_collision_trade_id'] == '44'
    assert summary == {'opportunities': 1, 'intents': 1, 'pending_intents': 1}


@pytest.mark.asyncio
async def test_intent_transition_is_compare_and_swap_and_rejects_illegal_regression(tmp_path):
    journal = FreqtradeJournal(str(tmp_path / 'raeved.db'))
    intent = await journal.create_observed_intent(_opportunity())

    assert await journal.transition_intent(
        intent['id'],
        expected_state='observed',
        new_state='authorized',
        reason='policy-authorized',
    )
    assert not await journal.transition_intent(
        intent['id'],
        expected_state='observed',
        new_state='authorized',
        reason='stale-retry',
    )

    with pytest.raises(ValueError):
        await journal.transition_intent(
            intent['id'],
            expected_state='authorized',
            new_state='observed',
            reason='illegal-regression',
        )

    rows = await journal.list_intents()
    events = await journal.list_events(intent['id'])
    assert rows[0]['state'] == 'authorized'
    assert [item['to_state'] for item in events] == ['observed', 'authorized']


def test_readonly_freqtrade_client_exposes_no_order_submission_method():
    forbidden = {
        'forceenter',
        'force_enter',
        'create_order',
        'submit_order',
        'place_order',
        'enter_trade',
    }
    assert forbidden.isdisjoint(set(dir(FreqtradeClient)))
