from datetime import datetime, timezone

import pytest

from app.execution.freqtrade import FreqtradeClient, FreqtradeJournal, FreqtradeOpportunity


def _opportunity():
    return FreqtradeOpportunity(
        key='BTC/USDT:USDT|LONG|2026-08-28T05:00:00+00:00', pair='BTC/USDT:USDT', symbol='BTCUSDT',
        side='LONG', strategy='RaevedTechnicalObserver', timeframe='5m',
        candle_at=datetime(2026,8,28,5,0,tzinfo=timezone.utc), close_price=100, technical_strength=90,
        coordination_state='no_raeved_position', coordination_reason='none', execution_collision=False,
        execution_collision_reason='none', execution_state_verified=True, eligible_external=True)


@pytest.mark.asyncio
async def test_opportunity_and_intent_remain_idempotent_across_restart(tmp_path):
    path=str(tmp_path/'raeved.db'); first=FreqtradeJournal(path); opportunity=_opportunity()
    await first.upsert_opportunity(opportunity); one=await first.create_observed_intent(opportunity)
    second=FreqtradeJournal(path); await second.upsert_opportunity(opportunity); two=await second.create_observed_intent(opportunity)
    assert one['id']==two['id']; assert (await second.summary())=={'opportunities':1,'intents':1,'pending_intents':1}


@pytest.mark.asyncio
async def test_transition_is_compare_and_swap(tmp_path):
    journal=FreqtradeJournal(str(tmp_path/'raeved.db')); intent=await journal.create_observed_intent(_opportunity())
    assert await journal.transition_intent(intent['id'], expected_state='observed', new_state='authorized', reason='ok')
    assert not await journal.transition_intent(intent['id'], expected_state='observed', new_state='authorized', reason='stale')
    with pytest.raises(ValueError):
        await journal.transition_intent(intent['id'], expected_state='authorized', new_state='observed', reason='illegal')


def test_client_mutations_are_narrow_and_explicitly_dryrun_named():
    names=set(dir(FreqtradeClient))
    assert {'force_enter_dryrun','force_exit_dryrun'} <= names
    assert {'create_order','submit_order','place_order','enter_trade'}.isdisjoint(names)
