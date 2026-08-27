from datetime import datetime, timedelta, timezone

from app.adaptive_plan import derive_adaptive_plan


def _bar(open_time: datetime, open_price: float, high: float, low: float, close: float) -> dict:
    return {
        'open_time': open_time,
        'open': open_price,
        'high': high,
        'low': low,
        'close': close,
        'close_time': open_time + timedelta(seconds=59),
    }


def test_adaptive_long_plan_anchors_to_current_market_not_source_entry():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    bars = [
        _bar(now - timedelta(minutes=3), 19.50, 19.55, 19.40, 19.44),
        _bar(now - timedelta(minutes=1), 19.44, 19.48, 19.38, 19.42),
    ]

    plan = derive_adaptive_plan(
        side='LONG', current_price=19.42, now=now, bars=bars,
        source_entry_low=19.0, source_entry_high=19.1, source_entry_kind='entry_zone',
        source_targets=[20, 21], source_stop_loss=18.5,
    )

    assert plan is not None
    assert plan.entry_price == 19.42
    assert plan.entry_origin == 'adaptive_market'
    assert plan.stop_loss < plan.entry_price
    assert plan.targets[0] > plan.entry_price
    assert plan.targets_origin == 'adaptive_rr_1_2_3'
    assert plan.stop_origin == 'adaptive_atr_structure'
    assert plan.source_completeness_pct == 100.0


def test_adaptive_short_plan_moves_with_new_seen_market_price():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    bars = [
        _bar(now - timedelta(minutes=2), 19.46, 19.50, 19.40, 19.43),
        _bar(now - timedelta(minutes=1), 19.43, 19.47, 19.38, 19.40),
    ]

    first = derive_adaptive_plan(
        side='SHORT', current_price=19.40, now=now, bars=bars,
        source_entry_low=19.45, source_entry_high=19.50, source_entry_kind='entry_zone',
        source_targets=[19.30, 19.22, 19.10], source_stop_loss=19.68,
    )
    second = derive_adaptive_plan(
        side='SHORT', current_price=19.52, now=now + timedelta(seconds=5), bars=bars,
        source_entry_low=19.45, source_entry_high=19.50, source_entry_kind='entry_zone',
        source_targets=[19.30, 19.22, 19.10], source_stop_loss=19.68,
    )

    assert first is not None and second is not None
    assert first.entry_price == 19.40
    assert second.entry_price == 19.52
    assert first.stop_loss > first.entry_price
    assert second.stop_loss > second.entry_price
    assert first.targets[0] < first.entry_price
    assert second.targets[0] < second.entry_price
