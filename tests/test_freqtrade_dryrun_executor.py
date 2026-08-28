from datetime import datetime, timezone

import aiosqlite
import pytest

from app.execution.freqtrade import FreqtradeClientError, FreqtradeDryRunExecutor, FreqtradeJournal, FreqtradeOpenTrade, FreqtradeOpportunity, FreqtradePairFrame


def _opp():
    return FreqtradeOpportunity(key='BTC/USDT:USDT|LONG|c1', pair='BTC/USDT:USDT', symbol='BTCUSDT', side='LONG',
        strategy='RaevedTechnicalObserver', timeframe='5m', candle_at=datetime.now(timezone.utc), close_price=100,
        technical_strength=90, coordination_state='no_raeved_position', coordination_reason='none',
        execution_collision=False, execution_collision_reason='none', execution_state_verified=True, eligible_external=True)


class FakeClient:
    configured=True
    def __init__(self, *, dry_run=True, margin='isolated', ambiguous=False, reject_message=None):
        self.config={'dry_run':dry_run,'force_entry_enable':True,'trading_mode':'futures','margin_mode':margin,'exchange':'binance'}
        self.open=[]; self.enter_calls=0; self.exit_calls=0; self.ambiguous=ambiguous; self.reject_message=reject_message
    async def show_config(self): return dict(self.config)
    async def status(self): return list(self.open)
    async def pair_candles(self, pair, timeframe, *, limit=2):
        row={'date':datetime.now(timezone.utc).isoformat(),'close':100,'atr':2,'enter_long':1,'enter_short':0,'raeved_technical_strength':90}
        return FreqtradePairFrame(pair=pair,timeframe=timeframe,strategy='RaevedTechnicalObserver',columns=list(row),rows=[row])
    async def force_enter_dryrun(self, *, pair, side, stake_amount, leverage, entry_tag, order_type='market'):
        self.enter_calls+=1
        if self.reject_message:
            raise FreqtradeClientError(self.reject_message)
        trade=FreqtradeOpenTrade(trade_id=str(76+self.enter_calls),pair=pair,side=side.upper(),enter_tag=entry_tag,open_rate=101,current_rate=101,
                                stake_amount=stake_amount,leverage=leverage,open_date=datetime.now(timezone.utc))
        self.open=[trade]
        if self.ambiguous: raise FreqtradeClientError('connection dropped after POST')
        return trade
    async def force_exit_dryrun(self, *, trade_id, order_type='market'):
        self.exit_calls+=1; self.open=[]; return {'result':'exit'}


async def _seed(journal, opp):
    await journal.upsert_opportunity(opp); return await journal.create_observed_intent(opp)


