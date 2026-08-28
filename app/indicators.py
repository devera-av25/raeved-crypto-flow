"""Deterministic market indicators used as research context.

These values deliberately do not decide execution.  They are recorded alongside
each futures signal so their relationship with subsequently observed plan
outcomes can be measured before any eligibility rule is changed.
"""

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class IndicatorContext:
    timeframe: str
    sample_count: int
    rsi_14: float | None
    rsi_state: str
    macd_line: float | None
    macd_signal: float | None
    macd_histogram: float | None
    macd_state: str
    trend_1h_pct: float | None
    trend_4h_pct: float | None

    def model_dump(self) -> dict[str, Any]:
        return asdict(self)


def _closes(bars: list[dict] | None) -> list[float]:
    values: list[float] = []
    for bar in bars or []:
        try:
            close = float(bar.get('close'))
        except (AttributeError, TypeError, ValueError):
            continue
        if close > 0:
            values.append(close)
    return values


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    multiplier = 2.0 / (max(1, int(period)) + 1.0)
    result = [values[0]]
    for value in values[1:]:
        result.append((value - result[-1]) * multiplier + result[-1])
    return result


def _rsi_14(closes: list[float], period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    changes = [current - previous for previous, current in zip(closes, closes[1:])]
    average_gain = sum(max(change, 0.0) for change in changes[:period]) / period
    average_loss = sum(max(-change, 0.0) for change in changes[:period]) / period
    for change in changes[period:]:
        average_gain = ((average_gain * (period - 1)) + max(change, 0.0)) / period
        average_loss = ((average_loss * (period - 1)) + max(-change, 0.0)) / period
    if average_loss == 0:
        return 100.0 if average_gain > 0 else 50.0
    relative_strength = average_gain / average_loss
    return 100.0 - (100.0 / (1.0 + relative_strength))


def _return_pct(closes: list[float], periods: int) -> float | None:
    if len(closes) <= periods or closes[-(periods + 1)] <= 0:
        return None
    return ((closes[-1] / closes[-(periods + 1)]) - 1.0) * 100.0


def market_indicator_context(bars: list[dict] | None, timeframe: str = '15m') -> IndicatorContext:
    """Return standard RSI(14) and MACD(12,26,9) for ordered candle closes."""
    closes = _closes(bars)
    rsi = _rsi_14(closes)
    rsi_state = 'unavailable'
    if rsi is not None:
        rsi_state = 'overbought' if rsi >= 70 else 'oversold' if rsi <= 30 else 'bullish' if rsi >= 50 else 'bearish'

    macd_line = macd_signal = histogram = None
    macd_state = 'unavailable'
    if len(closes) >= 35:
        fast = _ema(closes, 12)
        slow = _ema(closes, 26)
        macd_series = [fast_value - slow_value for fast_value, slow_value in zip(fast, slow)]
        signal_series = _ema(macd_series, 9)
        macd_line = macd_series[-1]
        macd_signal = signal_series[-1]
        histogram = macd_line - macd_signal
        macd_state = 'bullish' if histogram >= 0 and macd_line >= 0 else 'bearish' if histogram <= 0 and macd_line <= 0 else 'recovering' if histogram > 0 else 'weakening'
    trend_1h = _return_pct(closes, 4)
    trend_4h = _return_pct(closes, 16)

    return IndicatorContext(
        timeframe=timeframe,
        sample_count=len(closes),
        rsi_14=round(rsi, 4) if rsi is not None else None,
        rsi_state=rsi_state,
        macd_line=round(macd_line, 12) if macd_line is not None else None,
        macd_signal=round(macd_signal, 12) if macd_signal is not None else None,
        macd_histogram=round(histogram, 12) if histogram is not None else None,
        macd_state=macd_state,
        # The selected candles are 15m, therefore 4 and 16 completed bars are
        # simple, reproducible one- and four-hour market-regime observations.
        trend_1h_pct=round(trend_1h, 4) if trend_1h is not None else None,
        trend_4h_pct=round(trend_4h, 4) if trend_4h is not None else None,
    )
