from datetime import datetime, timezone

import pytest

from app.execution.freqtrade import FreqtradeClientError, FreqtradeDryRunExecutor, FreqtradeJournal, FreqtradeOpenTrade, FreqtradeOpportunity, FreqtradePairFrame


def _opp():
    return FreqtradeOpportunity(key='BTC/USDT:USDT|LONG|c1', pair='BTC/USDT:USDT', symbol='BTCUSDT', side='LONG',
        strategy='RaevedTechnicalObserver', timeframe='5m', candle_at=datetime.now(timezone.utc), close_price=100,
        technical_strength=90, coordination_state='no_raeved_position', coordination_reason='none',
        execution_collision=False, execution_collision_reason='none', execution_state_verified=True, eligible_external=True)


class FakeClient:
    configured=True
    def __init__(self, *, dry_run=True, margin='isolated', ambiguous=False):
        self.config={'dry_run':dry_run,'force_entry_enable':True,'trading_mode':'futures','margin_mode':margin,'exchange':'binance'}
        self.open=[]; self.enter_calls=0; self.exit_calls=0; self.ambiguous=ambiguous
    async def show_config(self): return dict(self.config)
    async def status(self): return list(self.open)
    async def pair_candles(self, pair, timeframe, *, limit=2):
        row={'date':datetime.now(timezone.utc).isoformat(),'close':100,'atr':2,'enter_long':1,'enter_short':0,'raeved_technical_strength':90}
        return FreqtradePairFrame(pair=pair,timeframe=timeframe,strategy='RaevedTechnicalObserver',columns=list(row),rows=[row])
    async def force_enter_dryrun(self, *, pair, side, stake_amount, leverage, entry_tag, order_type='market'):
        self.enter_calls+=1
        trade=FreqtradeOpenTrade(trade_id='77',pair=pair,side=side.upper(),enter_tag=entry_tag,open_rate=101,current_rate=101,
                                stake_amount=stake_amount,leverage=leverage,open_date=datetime.now(timezone.utc))
        self.open=[trade]
        if self.ambiguous: raise FreqtradeClientError('connection dropped after POST')
        return trade
    async def force_exit_dryrun(self, *, trade_id, order_type='market'):
        self.exit_calls+=1; self.open=[]; return {'result':'exit'}


async def _seed(journal, opp):
    await journal.upsert_opportunity(opp); return await journal.create_observed_intent(opp)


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
