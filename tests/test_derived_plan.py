from datetime import datetime, timedelta, timezone

from app.derived_plan import derive_raeved_plan


def _bar(at: datetime, high: float, low: float, close: float) -> dict:
    return {
        'open_time': at,
        'high': high,
        'low': low,
        'close': close,
        'close_time': at + timedelta(seconds=59),
    }


def test_missing_entry_tp_sl_are_filled_from_detection_baseline():
    baseline_at = datetime(2026, 8, 27, 1, 0, tzinfo=timezone.utc)
    plan = derive_raeved_plan(
        side='LONG',
        baseline_price=100,
        baseline_at=baseline_at,
        bars=[],
        entry_low=None,
        entry_high=None,
        entry_kind='none',
        targets=[],
        stop_loss=None,
    )

    assert plan is not None
    assert plan.entry_price == 100
    assert plan.entry_origin == 'detection_baseline'
    assert plan.stop_loss == 99.25
    assert plan.targets == [100.75, 101.5, 102.25]
    assert plan.stop_origin == 'derived_atr'
    assert plan.targets_origin == 'derived_rr_1_2_3'
    assert plan.source_completeness_pct == 0.0


def test_source_values_are_kept_and_only_missing_stop_is_derived():
    baseline_at = datetime(2026, 8, 27, 1, 0, tzinfo=timezone.utc)
    plan = derive_raeved_plan(
        side='LONG',
        baseline_price=101,
        baseline_at=baseline_at,
        bars=[],
        entry_low=100,
        entry_high=100,
        entry_kind='explicit_entry',
        targets=[105, 110],
        stop_loss=None,
    )

    assert plan is not None
    assert plan.entry_price == 100
    assert plan.entry_origin == 'source'
    assert plan.targets == [105, 110]
    assert plan.targets_origin == 'source'
    assert plan.stop_loss == 99.25
    assert plan.stop_origin == 'derived_atr'
    assert plan.source_completeness_pct == 66.7


def test_source_stop_defines_risk_when_targets_are_missing():
    baseline_at = datetime(2026, 8, 27, 1, 0, tzinfo=timezone.utc)
    plan = derive_raeved_plan(
        side='SHORT',
        baseline_price=100,
        baseline_at=baseline_at,
        bars=[],
        entry_low=100,
        entry_high=100,
        entry_kind='explicit_entry',
        targets=[],
        stop_loss=105,
    )

    assert plan is not None
    assert plan.stop_loss == 105
    assert plan.stop_origin == 'source'
    assert plan.targets == [95, 90, 85]


def test_atr_uses_only_bars_closed_by_detection_time():
    baseline_at = datetime(2026, 8, 27, 1, 0, tzinfo=timezone.utc)
    bars = [
        _bar(baseline_at - timedelta(minutes=2), 101, 99, 100),
        _bar(baseline_at - timedelta(minutes=1), 101, 99, 100),
        # Huge future bar must not widen the generated plan after detection.
        _bar(baseline_at + timedelta(minutes=1), 150, 50, 100),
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

    assert plan is not None
    assert plan.atr_1m == 2.0
    assert plan.risk_distance == 3.0
    assert plan.stop_loss == 97.0
    assert plan.targets == [103.0, 106.0, 109.0]
