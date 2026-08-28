from types import SimpleNamespace

import pytest

import app.execution.router as router_module
from app.execution import ExecutionContext, ExecutionIntent, ExecutionRouter, PaperExecutionAdapter, ShadowExecutionAdapter
from app.execution.freqtrade import FreqtradeJournal
from app.execution_plan import PaperExecutionPlan
from app.models import AIAnalysis, Signal
from app.paper import FuturesPaperExecutor


class FakeStore:
    async def save_trade_and_account_state(self, trade, state): pass
    async def create_shadow_plan(self, *_args, **_kwargs): pass


def _signal():
    return Signal(post_id='post-1',username='source',symbol='BTCUSDT',side='LONG',score=88,reason='directional_call: bullish',
        analysis=AIAnalysis(relevant=True,assets=['BTC'],event_type='directional_call',direction='bullish',confidence=.9,impact=.9,urgency=.8,risk=.1))


def _plan():
    return PaperExecutionPlan(entry_price=100,targets=[103,106,109],stop_loss=97,targets_origin='adaptive_reanchored_to_fill',
        stop_origin='derived_reanchored_to_fill',reference_entry_price=100,reference_risk_distance=3,risk_distance=3,risk_distance_pct=3,
        first_target_rr=1,weighted_target_rr=2,minimum_rr=1,valid=True,reason='valid test plan')


@pytest.mark.asyncio
async def test_successful_raeved_paper_execution_is_mirrored_as_authorized_external_intent(tmp_path, monkeypatch):
    db=tmp_path/'raeved.db'
    monkeypatch.setattr(router_module,'get_settings',lambda:SimpleNamespace(freqtrade_dryrun_execution_enabled=True,database_path=str(db),
        freqtrade_dryrun_risk_budget_usdt=10.0,freqtrade_dryrun_leverage=1.0))
    store=FakeStore(); paper=FuturesPaperExecutor(10_000,.10,.50,fee_rate=0,slippage_rate=0)
    router=ExecutionRouter(PaperExecutionAdapter(paper,store),ShadowExecutionAdapter(store)); signal=_signal()
    intent=ExecutionIntent(origin='raeved',signal_id=9,signal_post_id=signal.post_id,username=signal.username,symbol=signal.symbol,
        side='LONG',source_score=88,viability_score=84,reference_price=100,planned_entry_price=100,stop_loss=97,
        targets=[103,106,109],weighted_target_rr=2,requested_leverage=1)
    result=await router.execute(ExecutionContext(intent,signal,_plan(),100,{'BTCUSDT':100}),'paper')
    rows=await FreqtradeJournal(str(db)).list_intents()
    assert result.status=='executed'; assert len(rows)==1; assert rows[0]['origin']=='raeved'; assert rows[0]['state']=='authorized'
    assert rows[0]['pair']=='BTC/USDT:USDT'; assert rows[0]['decision']['paper_trade_id']==result.trade_id
