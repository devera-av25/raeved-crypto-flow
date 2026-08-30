from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.execution.diagnostics import record_execution_diagnostic
from app.execution.policy import ExecutionPolicy
from app.execution_diagnostics_ui import execution_diagnostics_ui_injection
from app.models import AIAnalysis, ImageEvidence, Signal, SignalEvidence, SocialPost
from app.paper import FuturesPaperExecutor
from app.store import Store


async def _seed_actionable_signal(store: Store, *, with_image: bool = False) -> tuple[int, Signal]:
    now = datetime.now(timezone.utc)
    post = SocialPost(
        id='diag-post',
        username='diag_source',
        text='WLD short setup',
        created_at=now,
        detected_at=now,
    )
    await store.save_post_if_new(post)
    analysis = AIAnalysis(
        relevant=True,
        assets=['WLD'],
        event_type='trade_signal',
        direction='bearish',
        confidence=.9,
        impact=.8,
        urgency=.8,
        risk=.2,
    )
    evidence = SignalEvidence(
        image=[
            ImageEvidence(media_url='https://example.invalid/wld.png', sha256='abc123')
        ] if with_image else []
    )
    signal = Signal(
        post_id=post.id,
        username=post.username,
        symbol='WLDUSDT',
        side='SHORT',
        score=82,
        reason='trade_signal: bearish',
        analysis=analysis,
        evidence=evidence,
        created_at=now,
    )
    signal_id = await store.save_signal(signal)
    await store.create_signal_outcome(
        signal_id=signal_id,
        signal=signal,
        post=post,
        ai_started_at=now,
        ai_completed_at=now,
        baseline_price=.38,
        baseline_at=now,
        price_ready_at=now,
        market_supported=True,
    )
    return signal_id, signal


@pytest.mark.asyncio
async def test_downstream_block_overrides_eligible_analytics_status(tmp_path):
    store = Store(str(tmp_path / 'diagnostics.db'))
    await store.init()
    signal_id, _ = await _seed_actionable_signal(store)

    await record_execution_diagnostic(
        store,
        signal_id,
        status='research_only',
        stage='execution_policy',
        reason='image-derived execution remains disabled; research decision retained only',
        terminal=True,
        details={'has_image_evidence': True, 'image_execution_enabled': False},
    )

    row = (await store.analytics(window_hours=24))['recent_outcomes'][0]
    assert row['execution_status'] == 'research_only'
    assert row['execution_stage'] == 'execution_policy'
    assert 'image-derived execution remains disabled' in row['execution_reason']
    assert row['execution_terminal'] is True
    assert row['execution_details']['image_execution_enabled'] is False
    assert row['execution_history'][0]['status'] == 'research_only'


@pytest.mark.asyncio
async def test_image_execution_policy_records_terminal_research_only_reason(tmp_path):
    store = Store(str(tmp_path / 'policy-diagnostics.db'))
    await store.init()
    signal_id, signal = await _seed_actionable_signal(store)
    paper = FuturesPaperExecutor(100000, .03, .10)
    policy = ExecutionPolicy(
        store,
        paper,
        starting_cash_usdt=100000,
        max_daily_loss_pct=.02,
        image_execution_enabled=False,
    )

    class Plan:
        valid = True
        entry_price = .3774
        stop_loss = .3802
        targets = [.3746, .3717, .3689]
        weighted_target_rr = 2.0

    decision = await policy.authorize_raeved(
        mode='paper',
        signal_id=signal_id,
        signal=signal,
        side='SHORT',
        execution_plan=Plan(),
        reference_price=.3774,
        viability_score=84,
        all_prices={'WLDUSDT': .3774},
        has_image_evidence=True,
        requested_leverage=1,
        now=datetime.now(timezone.utc),
    )

    assert decision.allowed is False
    assert decision.terminal is True
    row = (await store.analytics(window_hours=24))['recent_outcomes'][0]
    assert row['execution_status'] == 'research_only'
    assert 'image-derived execution remains disabled' in row['execution_reason']


@pytest.mark.asyncio
async def test_legacy_eligible_image_signal_recovers_missing_execution_block(tmp_path, monkeypatch):
    # This test validates legacy recovery specifically when image execution is
    # disabled. Do not let a developer's local .env change that test premise.
    monkeypatch.setattr(
        'app.config.get_settings',
        lambda: SimpleNamespace(image_execution_enabled=False),
    )

    store = Store(str(tmp_path / 'legacy-image.db'))
    await store.init()
    signal_id, signal = await _seed_actionable_signal(store, with_image=True)
    await store.save_signal_decision(
        signal_id,
        signal.evidence.model_dump(mode='json'),
        {'symbol': signal.symbol, 'mark_price': .3774},
        {'execution_ok': True, 'viability_score': 84.0},
    )

    row = (await store.analytics(window_hours=24))['recent_outcomes'][0]
    assert row['execution_status'] == 'research_only'
    assert row['execution_stage'] == 'execution_policy'
    assert row['execution_details']['recovered_from_legacy_decision'] is True
    assert 'image-derived execution remains disabled' in row['execution_reason']


def test_execution_diagnostics_ui_exposes_reason_and_issue_filters():
    html = execution_diagnostics_ui_injection()
    assert 'execution_reason' in html
    assert 'execdiag-inline' in html
    assert "['blocked','Blocked']" in html
    assert "['research_only','Research only']" in html
    assert '<b>Trail</b>' in html
