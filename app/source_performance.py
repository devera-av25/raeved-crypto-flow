from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any


@dataclass(frozen=True)
class SourcePreDetectionPerformance:
    """What the source-authored setup did before Raeved could act on it."""

    status: str
    label: str
    post_price: float | None
    seen_price: float | None
    directional_return_pct: float | None
    best_directional_move_pct: float | None
    worst_directional_move_pct: float | None
    high_between: float | None
    low_between: float | None
    entry_touched: bool | None
    tp_hit_count: int
    targets_total: int
    stop_loss_touched: bool
    sequence_uncertain: bool
    first_event: str | None

    def model_dump(self) -> dict[str, Any]:
        return asdict(self)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _pct(current: float | None, reference: float | None) -> float | None:
    if current is None or reference is None or current <= 0 or reference <= 0:
        return None
    return ((current / reference) - 1.0) * 100.0


def evaluate_source_pre_detection(
    *,
    side: str,
    post_created_at: datetime,
    seen_at: datetime,
    post_price: float | None,
    seen_price: float | None,
    entry_low: float | None,
    entry_high: float | None,
    entry_kind: str,
    targets: list[float] | None,
    stop_loss: float | None,
    bars: list[dict] | None,
) -> SourcePreDetectionPerformance:
    """Reconstruct the source setup path from Threads post time to Raeved seen time.

    One-minute bars are used conservatively. The minute containing the Threads
    timestamp is skipped because its OHLC may include movement that occurred before
    the post. If TP and SL are first observed in the same later one-minute bar, the
    ordering is marked uncertain instead of invented.
    """

    side = str(side or '').upper()
    post_time = _utc(post_created_at)
    seen_time = _utc(seen_at)
    direction = 1.0 if side == 'LONG' else -1.0

    clean_targets = sorted(
        {float(value) for value in (targets or []) if value is not None and float(value) > 0},
        reverse=(side == 'SHORT'),
    )
    stop = float(stop_loss) if stop_loss is not None and float(stop_loss) > 0 else None

    low = float(entry_low) if entry_low is not None and float(entry_low) > 0 else None
    high = float(entry_high) if entry_high is not None and float(entry_high) > 0 else None
    if low is None and high is not None:
        low = high
    if high is None and low is not None:
        high = low
    if low is not None and high is not None:
        low, high = min(low, high), max(low, high)

    usable: list[dict] = []
    for bar in list(bars or []):
        open_time = bar.get('open_time')
        close_time = bar.get('close_time')
        if not isinstance(open_time, datetime):
            continue
        open_time = _utc(open_time)
        close_time = _utc(close_time) if isinstance(close_time, datetime) else open_time
        minute_start = open_time.replace(second=0, microsecond=0)
        minute_end = minute_start + timedelta(minutes=1)
        if minute_start <= post_time < minute_end:
            continue
        if open_time <= post_time or open_time > seen_time or close_time > seen_time:
            continue
        try:
            bar_high = float(bar.get('high'))
            bar_low = float(bar.get('low'))
        except (TypeError, ValueError):
            continue
        if min(bar_high, bar_low) <= 0:
            continue
        usable.append({'open_time': open_time, 'high': bar_high, 'low': bar_low})

    usable.sort(key=lambda item: item['open_time'])
    highs = [float(value) for value in (post_price, seen_price) if value is not None and float(value) > 0]
    lows = list(highs)
    highs.extend(bar['high'] for bar in usable)
    lows.extend(bar['low'] for bar in usable)
    high_between = max(highs) if highs else None
    low_between = min(lows) if lows else None

    directional_return = _pct(seen_price, post_price)
    if directional_return is not None:
        directional_return *= direction

    best = worst = None
    if post_price is not None and post_price > 0 and high_between is not None and low_between is not None:
        if side == 'LONG':
            best = _pct(high_between, post_price)
            worst = _pct(low_between, post_price)
        elif side == 'SHORT':
            raw_best = _pct(low_between, post_price)
            raw_worst = _pct(high_between, post_price)
            best = -raw_best if raw_best is not None else None
            worst = -raw_worst if raw_worst is not None else None

    entry_touched: bool | None
    if entry_kind == 'market_now':
        entry_touched = True
    elif low is not None and high is not None and low_between is not None and high_between is not None:
        entry_touched = low_between <= high and high_between >= low
    else:
        entry_touched = None

    def target_hit(target: float, bar_high: float, bar_low: float) -> bool:
        return bar_high >= target if side == 'LONG' else bar_low <= target

    def stop_hit(bar_high: float, bar_low: float) -> bool:
        if stop is None:
            return False
        return bar_low <= stop if side == 'LONG' else bar_high >= stop

    hit_targets: set[float] = set()
    first_event: str | None = None
    sequence_uncertain = False
    stop_touched = False

    for bar in usable:
        newly_hit = [target for target in clean_targets if target not in hit_targets and target_hit(target, bar['high'], bar['low'])]
        hit_stop = stop_hit(bar['high'], bar['low'])
        if first_event is None:
            if newly_hit and hit_stop:
                first_event = 'TP_AND_SL_SAME_BAR'
                sequence_uncertain = True
            elif newly_hit:
                first_event = 'TP'
            elif hit_stop:
                first_event = 'SL'
        if newly_hit and hit_stop:
            sequence_uncertain = True
        hit_targets.update(newly_hit)
        stop_touched = stop_touched or hit_stop

    if seen_price is not None and seen_price > 0:
        for target in clean_targets:
            if (side == 'LONG' and seen_price >= target) or (side == 'SHORT' and seen_price <= target):
                hit_targets.add(target)
        if stop is not None and ((side == 'LONG' and seen_price <= stop) or (side == 'SHORT' and seen_price >= stop)):
            stop_touched = True

    tp_hit_count = len(hit_targets)
    has_source_levels = bool(
        entry_kind == 'market_now'
        or low is not None
        or high is not None
        or clean_targets
        or stop is not None
    )

    if not has_source_levels:
        status = 'directional_only'
        label = 'DIRECTIONAL CALL · NO SOURCE LEVELS'
    elif stop_touched and sequence_uncertain:
        status = 'sequence_uncertain'
        label = 'TP / SL SEQUENCE UNCERTAIN'
    elif stop_touched:
        status = 'invalidated'
        label = 'SOURCE INVALIDATED BEFORE SEEN'
    elif clean_targets and tp_hit_count == len(clean_targets):
        status = 'completed'
        label = 'SOURCE TARGETS COMPLETE BEFORE SEEN'
    elif tp_hit_count > 0:
        status = 'partial_profit'
        label = f'SOURCE TP{tp_hit_count} HIT BEFORE SEEN'
    elif entry_touched is True:
        status = 'active'
        label = 'SOURCE SETUP ACTIVE AT SEEN'
    else:
        status = 'untouched'
        label = 'SOURCE PLAN NOT YET TRIGGERED'

    return SourcePreDetectionPerformance(
        status=status,
        label=label,
        post_price=round(float(post_price), 12) if post_price is not None else None,
        seen_price=round(float(seen_price), 12) if seen_price is not None else None,
        directional_return_pct=round(directional_return, 6) if directional_return is not None else None,
        best_directional_move_pct=round(best, 6) if best is not None else None,
        worst_directional_move_pct=round(worst, 6) if worst is not None else None,
        high_between=round(high_between, 12) if high_between is not None else None,
        low_between=round(low_between, 12) if low_between is not None else None,
        entry_touched=entry_touched,
        tp_hit_count=tp_hit_count,
        targets_total=len(clean_targets),
        stop_loss_touched=stop_touched,
        sequence_uncertain=sequence_uncertain,
        first_event=first_event,
    )
