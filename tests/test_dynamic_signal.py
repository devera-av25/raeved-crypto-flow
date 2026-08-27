from datetime import datetime, timedelta, timezone

from app.derived_plan import derive_raeved_plan
from app.dynamic_signal import evaluate_dynamic_signal


def _bar(open_time: datetime, open_price: float, high: float, low: float, close: float) -> dict:
    return {
        'open_time': open_time,
        'open': open_price,
        'high': high,
        'low': low,
        'close': close,
        'close_time': open_time + timedelta(seconds=59),
    }


def test_directional_call_can_be_tradeable_with_adaptive_plan_and_market_confirmation():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    baseline_at = now - timedelta(minutes=2)
    bars = [
        _bar(now - timedelta(minutes=5), 99.6, 100.0, 99.4, 99.8),
        _bar(now - timedelta(minutes=1), 100.0, 100.3, 99.9, 100.2),
    ]
    plan = derive_raeved_plan(
        side='LONG', baseline_price=100, baseline_at=baseline_at, bars=bars,
        entry_low=None, entry_high=None, entry_kind='none', targets=[], stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=51.5, source_score_floor=50, viability_threshold=75,
        event_type='directional_call', side='LONG', current_price=100.4,
        post_created_at=now - timedelta(minutes=10), plan_start_at=baseline_at,
        source_time_price=99.5, source_entry_kind='none', raeved_plan=plan,
        bars=bars, max_chase_pct=3, now=now,
    )

    assert assessment.source_score == 51.5
    assert assessment.source_gate_ok is True
    assert assessment.viability_score >= 75
    assert assessment.execution_ok is True
    assert assessment.viability.target_hits_gate_entry is False
    assert assessment.raeved_plan is not None
    assert assessment.raeved_plan.entry_origin == 'adaptive_market'
    assert assessment.raeved_plan.entry_price == 100.4
    assert assessment.viability.status == 'adaptive_ready'
    assert round(assessment.market_adjustment, 6) == round(assessment.viability_score - 51.5, 6)


def test_adaptive_plan_replaces_old_derived_targets_instead_of_creating_a_dead_zone():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    baseline_at = now - timedelta(minutes=2)
    bars = [
        _bar(now - timedelta(minutes=5), 99.2, 99.5, 99.0, 99.3),
        _bar(now - timedelta(minutes=1), 100.5, 101.2, 100.4, 101.0),
    ]
    reference = derive_raeved_plan(
        side='LONG', baseline_price=100, baseline_at=baseline_at, bars=[],
        entry_low=None, entry_high=None, entry_kind='none', targets=[], stop_loss=None,
    )
    assessment = evaluate_dynamic_signal(
        source_score=80, source_score_floor=50, viability_threshold=75,
        event_type='directional_call', side='LONG', current_price=101.0,
        post_created_at=now - timedelta(minutes=15), plan_start_at=baseline_at,
        source_time_price=98.0, source_entry_kind='none', raeved_plan=reference,
        bars=bars, max_chase_pct=3, now=now,
    )

    assert reference.targets_origin == 'derived_rr_1_2_3'
    assert assessment.raeved_plan is not None
    assert assessment.raeved_plan.entry_price == 101.0
    assert assessment.raeved_plan.targets_origin == 'adaptive_rr_1_2_3'
    assert assessment.viability.tp_hit_count == 0
    assert assessment.viability.target_hits_gate_entry is False
    assert assessment.viability.status == 'adaptive_ready'
    assert assessment.viability_score >= 75
    assert assessment.execution_ok is True


def test_market_analysis_is_research_only_even_when_price_moves_directionally():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    baseline_at = now - timedelta(minutes=2)
    bars = [
        _bar(now - timedelta(minutes=5), 99.6, 100.0, 99.4, 99.8),
        _bar(now - timedelta(minutes=1), 100.0, 100.3, 99.9, 100.2),
    ]
    plan = derive_raeved_plan(
        side='LONG', baseline_price=100, baseline_at=baseline_at, bars=bars,
        entry_low=None, entry_high=None, entry_kind='none', targets=[], stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=90, source_score_floor=50, viability_threshold=75,
        event_type='market_analysis', side='LONG', current_price=100.8,
        post_created_at=now - timedelta(minutes=5), plan_start_at=baseline_at,
        source_time_price=99.5, source_entry_kind='none', raeved_plan=plan,
        bars=bars, max_chase_pct=3, now=now,
    )

    assert assessment.viability.status == 'research_only'
    assert assessment.execution_ok is False
    assert assessment.viability_score == 20


