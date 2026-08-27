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


def test_extracts_side_asset_price_shorthand_without_entry_word():
    assert extract_explicit_entry_zone('LONG BTC: 60400') == (60400.0, 60400.0)
    assert extract_explicit_entry_zone('$ETH SHORT @ 2550') == (2550.0, 2550.0)


def test_extracts_buy_zone_without_entry_word():
    assert extract_explicit_entry_zone('#BICO LONG SETUP\nBUY ZONE: $0.022') == (0.022, 0.022)


def test_does_not_treat_leverage_as_shorthand_entry():
    assert extract_explicit_entry_zone('#BMT/USDT: LONG: 50x') is None
    assert extract_explicit_entry_zone('#BTR/USDT: LONG: 20X50') is None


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


def test_hour_old_shorthand_signal_can_execute_when_market_is_near_entry():
    now = datetime(2026, 8, 26, 12, 0, tzinfo=timezone.utc)
    result = validate_entry_gate(
        'LONG BTC: 60400',
        now - timedelta(minutes=30),
        61000,
        max_entry_deviation_pct=0.03,
        no_entry_max_age_seconds=300,
        now=now,
    )

    assert result.passed is True
    assert result.entry_low == 60400
    assert result.reason == 'entry_within_tolerance'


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


def test_grounded_semantic_entry_can_be_used_as_fallback():
    now = datetime(2026, 8, 26, 12, 0, tzinfo=timezone.utc)
    result = validate_entry_gate(
        'BTC breakout trigger 60400',
        now - timedelta(minutes=30),
        61000,
        max_entry_deviation_pct=0.03,
        no_entry_max_age_seconds=300,
        semantic_entry_low=60400,
        semantic_entry_high=60400,
        now=now,
    )

    assert result.passed is True
    assert result.entry_low == 60400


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
