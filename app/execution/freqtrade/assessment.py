from datetime import datetime, timezone
from typing import Any

from .models import FreqtradePairFrame, FreqtradeTechnicalAssessment, TechnicalSide
from .symbols import to_raeved_symbol


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result else None


def _signal_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    number = _number(value)
    if number is not None:
        return number > 0
    return str(value or '').strip().lower() in {'true', 'yes', 'long', 'short'}


def _side_value(value: Any) -> TechnicalSide:
    normalized = str(value or '').strip().upper()
    if normalized in {'LONG', 'BULLISH', 'BUY'}:
        return 'LONG'
    if normalized in {'SHORT', 'BEARISH', 'SELL'}:
        return 'SHORT'
    return 'NONE'


def _row_datetime(row: dict[str, Any]) -> datetime | None:
    value = row.get('date')
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    elif (number := _number(value)) is not None:
        if number > 10_000_000_000:
            number /= 1000.0
        parsed = datetime.fromtimestamp(number, tz=timezone.utc)
    else:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _strategy_side(row: dict[str, Any]) -> TechnicalSide:
    long_signal = _signal_flag(row.get('enter_long'))
    short_signal = _signal_flag(row.get('enter_short'))
    if long_signal and not short_signal:
        return 'LONG'
    if short_signal and not long_signal:
        return 'SHORT'
    return 'NONE'


def _signal_class(row: dict[str, Any]) -> str:
    explicit = str(row.get('raeved_signal_class') or '').strip().lower()
    if explicit and explicit != 'none':
        return explicit
    tag = str(row.get('enter_tag') or '').strip().lower()
    if 'trend_continuation' in tag:
        return 'trend_continuation'
    if 'breakout' in tag:
        return 'breakout'
    return 'unknown' if _strategy_side(row) != 'NONE' else 'none'


def _trend_votes(row: dict[str, Any]) -> tuple[TechnicalSide, list[str]]:
    explicit = _side_value(row.get('raeved_trend_side'))
    if explicit != 'NONE':
        return explicit, ['strategy:raeved_trend_side']

    bullish: list[str] = []
    bearish: list[str] = []

    ema_fast = _number(row.get('ema_fast'))
    ema_slow = _number(row.get('ema_slow'))
    if ema_fast is not None and ema_slow is not None:
        (bullish if ema_fast > ema_slow else bearish if ema_fast < ema_slow else []).append('ema')

    macd = _number(row.get('macd'))
    macd_signal = _number(row.get('macdsignal'))
    if macd_signal is None:
        macd_signal = _number(row.get('macd_signal'))
    if macd is not None and macd_signal is not None:
        (bullish if macd > macd_signal else bearish if macd < macd_signal else []).append('macd')

    rsi = _number(row.get('rsi'))
    if rsi is not None:
        if rsi >= 55:
            bullish.append('rsi')
        elif rsi <= 45:
            bearish.append('rsi')

    if len(bullish) >= 2 and len(bullish) > len(bearish):
        return 'LONG', bullish
    if len(bearish) >= 2 and len(bearish) > len(bullish):
        return 'SHORT', bearish
    return 'NONE', bullish + bearish


def _technical_strength(row: dict[str, Any], strategy_side: TechnicalSide, trend_side: TechnicalSide) -> float | None:
    explicit = _number(row.get('raeved_technical_strength'))
    if explicit is not None:
        return max(0.0, min(100.0, explicit))
    if strategy_side != 'NONE' and strategy_side == trend_side:
        return 85.0
    if strategy_side != 'NONE':
        return 75.0
    if trend_side != 'NONE':
        return 60.0
    return None


def _protective_stop(side: TechnicalSide, entry: float, distance: float) -> float:
    return entry - distance if side == 'LONG' else entry + distance