def test_high_source_quality_does_not_override_bad_market_viability():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    baseline_at = now - timedelta(minutes=5)
    bars = [
        _bar(now - timedelta(minutes=5), 100, 100.2, 99.5, 99.8),
        _bar(now - timedelta(minutes=1), 97.5, 97.7, 96.5, 96.8),
    ]
    plan = derive_raeved_plan(
        side='LONG', baseline_price=100, baseline_at=baseline_at, bars=[],
        entry_low=100, entry_high=100, entry_kind='explicit_entry', targets=[105], stop_loss=95,
    )

    assessment = evaluate_dynamic_signal(
        source_score=88, source_score_floor=50, viability_threshold=75,
        event_type='new_trade_setup', side='LONG', current_price=96.8,
        post_created_at=now - timedelta(minutes=10), plan_start_at=baseline_at,
        source_time_price=100, source_entry_kind='explicit_entry', raeved_plan=plan,
        bars=bars, max_chase_pct=3, now=now,
    )

    assert assessment.source_gate_ok is True
    assert assessment.viability_score < 75
    assert assessment.execution_ok is False
    assert assessment.viability.status == 'adaptive_against'


def test_strong_market_does_not_erase_semantic_uncertainty_below_source_floor():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    baseline_at = now - timedelta(minutes=2)
    bars = [
        _bar(now - timedelta(minutes=5), 99.5, 99.9, 99.4, 99.8),
        _bar(now - timedelta(minutes=1), 100.0, 100.3, 99.9, 100.2),
    ]
    plan = derive_raeved_plan(
        side='LONG', baseline_price=100, baseline_at=baseline_at, bars=bars,
        entry_low=None, entry_high=None, entry_kind='none', targets=[], stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=35, source_score_floor=50, viability_threshold=75,
        event_type='directional_call', side='LONG', current_price=100.4,
        post_created_at=now - timedelta(minutes=8), plan_start_at=baseline_at,
        source_time_price=99.4, source_entry_kind='none', raeved_plan=plan,
        bars=bars, max_chase_pct=3, now=now,
    )

    assert assessment.viability_score >= 75
    assert assessment.source_gate_ok is False
    assert assessment.execution_ok is False


def test_lifecycle_update_never_becomes_candidate_even_with_high_source_score():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    plan = derive_raeved_plan(
        side='LONG', baseline_price=100, baseline_at=now, bars=[],
        entry_low=None, entry_high=None, entry_kind='none', targets=[], stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=95, source_score_floor=50, viability_threshold=75,
        event_type='position_closed', side='LONG', current_price=101,
        post_created_at=now - timedelta(seconds=30), plan_start_at=now,
        source_time_price=100, source_entry_kind='none', raeved_plan=plan,
        bars=[], max_chase_pct=3, now=now,
    )

    assert assessment.viability.status == 'update_only'
    assert assessment.execution_ok is False
    assert assessment.viability_score == 0


def test_market_now_has_no_secondary_age_veto_after_threads_admission():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post_at = now - timedelta(minutes=10)
    baseline_at = now - timedelta(minutes=2)
    bars = [
        _bar(now - timedelta(minutes=5), 99.7, 100.0, 99.6, 99.9),
        _bar(now - timedelta(minutes=1), 100.0, 100.3, 99.9, 100.2),
    ]
    plan = derive_raeved_plan(
        side='LONG', baseline_price=100, baseline_at=baseline_at, bars=bars,
        entry_low=None, entry_high=None, entry_kind='market_now', targets=[], stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=90, source_score_floor=50, viability_threshold=75,
        event_type='new_trade_setup', side='LONG', current_price=100.4,
        post_created_at=post_at, plan_start_at=baseline_at,
        source_time_price=99.8, source_entry_kind='market_now', raeved_plan=plan,
        bars=bars, max_chase_pct=3, now=now,
    )

    assert assessment.viability.status != 'stale_market_call'
    assert assessment.viability_score >= 75
    assert assessment.execution_ok is True


def test_market_now_does_not_expire_just_because_time_passes():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post_at = now - timedelta(minutes=10)
    baseline_at = post_at + timedelta(minutes=2)
    bars = [
        _bar(now - timedelta(minutes=5), 99.7, 100.0, 99.6, 99.9),
        _bar(now - timedelta(minutes=1), 100.0, 100.3, 99.9, 100.2),
    ]
    plan = derive_raeved_plan(
        side='LONG', baseline_price=100, baseline_at=baseline_at, bars=bars,
        entry_low=None, entry_high=None, entry_kind='market_now', targets=[], stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=90, source_score_floor=50, viability_threshold=75,
        event_type='new_trade_setup', side='LONG', current_price=100.4,
        post_created_at=post_at, plan_start_at=baseline_at,
        source_time_price=99.8, source_entry_kind='market_now', raeved_plan=plan,
        bars=bars, max_chase_pct=3, now=now,
    )

    assert assessment.viability.status != 'stale_market_call'
    assert assessment.viability_score >= 75
    assert assessment.execution_ok is True
