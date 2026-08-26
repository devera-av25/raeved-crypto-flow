from datetime import datetime, timedelta, timezone

from app.entry import extract_explicit_entry_zone, validate_entry_gate


def test_extracts_multiple_bmt_entry_lines():
    text = '''#BMT/USDT: LONG: 50x
ENTRY PRICE: 0.02480
2nd ENTRY: 0.02410
TAKE- PROFIT: 0.02585-0.02640-0.02800
STOP LOSS: 0.02370'''

    assert extract_explicit_entry_zone(text) == (0.0241, 0.0248)


def test_extracts_slash_separated_entry_zone():
    text = '''#BTR/ USDT: LONG: 20X50
ENTRY Zone:0.08700/0.08200
Profit Targets: 0.09000-0.10500-0.12000-0.15000'''

    assert extract_explicit_entry_zone(text) == (0.082, 0.087)


def test_hour_old_signal_can_execute_when_market_is_near_explicit_entry():
    now = datetime(2026, 8, 26, 12, 0, tzinfo=timezone.utc)
    result = validate_entry_gate(
        'ENTRY: 100.0',
        now - timedelta(minutes=55),
        102.5,
        max_entry_deviation_pct=0.03,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert result.passed is True
    assert result.reason == 'entry_within_tolerance'
    assert result.distance_pct == 2.5


def test_hour_old_signal_is_blocked_when_market_has_moved_too_far_from_entry():
    now = datetime(2026, 8, 26, 12, 0, tzinfo=timezone.utc)
    result = validate_entry_gate(
        'ENTRY: 100.0',
        now - timedelta(minutes=55),
        110.0,
        max_entry_deviation_pct=0.03,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert result.passed is False
    assert result.reason == 'entry_too_far_from_market'
    assert result.distance_pct == 10.0


def test_old_post_without_explicit_entry_is_research_only():
    now = datetime(2026, 8, 26, 12, 0, tzinfo=timezone.utc)
    result = validate_entry_gate(
        'Buy MOVE and thank me later',
        now - timedelta(minutes=20),
        0.01,
        max_entry_deviation_pct=0.03,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert result.passed is False
    assert result.reason == 'stale_without_explicit_entry'
    assert result.entry_low is None


def test_fresh_post_without_explicit_entry_can_still_execute():
    now = datetime(2026, 8, 26, 12, 0, tzinfo=timezone.utc)
    result = validate_entry_gate(
        'Buy MOVE and thank me later',
        now - timedelta(minutes=2),
        0.01,
        max_entry_deviation_pct=0.03,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert result.passed is True
    assert result.reason == 'fresh_without_explicit_entry'