def assess_frame(
    frame: FreqtradePairFrame,
    *,
    requested_side: TechnicalSide = 'NONE',
    planned_entry_price: float | None = None,
    planned_stop_loss: float | None = None,
    minimum_stop_atr_multiple: float = 1.0,
) -> FreqtradeTechnicalAssessment:
    row = frame.latest or {}
    try:
        symbol = to_raeved_symbol(frame.pair)
    except ValueError:
        symbol = ''

    if not row:
        return FreqtradeTechnicalAssessment(
            pair=frame.pair,
            symbol=symbol,
            requested_side=requested_side,
            alignment='unavailable',
            strategy=frame.strategy,
            timeframe=frame.timeframe,
            reason='Freqtrade returned no analyzed candle for this pair/timeframe.',
        )

    strategy_side = _strategy_side(row)
    signal_class = _signal_class(row)
    trend_side, trend_votes = _trend_votes(row)
    strength = _technical_strength(row, strategy_side, trend_side)
    close = _number(row.get('close'))
    candle_at = _row_datetime(row)

    proposed_entry = _number(row.get('raeved_entry_price'))
    proposed_stop = _number(row.get('raeved_stop_price'))
    adjustment_reasons: list[str] = []

    if requested_side in {'LONG', 'SHORT'} and planned_entry_price and planned_stop_loss:
        atr = _number(row.get('atr'))
        if atr is not None and atr > 0:
            minimum_distance = atr * max(0.0, float(minimum_stop_atr_multiple))
            current_distance = abs(float(planned_entry_price) - float(planned_stop_loss))
            if current_distance + 1e-12 < minimum_distance:
                proposed_stop = _protective_stop(requested_side, float(planned_entry_price), minimum_distance)
                adjustment_reasons.append(
                    f'Raeved stop distance {current_distance:.6g} is below '
                    f'{minimum_stop_atr_multiple:.2f} ATR ({minimum_distance:.6g}).'
                )

    if proposed_entry is not None and planned_entry_price is not None and abs(proposed_entry - planned_entry_price) > 1e-12:
        adjustment_reasons.append('Strategy exposed a different preferred entry through raeved_entry_price.')
    if proposed_stop is not None and planned_stop_loss is not None and abs(proposed_stop - planned_stop_loss) > 1e-12:
        if not any('stop distance' in reason for reason in adjustment_reasons):
            adjustment_reasons.append('Strategy exposed a different protective stop through raeved_stop_price.')

    if requested_side == 'NONE':
        alignment = 'confirm' if strategy_side != 'NONE' else 'neutral'
        reason = (
            f'Freqtrade generated an active {signal_class} {strategy_side} entry signal.'
            if strategy_side != 'NONE'
            else 'No active Freqtrade entry signal on the latest analyzed candle.'
        )
    elif strategy_side != 'NONE' and strategy_side != requested_side:
        alignment = 'conflict'
        reason = f'Freqtrade active {signal_class} entry signal is {strategy_side}, opposite Raeved {requested_side}.'
    elif strategy_side == requested_side:
        if adjustment_reasons:
            alignment = 'adjust'
            reason = 'Freqtrade agrees with the Raeved side but proposes execution-geometry changes. ' + ' '.join(adjustment_reasons)
        else:
            alignment = 'confirm'
            reason = f'Freqtrade has an active {signal_class} {requested_side} entry signal aligned with Raeved.'
    elif trend_side != 'NONE' and trend_side != requested_side:
        alignment = 'conflict' if strength is not None and strength >= 70 else 'neutral'
        reason = (
            f'Freqtrade has no active entry but analyzed trend leans {trend_side}; '
            f'technical strength={strength if strength is not None else "n/a"}.'
        )
    elif trend_side == requested_side:
        if adjustment_reasons:
            alignment = 'adjust'
            reason = 'Freqtrade trend agrees with Raeved and proposes execution-geometry changes. ' + ' '.join(adjustment_reasons)
        else:
            alignment = 'confirm'
            reason = f'Freqtrade has no active entry, but analyzed trend aligns {requested_side}.'
    else:
        alignment = 'neutral'
        reason = 'Freqtrade has no active entry signal or strong opposing trend on the latest analyzed candle.'

    indicator_keys = [
        'rsi', 'macd', 'macdsignal', 'macd_signal', 'atr', 'atr_pct',
        'ema_fast', 'ema_slow', 'ema_fast_slope_pct', 'ema_distance_atr',
        'volume', 'volume_mean_20', 'volume_ratio_20',
        'breakout_high_20', 'breakout_low_20',
        'raeved_long_strength', 'raeved_short_strength', 'raeved_technical_strength',
    ]
    # Freqtrade's @informative decorator merges only completed higher-timeframe
    # candles into the 5m dataframe and suffixes their columns. Preserve those
    # fields verbatim so Phase-6 research never recomputes them outside Freqtrade.
    for timeframe in ('15m', '1h'):
        indicator_keys.extend([
            f'rsi_{timeframe}', f'macd_{timeframe}', f'macdsignal_{timeframe}',
            f'atr_{timeframe}', f'atr_pct_{timeframe}',
            f'ema_fast_{timeframe}', f'ema_slow_{timeframe}',
            f'ema_fast_slope_pct_{timeframe}', f'ema_distance_atr_{timeframe}',
            f'volume_{timeframe}', f'volume_mean_20_{timeframe}', f'volume_ratio_20_{timeframe}',
            f'raeved_context_side_{timeframe}',
        ])
    indicators = {key: row.get(key) for key in indicator_keys if key in row}
    indicators['signal_class'] = signal_class
    indicators['enter_tag'] = row.get('enter_tag')
    if trend_votes:
        indicators['trend_votes'] = trend_votes

    return FreqtradeTechnicalAssessment(
        pair=frame.pair,
        symbol=symbol,
        requested_side=requested_side,
        strategy_signal_side=strategy_side,
        trend_side=trend_side,
        signal_class=signal_class,
        alignment=alignment,
        technical_strength=strength,
        close_price=close,
        candle_at=candle_at,
        strategy=frame.strategy,
        timeframe=frame.timeframe,
        proposed_entry_price=proposed_entry,
        proposed_stop_loss=proposed_stop,
        indicators=indicators,
        reason=reason,
    )
