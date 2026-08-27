from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class RaevedDerivedPlan:
    """Deterministic execution/research plan used when the source is incomplete.

    Source-authored values are never overwritten. Missing entry/TP/SL values are
    filled from the Binance detection baseline and pre-detection 1m volatility so
    Raeved always has a stable reference for ongoing paper-research calculations.
    """

    entry_price: float
    entry_low: float
    entry_high: float
    targets: list[float]
    stop_loss: float
    entry_origin: str
    targets_origin: str
    stop_origin: str
    atr_1m: float | None
    risk_distance: float
    risk_distance_pct: float
    source_completeness_pct: float

    def model_dump(self) -> dict[str, Any]:
        return asdict(self)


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


def _valid_source_targets(side: str, targets: list[float], entry: float) -> list[float]:
    cleaned = sorted({float(value) for value in targets if value is not None and float(value) > 0})
    if side == 'LONG':
        return [value for value in cleaned if value > entry]
    return sorted([value for value in cleaned if value < entry], reverse=True)


def source_plan_completeness(
    *,
    entry_low: float | None,
    entry_high: float | None,
    entry_kind: str,
    targets: list[float] | None,
    stop_loss: float | None,
) -> float:
    has_entry = entry_kind == 'market_now' or any(
        value is not None and float(value) > 0 for value in (entry_low, entry_high)
    )
    has_targets = any(value is not None and float(value) > 0 for value in (targets or []))
    has_stop = stop_loss is not None and float(stop_loss) > 0
    return round((sum((has_entry, has_targets, has_stop)) / 3.0) * 100.0, 1)


def derive_raeved_plan(
    *,
    side: str,
    baseline_price: float,
    baseline_at: datetime | None,
    bars: list[dict] | None,
    entry_low: float | None,
    entry_high: float | None,
    entry_kind: str,
    targets: list[float] | None,
    stop_loss: float | None,
    atr_period: int = 14,
    atr_stop_multiple: float = 1.5,
    minimum_stop_pct: float = 0.0075,
) -> RaevedDerivedPlan | None:
    """Fill missing entry/TP/SL without another LLM call.

    - Missing entry -> Raeved's Binance detection baseline. This is the price the
      system could actually have observed, never a backdated source-time fill.
    - Missing SL -> 1.5x recent 1m ATR with a 0.75% floor.
    - Missing targets -> 1R/2R/3R from the effective stop distance.

    The volatility sample is restricted to bars closed by ``baseline_at`` so
    generated levels do not drift every dashboard refresh and do not use future
    movement to move the goalposts.
    """

    side = str(side or '').upper()
    if side not in {'LONG', 'SHORT'} or baseline_price is None or float(baseline_price) <= 0:
        return None
    baseline = float(baseline_price)

    low = float(entry_low) if entry_low is not None and float(entry_low) > 0 else None
    high = float(entry_high) if entry_high is not None and float(entry_high) > 0 else None
    if low is None and high is not None:
        low = high
    if high is None and low is not None:
        high = low

    if low is not None and high is not None:
        low, high = min(low, high), max(low, high)
        entry_price = (low + high) / 2.0
        entry_origin = 'source'
    else:
        # market_now and entirely missing entries both use the detection price for
        # Raeved execution research; source-time price remains separately visible.
        low = high = entry_price = baseline
        entry_origin = 'detection_baseline'

    completeness = source_plan_completeness(
        entry_low=entry_low,
        entry_high=entry_high,
        entry_kind=entry_kind,
        targets=targets,
        stop_loss=stop_loss,
    )

    atr = _atr_1m(list(bars or []), baseline_at, period=atr_period)
    volatility_distance = (atr * max(0.1, float(atr_stop_multiple))) if atr else 0.0
    floor_distance = entry_price * max(0.0001, float(minimum_stop_pct))
    derived_risk_distance = max(volatility_distance, floor_distance)

    source_stop = float(stop_loss) if stop_loss is not None and float(stop_loss) > 0 else None
    stop_is_valid = (
        source_stop is not None
        and ((side == 'LONG' and source_stop < entry_price) or (side == 'SHORT' and source_stop > entry_price))
    )
    if stop_is_valid:
        effective_stop = source_stop
        risk_distance = abs(entry_price - effective_stop)
        stop_origin = 'source'
    else:
        risk_distance = derived_risk_distance
        effective_stop = entry_price - risk_distance if side == 'LONG' else entry_price + risk_distance
        stop_origin = 'derived_atr'

    valid_targets = _valid_source_targets(side, list(targets or []), entry_price)
    if valid_targets:
        effective_targets = valid_targets
        targets_origin = 'source'
    else:
        sign = 1.0 if side == 'LONG' else -1.0
        effective_targets = [entry_price + sign * risk_distance * multiple for multiple in (1.0, 2.0, 3.0)]
        targets_origin = 'derived_rr_1_2_3'

    return RaevedDerivedPlan(
        entry_price=round(entry_price, 12),
        entry_low=round(low, 12),
        entry_high=round(high, 12),
        targets=[round(value, 12) for value in effective_targets],
        stop_loss=round(effective_stop, 12),
        entry_origin=entry_origin,
        targets_origin=targets_origin,
        stop_origin=stop_origin,
        atr_1m=round(atr, 12) if atr is not None else None,
        risk_distance=round(risk_distance, 12),
        risk_distance_pct=round((risk_distance / entry_price) * 100.0, 6),
        source_completeness_pct=completeness,
    )
