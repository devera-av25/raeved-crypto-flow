from datetime import datetime, timezone

import pytest

from app.execution import (
    ExecutionContext,
    ExecutionIntent,
    ExecutionPolicy,
    ExecutionRouter,
    PaperExecutionAdapter,
    ShadowExecutionAdapter,
)
from app.execution_plan import PaperExecutionPlan
from app.models import AIAnalysis, Signal
from app.paper import FuturesPaperExecutor


class FakeStore:
    def __init__(self, daily_loss_reached: bool = False):
        self.daily_loss_reached = daily_loss_reached
        self.saved_trade = None
        self.saved_state = None
        self.shadow = None

    async def daily_loss_limit_reached(self, *_args, **_kwargs):
        return self.daily_loss_reached

    async def save_trade_and_account_state(self, trade, state):
        self.saved_trade = trade
        self.saved_state = state

    async def create_shadow_plan(self, signal_id, symbol, side, plan):
        self.shadow = (signal_id, symbol, side, plan)


def _signal() -> Signal:
    return Signal(
        post_id='post-1',
        username='source',
        symbol='BTCUSDT',
        side='LONG',
        score=88,
        reason='directional_call: bullish',
        analysis=AIAnalysis(
            relevant=True,
            assets=['BTC'],
            event_type='directional_call',
            direction='bullish',
            confidence=.9,
            impact=.9,
            urgency=.8,
            risk=.1,
        ),
    )


def _plan() -> PaperExecutionPlan:
    return PaperExecutionPlan(
        entry_price=100,
        targets=[103, 106, 109],
        stop_loss=97,
        targets_origin='adaptive_reanchored_to_fill',
        stop_origin='derived_reanchored_to_fill',
        reference_entry_price=100,
        reference_risk_distance=3,
        risk_distance=3,
        risk_distance_pct=3,
        first_target_rr=1,
        weighted_target_rr=2,
        minimum_rr=1,
        valid=True,
        reason='valid test plan',
    )


@pytest.mark.asyncio
async def test_policy_blocks_capital_execution_when_daily_loss_breaker_is_active():
    store = FakeStore(daily_loss_reached=True)
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    policy = ExecutionPolicy(
        store, paper, starting_cash_usdt=10_000, max_daily_loss_pct=.02,
        image_execution_enabled=False,
    )

    decision = await policy.authorize_raeved(
        mode='paper', signal_id=1, signal=_signal(), side='LONG', execution_plan=_plan(),
        reference_price=100, viability_score=84, all_prices={'BTCUSDT': 100},
        has_image_evidence=False, requested_leverage=1, now=datetime.now(timezone.utc),
    )

    assert not decision.allowed
    assert not decision.terminal
    assert 'daily-loss' in decision.reason


@pytest.mark.asyncio
async def test_shadow_research_is_not_blocked_by_account_drawdown():
    store = FakeStore(daily_loss_reached=True)
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    policy = ExecutionPolicy(
        store, paper, starting_cash_usdt=10_000, max_daily_loss_pct=.02,
        image_execution_enabled=False,
    )

    decision = await policy.authorize_raeved(
        mode='shadow', signal_id=1, signal=_signal(), side='LONG', execution_plan=_plan(),
        reference_price=100, viability_score=84, all_prices={'BTCUSDT': 100},
        has_image_evidence=False, requested_leverage=1, now=datetime.now(timezone.utc),
    )

    assert decision.allowed
    assert decision.intent is not None
    assert decision.intent.origin == 'raeved'
    assert decision.intent.side == 'LONG'


@pytest.mark.asyncio
async def test_image_execution_policy_remains_terminal_research_only_by_default():
    store = FakeStore()
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    policy = ExecutionPolicy(
        store, paper, starting_cash_usdt=10_000, max_daily_loss_pct=.02,
        image_execution_enabled=False,
    )

    decision = await policy.authorize_raeved(
        mode='paper', signal_id=1, signal=_signal(), side='LONG', execution_plan=_plan(),
        reference_price=100, viability_score=84, all_prices={'BTCUSDT': 100},
        has_image_evidence=True, requested_leverage=1, now=datetime.now(timezone.utc),
    )

    assert not decision.allowed
    assert decision.terminal
    assert 'image-derived' in decision.reason


@pytest.mark.asyncio
async def test_router_preserves_paper_execution_and_atomic_state_save_contract():
    store = FakeStore()
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    router = ExecutionRouter(PaperExecutionAdapter(paper, store), ShadowExecutionAdapter(store))
    signal = _signal()
    intent = ExecutionIntent(
        origin='raeved', signal_id=1, signal_post_id=signal.post_id, username=signal.username,
        symbol=signal.symbol, side='LONG', source_score=88, viability_score=84,
        reference_price=100, planned_entry_price=100, stop_loss=97,
        targets=[103, 106, 109], weighted_target_rr=2, requested_leverage=1,
    )

    result = await router.execute(
        ExecutionContext(intent, signal, _plan(), 100, {'BTCUSDT': 100}),
        'paper',
    )

    assert result.status == 'executed'
    assert result.trade_id is not None
    assert result.fill_price == 100
    assert store.saved_trade is not None
    assert store.saved_state is not None
    assert len(paper.portfolio.open_lots['BTCUSDT']) == 1


@pytest.mark.asyncio
async def test_router_shadow_records_lifecycle_without_opening_paper_lot():
    store = FakeStore()
    paper = FuturesPaperExecutor(10_000, .10, .50, fee_rate=0, slippage_rate=0)
    router = ExecutionRouter(PaperExecutionAdapter(paper, store), ShadowExecutionAdapter(store))
    signal = _signal()
    intent = ExecutionIntent(
        origin='raeved', signal_id=42, signal_post_id=signal.post_id, username=signal.username,
        symbol=signal.symbol, side='LONG', source_score=88, viability_score=84,
        reference_price=100, planned_entry_price=100, stop_loss=97,
        targets=[103, 106, 109], weighted_target_rr=2, requested_leverage=1,
    )

    result = await router.execute(
        ExecutionContext(intent, signal, _plan(), 100, {'BTCUSDT': 100}),
        'shadow',
    )

    assert result.status == 'shadowed'
    assert store.shadow is not None
    assert store.shadow[0] == 42
    assert paper.portfolio.open_lots == {}