async def _expire_retry_cooldown(path, intent_id):
    async with aiosqlite.connect(path) as db:
        await db.execute(
            "UPDATE freqtrade_dryrun_executions SET last_submission_at='2000-01-01T00:00:00+00:00' WHERE intent_id=?",
            (intent_id,),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_executor_refuses_non_dryrun_and_non_isolated_before_mutation(tmp_path):
    for client in (FakeClient(dry_run=False), FakeClient(margin='cross')):
        path=str(tmp_path/f'{id(client)}.db'); journal=FreqtradeJournal(path); opp=_opp(); await _seed(journal,opp)
        executor=FreqtradeDryRunExecutor(client,journal,path,enabled=True)
        await executor.tick([opp])
        assert executor.ready is False; assert client.enter_calls==0; assert (await journal.list_intents())[0]['state']=='observed'


@pytest.mark.asyncio
async def test_auto_authorize_fill_reanchors_plan_and_sizes_stake(tmp_path):
    path=str(tmp_path/'raeved.db'); journal=FreqtradeJournal(path); opp=_opp(); await _seed(journal,opp); client=FakeClient()
    executor=FreqtradeDryRunExecutor(client,journal,path,enabled=True,risk_budget_usdt=10,max_stake_usdt=100)
    await executor.tick([opp])
    intent=(await journal.list_intents())[0]; execution=await executor.store.get(intent['id'])
    assert intent['state']=='dryrun_filled'; assert client.enter_calls==1; assert execution['trade_id']=='77'
    assert execution['fill_price']==101; assert execution['stop_loss']==99; assert execution['targets']==[105.0]
    assert 0 < execution['stake_usdt'] <= 100


@pytest.mark.asyncio
async def test_ambiguous_entry_reconciles_unique_tag_without_duplicate_submit(tmp_path):
    path=str(tmp_path/'raeved.db'); journal=FreqtradeJournal(path); opp=_opp(); await _seed(journal,opp); client=FakeClient(ambiguous=True)
    executor=FreqtradeDryRunExecutor(client,journal,path,enabled=True)
    await executor.tick([opp]); await executor.tick([])
    assert client.enter_calls==1; assert (await journal.list_intents())[0]['state']=='dryrun_filled'


@pytest.mark.asyncio
async def test_final_target_triggers_dryrun_force_exit(tmp_path):
    path=str(tmp_path/'raeved.db'); journal=FreqtradeJournal(path); opp=_opp(); await _seed(journal,opp); client=FakeClient()
    executor=FreqtradeDryRunExecutor(client,journal,path,enabled=True)
    await executor.tick([opp]); client.open[0]=client.open[0].model_copy(update={'current_rate':105.1})
    await executor.tick([])
    execution=(await executor.store.list_recent())[0]
    assert client.exit_calls==1; assert execution['status']=='closed'; assert execution['exit_reason']=='TP'


@pytest.mark.asyncio
async def test_attempt_limit_preserves_last_freqtrade_rejection(tmp_path):
    path=str(tmp_path/'raeved.db'); journal=FreqtradeJournal(path); opp=_opp(); intent=await _seed(journal,opp)
    client=FakeClient(reject_message='Freqtrade POST /forceenter failed: HTTP 400 - Pair is not in whitelist')
    executor=FreqtradeDryRunExecutor(client,journal,path,enabled=True,max_submit_attempts=2,retry_delay_seconds=1)

    await executor.tick([opp])
    await _expire_retry_cooldown(path, intent['id'])
    await executor.tick([])
    await _expire_retry_cooldown(path, intent['id'])
    await executor.tick([])

    current=(await journal.list_intents())[0]; execution=await executor.store.get(intent['id'])
    assert current['state']=='failed_terminal'
    assert execution['submission_attempts']==2
    assert 'dryrun-submit-attempt-limit after 2/2 attempts' in execution['last_error']
    assert 'Pair is not in whitelist' in execution['last_error']


@pytest.mark.asyncio
async def test_same_pair_authorized_intents_do_not_waste_duplicate_submissions(tmp_path):
    path=str(tmp_path/'raeved.db'); journal=FreqtradeJournal(path); client=FakeClient()
    first=await journal.create_intent(idempotency_key='raeved:a',origin='raeved',symbol='MELANIAUSDT',pair='MELANIA/USDT:USDT',side='LONG',
        reference_entry=1.0,stop_loss=.98,targets=[1.04],state='authorized')
    second=await journal.create_intent(idempotency_key='raeved:b',origin='raeved',symbol='MELANIAUSDT',pair='MELANIA/USDT:USDT',side='LONG',
        reference_entry=1.0,stop_loss=.98,targets=[1.04],state='authorized')
    executor=FreqtradeDryRunExecutor(client,journal,path,enabled=True)

    await executor.tick([])

    intents={item['id']:item for item in await journal.list_intents()}
    states={intents[first['id']]['state'],intents[second['id']]['state']}
    assert states=={'dryrun_filled','conflicted'}
    assert client.enter_calls==1
    conflicted=next(item for item in await executor.store.list_recent() if item['status']=='conflicted')
    assert 'only one open trade per pair' in conflicted['last_error']
