from datetime import datetime, timedelta, timezone

from freqtrade_companion.selective_detail_backtest import resolve_trade_path


def _row(minutes: int, *, high: float, low: float):
    return {
        "date": datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes),
        "high": high,
        "low": low,
    }


def test_resolves_single_5m_target_without_detail():
    rows = [
        _row(0, high=100.5, low=99.5),
        _row(5, high=102.5, low=99.5),
    ]

    result = resolve_trade_path(
        rows,
        start_index=1,
        side="LONG",
        stop=99.0,
        target=102.0,
        detail_provider=lambda start, end: (),
    )

    assert result.state == "win"
    assert result.r_multiple == 2.0
    assert result.used_1m_detail is False
    assert result.reason == "5m_target_only"


def test_uses_1m_only_when_5m_touches_both_and_resolves_target_first():
    rows = [
        _row(0, high=100.5, low=99.5),
        _row(5, high=103.0, low=98.0),
    ]
    detail = [
        _row(5, high=102.2, low=99.4),
        _row(6, high=103.0, low=98.0),
    ]

    result = resolve_trade_path(
        rows,
        start_index=1,
        side="LONG",
        stop=99.0,
        target=102.0,
        detail_provider=lambda start, end: detail,
    )

    assert result.state == "win"
    assert result.r_multiple == 2.0
    assert result.used_1m_detail is True
    assert result.detail_1m_bars == 1
    assert result.reason == "1m_resolved_target_first"


def test_same_1m_bar_both_touch_remains_ambiguous():
    rows = [
        _row(0, high=100.5, low=99.5),
        _row(5, high=103.0, low=98.0),
    ]
    detail = [_row(5, high=103.0, low=98.0)]

    result = resolve_trade_path(
        rows,
        start_index=1,
        side="LONG",
        stop=99.0,
        target=102.0,
        detail_provider=lambda start, end: detail,
    )

    assert result.state == "ambiguous"
    assert result.r_multiple is None
    assert result.used_1m_detail is True
    assert result.reason == "both_touched_same_1m_candle"


def test_short_stop_only_is_loss():
    rows = [
        _row(0, high=100.5, low=99.5),
        _row(5, high=101.5, low=99.2),
    ]

    result = resolve_trade_path(
        rows,
        start_index=1,
        side="SHORT",
        stop=101.0,
        target=98.0,
        detail_provider=lambda start, end: (),
    )

    assert result.state == "loss"
    assert result.r_multiple == -1.0
    assert result.used_1m_detail is False


def test_timerange_end_keeps_trade_open():
    rows = [
        _row(0, high=100.5, low=99.5),
        _row(5, high=100.7, low=99.3),
    ]

    result = resolve_trade_path(
        rows,
        start_index=1,
        side="LONG",
        stop=99.0,
        target=102.0,
        detail_provider=lambda start, end: (),
    )

    assert result.state == "open"
    assert result.r_multiple is None
    assert result.reason == "timerange_ended_before_stop_or_target"
