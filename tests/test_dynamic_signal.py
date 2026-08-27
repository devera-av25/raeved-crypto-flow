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


def test_market_analysis_can_be_promoted_by_market_confirmation_without_changing_source_score():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    baseline_at = now - timedelta(minutes=2)
    bars = [
        _bar(now - timedelta(minutes=5), 99.6, 100.0, 99.4, 99.8),
        _bar(now - timedelta(minutes=1), 100.0, 100.4, 99.9, 100.2),
    ]
    plan = derive_raeved_plan(
        side='LONG',
        baseline_price=100,
        baseline_at=baseline_at,
        bars=bars,
        entry_low=None,
        entry_high=None,
        entry_kind='none',
        targets=[],
        stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=51.5,
        execution_threshold=75,
        event_type='market_analysis',
        side='LONG',
        current_price=100.8,
        post_created_at=now - timedelta(minutes=10),
        source_time_price=99.5,
        source_entry_kind='none',
        raeved_plan=plan,
        bars=bars,
        max_chase_pct=3,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert assessment.source_score == 51.5
    assert assessment.market_adjustment > 0
    assert assessment.viability_score >= 75
    assert assessment.execution_ok is True


def test_market_movement_can_demote_a_high_source_score():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    baseline_at = now - timedelta(minutes=5)
    bars = [
        _bar(now - timedelta(minutes=5), 100, 100.2, 99.5, 99.8),
        _bar(now - timedelta(minutes=1), 97.5, 97.7, 96.5, 96.8),
    ]
    plan = derive_raeved_plan(
        side='LONG',
        baseline_price=100,
        baseline_at=baseline_at,
        bars=[],
        entry_low=100,
        entry_high=100,
        entry_kind='explicit_entry',
        targets=[105],
        stop_loss=95,
    )

    assessment = evaluate_dynamic_signal(
        source_score=88,
        execution_threshold=75,
        event_type='new_trade_setup',
        side='LONG',
        current_price=96.8,
        post_created_at=now - timedelta(minutes=10),
        source_time_price=100,
        source_entry_kind='explicit_entry',
        raeved_plan=plan,
        bars=bars,
        max_chase_pct=3,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert assessment.market_adjustment < 0
    assert assessment.execution_ok is False


def test_lifecycle_update_never_becomes_candidate_even_with_high_source_score():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    plan = derive_raeved_plan(
        side='LONG',
        baseline_price=100,
        baseline_at=now,
        bars=[],
        entry_low=None,
        entry_high=None,
        entry_kind='none',
        targets=[],
        stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=95,
        execution_threshold=75,
        event_type='position_closed',
        side='LONG',
        current_price=101,
        post_created_at=now - timedelta(seconds=30),
        source_time_price=100,
        source_entry_kind='none',
        raeved_plan=plan,
        bars=[],
        max_chase_pct=3,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert assessment.viability.status == 'update_only'
    assert assessment.execution_ok is False
    assert assessment.viability_score == 0


def test_market_now_expires_even_though_raeved_has_detection_baseline_plan():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    plan = derive_raeved_plan(
        side='LONG',
        baseline_price=100,
        baseline_at=now - timedelta(minutes=10),
        bars=[],
        entry_low=None,
        entry_high=None,
        entry_kind='market_now',
        targets=[],
        stop_loss=None,
    )

    assessment = evaluate_dynamic_signal(
        source_score=90,
        execution_threshold=75,
        event_type='new_trade_setup',
        side='LONG',
        current_price=100.5,
        post_created_at=now - timedelta(minutes=10),
        source_time_price=99.8,
        source_entry_kind='market_now',
        raeved_plan=plan,
        bars=[],
        max_chase_pct=3,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert assessment.viability.status == 'stale_market_call'
    assert assessment.execution_ok is False
