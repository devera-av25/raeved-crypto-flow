from datetime import datetime, timedelta, timezone

from .derived_plan import RaevedDerivedPlan, source_plan_completeness


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _atr_1m(bars: list[dict], as_of: datetime | None, period: int = 14) -> float | None:
    cutoff = _utc(as_of)
    usable: list[dict] = []
    for bar in bars:
        close_time = bar.get('close_time')
        if not isinstance(close_time, datetime):
            continue
        close_time = _utc(close_time)
        if cutoff is not None and close_time is not None and close_time > cutoff:
            continue
        try:
            high = float(bar.get('high'))
            low = float(bar.get('low'))
            close = float(bar.get('close'))
        except (TypeError, ValueError):
            continue
        if min(high, low, close) <= 0:
            continue
        usable.append({'close_time': close_time, 'high': high, 'low': low, 'close': close})

    usable.sort(key=lambda item: item['close_time'])
    if not usable:
        return None

    true_ranges: list[float] = []
    previous_close: float | None = None
    for bar in usable:
        high = bar['high']
        low = bar['low']
        if previous_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - previous_close), abs(low - previous_close))
        if tr > 0:
            true_ranges.append(tr)
        previous_close = bar['close']

    if not true_ranges:
        return None
    sample = true_ranges[-max(1, int(period)):]
    return sum(sample) / len(sample)


def _recent_structure_distance(
    side: str,
    current_price: float,
    bars: list[dict],
    now: datetime,
    lookback_minutes: int = 5,
) -> float | None:
    cutoff = now - timedelta(minutes=max(1, int(lookback_minutes)))
    highs: list[float] = []
    lows: list[float] = []
    for bar in bars:
        close_time = bar.get('close_time')
        if not isinstance(close_time, datetime):
            continue
        close_time = _utc(close_time)
        if close_time is None or close_time < cutoff or close_time > now:
            continue
        try:
            high = float(bar.get('high'))
            low = float(bar.get('low'))
        except (TypeError, ValueError):
            continue
        if high > 0:
            highs.append(high)
        if low > 0:
            lows.append(low)

    if side == 'LONG' and lows:
        distance = current_price - min(lows)
        return distance if distance > 0 else None
    if side == 'SHORT' and highs:
        distance = max(highs) - current_price
        return distance if distance > 0 else None
    return None


def derive_adaptive_plan(
    *,
    side: str,
    current_price: float,
    now: datetime | None,
    bars: list[dict] | None,
    source_entry_low: float | None,
    source_entry_high: float | None,
    source_entry_kind: str,
    source_targets: list[float] | None,
    source_stop_loss: float | None,
    atr_period: int = 14,
    atr_stop_multiple: float = 1.5,
    minimum_stop_pct: float = 0.0075,
    structure_lookback_minutes: int = 5,
    max_structure_multiple: float = 2.5,
) -> RaevedDerivedPlan | None:
    """Build Raeved's live pre-entry plan from Binance market state.

    The Threads plan remains frozen source context. While the candidate is unfilled,
    Raeved may move its own entry/TP/SL with current Binance price and volatility.
    Once execution is authorized, ``build_execution_plan`` freezes a final plan at
    the actual simulated fill.
    """

    side = str(side or '').upper()
    if side not in {'LONG', 'SHORT'} or current_price is None or float(current_price) <= 0:
        return None

    current = float(current_price)
    now_dt = _utc(now or datetime.now(timezone.utc))
    all_bars = list(bars or [])
    atr = _atr_1m(all_bars, now_dt, period=atr_period)

    floor_distance = current * max(0.0001, float(minimum_stop_pct))
    atr_distance = (atr * max(0.1, float(atr_stop_multiple))) if atr else 0.0
    base_distance = max(floor_distance, atr_distance)

    structure_distance = _recent_structure_distance(
        side,
        current,
        all_bars,
        now_dt,
        lookback_minutes=structure_lookback_minutes,
    )
    if structure_distance is not None:
        buffer = (atr * 0.25) if atr else (current * 0.001)
        structure_with_buffer = structure_distance + buffer
        capped_structure = min(structure_with_buffer, base_distance * max(1.0, float(max_structure_multiple)))
        risk_distance = max(base_distance, capped_structure)
    else:
        risk_distance = base_distance

    direction = 1.0 if side == 'LONG' else -1.0
    stop = current - direction * risk_distance
    targets = [current + direction * risk_distance * multiple for multiple in (1.0, 2.0, 3.0)]

    completeness = source_plan_completeness(
        entry_low=source_entry_low,
        entry_high=source_entry_high,
        entry_kind=source_entry_kind,
        targets=source_targets,
        stop_loss=source_stop_loss,
    )

    return RaevedDerivedPlan(
        entry_price=round(current, 12),
        entry_low=round(current, 12),
        entry_high=round(current, 12),
        targets=[round(value, 12) for value in targets],
        stop_loss=round(stop, 12),
        entry_origin='adaptive_market',
        targets_origin='adaptive_rr_1_2_3',
        stop_origin='adaptive_atr_structure',
        atr_1m=round(atr, 12) if atr is not None else None,
        risk_distance=round(risk_distance, 12),
        risk_distance_pct=round((risk_distance / current) * 100.0, 6),
        source_completeness_pct=completeness,
        plan_created_at=now_dt.isoformat() if now_dt else None,
    )
