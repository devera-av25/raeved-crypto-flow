from datetime import datetime, timedelta, timezone

from app.indicators import market_indicator_context


def _bars(closes: list[float]) -> list[dict]:
    start = datetime(2026, 8, 27, tzinfo=timezone.utc)
    return [
        {'open_time': start + timedelta(minutes=15 * index), 'close': close}
        for index, close in enumerate(closes)
    ]


def test_indicator_context_reports_standard_rsi_and_bullish_macd_from_sufficient_history():
    context = market_indicator_context(_bars([100 + index for index in range(40)]))

    assert context.timeframe == '15m'
    assert context.sample_count == 40
    assert context.rsi_14 == 100.0
    assert context.rsi_state == 'overbought'
    assert context.macd_line is not None
    assert context.macd_signal is not None
    assert context.macd_histogram is not None
    assert context.macd_state == 'bullish'
    assert context.trend_1h_pct is not None and context.trend_1h_pct > 0
    assert context.trend_4h_pct is not None and context.trend_4h_pct > 0


def test_indicator_context_is_explicit_when_history_is_insufficient():
    context = market_indicator_context(_bars([100, 101, 99]))

    assert context.rsi_14 is None
    assert context.macd_line is None
    assert context.rsi_state == 'unavailable'
    assert context.macd_state == 'unavailable'
    assert context.trend_1h_pct is None
    assert context.trend_4h_pct is None
