from datetime import datetime, timedelta, timezone

from app.viability import evaluate_signal_viability


def _bar(open_time: datetime, open_price: float, high: float, low: float, close: float) -> dict:
    return {
        'open_time': open_time,
        'open': open_price,
        'high': high,
        'low': low,
        'close': close,
        'close_time': open_time + timedelta(seconds=59),
    }


def test_long_signal_marks_extended_move_as_too_late():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post = now - timedelta(minutes=10)
    bars = [
        _bar(now - timedelta(minutes=5), 103, 104, 102.5, 103.5),
        _bar(now - timedelta(minutes=1), 104, 105, 103.8, 104.8),
    ]

    result = evaluate_signal_viability(
        side='LONG', event_type='new_trade_setup', current_price=105,
        post_created_at=post, entry_low=100, entry_high=100,
        entry_kind='explicit_entry', source_time_price=100, targets=[110],
        stop_loss=95, bars=bars, max_chase_pct=3,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.status == 'too_late'
    assert result.execution_ok is False
    assert result.directional_move_pct == 5.0


def test_long_below_entry_can_be_better_price_when_momentum_recovers():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post = now - timedelta(minutes=12)
    bars = [
        _bar(now - timedelta(minutes=15), 99.5, 100, 99, 99.2),
        _bar(now - timedelta(minutes=5), 96.5, 97.0, 96.0, 96.4),
        _bar(now - timedelta(minutes=1), 96.7, 97.2, 96.6, 97.0),
    ]

    result = evaluate_signal_viability(
        side='LONG', event_type='new_trade_setup', current_price=97.2,
        post_created_at=post, entry_low=100, entry_high=100,
        entry_kind='explicit_entry', source_time_price=100, targets=[110],
        stop_loss=95, bars=bars, max_chase_pct=3,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.directional_move_pct < 0
    assert result.momentum_state in {'supportive', 'recovering'}
    assert result.status == 'better_price_recovering'
    assert result.execution_ok is True


def test_long_signal_is_invalidated_when_stop_was_touched_even_if_price_recovered():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post = now - timedelta(minutes=10, seconds=30)
    bars = [
        _bar(now - timedelta(minutes=9), 99, 100, 94.5, 95.5),
        _bar(now - timedelta(minutes=1), 101, 102.5, 100.8, 102),
    ]

    result = evaluate_signal_viability(
        side='LONG', event_type='new_trade_setup', current_price=102,
        post_created_at=post, entry_low=100, entry_high=100,
        entry_kind='explicit_entry', source_time_price=100, targets=[110],
        stop_loss=95, bars=bars, max_chase_pct=3,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.stop_loss_touched is True
    assert result.status == 'invalidated'
    assert result.execution_ok is False


def test_long_signal_is_late_when_tp1_was_already_hit():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post = now - timedelta(minutes=10, seconds=30)
    bars = [
        _bar(now - timedelta(minutes=8), 104, 111, 103, 109),
        _bar(now - timedelta(minutes=1), 104, 105, 103, 104),
    ]

    result = evaluate_signal_viability(
        side='LONG', event_type='new_trade_setup', current_price=104,
        post_created_at=post, entry_low=100, entry_high=100,
        entry_kind='explicit_entry', source_time_price=100, targets=[110, 120],
        stop_loss=95, bars=bars, max_chase_pct=5,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.tp_hit_count == 1
    assert result.status == 'target_hit'
    assert result.execution_ok is False


def test_derived_tp_hit_is_advisory_and_does_not_block_market_confirmation():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post = now - timedelta(minutes=2, seconds=10)
    bars = [
        _bar(now - timedelta(minutes=5), 99.2, 99.5, 99.0, 99.3),
        _bar(now - timedelta(minutes=1), 100.5, 101.2, 100.4, 101.0),
    ]

    result = evaluate_signal_viability(
        side='LONG', event_type='new_trade_setup', current_price=101.0,
        post_created_at=post, entry_low=100, entry_high=100,
        entry_kind='explicit_entry', source_time_price=None,
        targets=[100.75, 101.5, 102.25], stop_loss=99.25, bars=bars,
        max_chase_pct=3, no_entry_max_age_seconds=300, now=now,
        target_hits_gate_entry=False,
    )

    assert result.tp_hit_count >= 1
    assert result.target_hits_gate_entry is False
    assert result.status == 'moving_as_expected'
    assert result.viability_score >= 75
    assert result.execution_ok is True


def test_short_signal_uses_reversed_direction_for_entry_move():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post = now - timedelta(minutes=5)
    bars = [
        _bar(now - timedelta(minutes=5), 100, 100.2, 98, 98.5),
        _bar(now - timedelta(minutes=1), 97.8, 98, 96.8, 97),
    ]

    result = evaluate_signal_viability(
        side='SHORT', event_type='new_trade_setup', current_price=97,
        post_created_at=post, entry_low=100, entry_high=100,
        entry_kind='explicit_entry', source_time_price=100, targets=[95, 90],
        stop_loss=105, bars=bars, max_chase_pct=5,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.directional_move_pct == 3.0
    assert result.status == 'moving_as_expected'


def test_short_above_entry_with_downward_recovery_can_be_better_price():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    post = now - timedelta(minutes=12)
    bars = [
        _bar(now - timedelta(minutes=15), 100.5, 101, 100, 100.8),
        _bar(now - timedelta(minutes=5), 104, 104.5, 103.2, 104),
        _bar(now - timedelta(minutes=1), 103.8, 104, 102.8, 103),
    ]

    result = evaluate_signal_viability(
        side='SHORT', event_type='new_trade_setup', current_price=102.8,
        post_created_at=post, entry_low=100, entry_high=100,
        entry_kind='explicit_entry', source_time_price=100, targets=[95],
        stop_loss=105, bars=bars, max_chase_pct=3,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.directional_move_pct < 0
    assert result.momentum_state in {'supportive', 'recovering'}
    assert result.status == 'better_price_recovering'
    assert result.execution_ok is True


def test_position_closed_update_never_becomes_new_entry():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    result = evaluate_signal_viability(
        side='LONG', event_type='position_closed', current_price=101,
        post_created_at=now - timedelta(seconds=20), entry_low=None,
        entry_high=None, entry_kind='none', source_time_price=100, targets=[],
        stop_loss=None, bars=[], max_chase_pct=3,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.status == 'update_only'
    assert result.execution_ok is False


def test_fresh_market_now_uses_source_time_price_as_reference():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    result = evaluate_signal_viability(
        side='LONG', event_type='new_trade_setup', current_price=100.5,
        post_created_at=now - timedelta(seconds=30), entry_low=None,
        entry_high=None, entry_kind='market_now', source_time_price=100,
        targets=[], stop_loss=None, bars=[], max_chase_pct=3,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.entry_reference_price == 100
    assert result.directional_move_pct == 0.5
    assert result.status == 'moving_as_expected'
    assert result.execution_ok is True


def test_old_market_now_call_is_stale_even_if_price_returns_near_post_price():
    now = datetime(2026, 8, 27, 12, 20, tzinfo=timezone.utc)
    result = evaluate_signal_viability(
        side='LONG', event_type='new_trade_setup', current_price=100.2,
        post_created_at=now - timedelta(minutes=30), entry_low=None,
        entry_high=None, entry_kind='market_now', source_time_price=100,
        targets=[], stop_loss=None, bars=[], max_chase_pct=3,
        no_entry_max_age_seconds=300, now=now,
    )

    assert result.status == 'stale_market_call'
    assert result.execution_ok is False
