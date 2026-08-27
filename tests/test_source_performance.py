from datetime import datetime, timedelta, timezone

from app.source_performance import evaluate_source_pre_detection


def _bar(open_time: datetime, high: float, low: float) -> dict:
    return {
        'open_time': open_time,
        'close_time': open_time + timedelta(seconds=59),
        'high': high,
        'low': low,
    }


def test_source_tp_hit_before_seen_is_recorded_even_if_price_pulls_back():
    post = datetime(2026, 8, 27, 12, 0, 10, tzinfo=timezone.utc)
    seen = datetime(2026, 8, 27, 12, 5, 0, tzinfo=timezone.utc)
    bars = [
        _bar(datetime(2026, 8, 27, 12, 1, tzinfo=timezone.utc), 106, 100),
        _bar(datetime(2026, 8, 27, 12, 4, tzinfo=timezone.utc), 104, 102),
    ]

    result = evaluate_source_pre_detection(
        side='LONG', post_created_at=post, seen_at=seen,
        post_price=100, seen_price=103,
        entry_low=100, entry_high=100, entry_kind='explicit_entry',
        targets=[105, 110], stop_loss=95, bars=bars,
    )

    assert result.status == 'partial_profit'
    assert result.tp_hit_count == 1
    assert result.stop_loss_touched is False
    assert result.best_directional_move_pct == 6.0
    assert result.directional_return_pct == 3.0


def test_source_stop_touch_before_seen_stays_invalidated_after_recovery():
    post = datetime(2026, 8, 27, 12, 0, 10, tzinfo=timezone.utc)
    seen = datetime(2026, 8, 27, 12, 5, 0, tzinfo=timezone.utc)
    bars = [
        _bar(datetime(2026, 8, 27, 12, 2, tzinfo=timezone.utc), 101, 94),
        _bar(datetime(2026, 8, 27, 12, 4, tzinfo=timezone.utc), 104, 99),
    ]

    result = evaluate_source_pre_detection(
        side='LONG', post_created_at=post, seen_at=seen,
        post_price=100, seen_price=103,
        entry_low=100, entry_high=100, entry_kind='explicit_entry',
        targets=[110], stop_loss=95, bars=bars,
    )

    assert result.status == 'invalidated'
    assert result.stop_loss_touched is True
    assert result.worst_directional_move_pct == -6.0


def test_same_minute_tp_and_sl_path_is_marked_uncertain():
    post = datetime(2026, 8, 27, 12, 0, 10, tzinfo=timezone.utc)
    seen = datetime(2026, 8, 27, 12, 3, 0, tzinfo=timezone.utc)
    bars = [
        _bar(datetime(2026, 8, 27, 12, 1, tzinfo=timezone.utc), 106, 94),
    ]

    result = evaluate_source_pre_detection(
        side='LONG', post_created_at=post, seen_at=seen,
        post_price=100, seen_price=100,
        entry_low=100, entry_high=100, entry_kind='explicit_entry',
        targets=[105], stop_loss=95, bars=bars,
    )

    assert result.status == 'sequence_uncertain'
    assert result.sequence_uncertain is True
    assert result.tp_hit_count == 1
    assert result.stop_loss_touched is True
