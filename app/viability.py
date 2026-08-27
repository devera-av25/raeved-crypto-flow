from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any


NEW_SETUP_TYPES = {'new_trade_setup', 'trade_signal'}
LIFECYCLE_TYPES = {
    'trade_update',
    'take_profit_update',
    'stop_loss_update',
    'position_closed',
    'invalidation',
}


@dataclass(frozen=True)
class SignalViability:
    status: str
    label: str
    execution_ok: bool
    viability_score: float
    reason: str
    current_price: float | None
    entry_reference_price: float | None
    entry_relation: str
    entry_move_pct: float | None
    directional_move_pct: float | None
    best_directional_move_pct: float | None
    worst_directional_move_pct: float | None
    high_since_post: float | None
    low_since_post: float | None
    tp_hit_count: int
    targets_total: int
    next_target: float | None
    next_target_distance_pct: float | None
    tp1_progress_pct: float | None
    stop_loss_touched: bool
    momentum_1m_pct: float | None
    momentum_5m_pct: float | None
    momentum_15m_pct: float | None
    momentum_state: str
    post_age_seconds: float
    history_truncated: bool = False

    def model_dump(self) -> dict[str, Any]:
        return asdict(self)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _pct_change(current: float, reference: float) -> float | None:
    if current <= 0 or reference <= 0:
        return None
    return ((current / reference) - 1.0) * 100.0


def _round(value: float | None) -> float | None:
    return round(float(value), 6) if value is not None else None


def _price_at_or_before(bars: list[dict], at: datetime) -> float | None:
    target = _utc(at)
    candidates: list[tuple[datetime, float]] = []
    for bar in bars:
        open_time = bar.get('open_time')
        close_time = bar.get('close_time')
        try:
            open_dt = _utc(open_time) if isinstance(open_time, datetime) else None
            close_dt = _utc(close_time) if isinstance(close_time, datetime) else None
            open_price = float(bar.get('open'))
            close_price = float(bar.get('close'))
        except (TypeError, ValueError):
            continue
        if close_dt and close_dt <= target and close_price > 0:
            candidates.append((close_dt, close_price))
        elif open_dt and open_dt <= target and open_price > 0:
            candidates.append((open_dt, open_price))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def _directional_momentum(
    side: str,
    current_price: float,
    bars: list[dict],
    now: datetime,
    minutes: int,
) -> float | None:
    reference = _price_at_or_before(bars, now - timedelta(minutes=minutes))
    raw = _pct_change(current_price, reference) if reference else None
    if raw is None:
        return None
    multiplier = 1.0 if side == 'LONG' else -1.0
    return raw * multiplier


def _momentum_state(m1: float | None, m5: float | None, m15: float | None) -> str:
    available = [value for value in (m1, m5, m15) if value is not None]
    if not available:
        return 'unknown'

    # Detect a genuine short-term turn before allowing an older 15m move to
    # dominate the label. This is important for the "better price" question:
    # LONG below entry can be recovering, and SHORT above entry can likewise be
    # turning back down, even while the longer window is still adverse.
    short_supportive = m1 is not None and m5 is not None and m1 > 0.05 and m5 > 0.05
    short_opposing = m1 is not None and m5 is not None and m1 < -0.05 and m5 < -0.05
    if short_supportive and m15 is not None and m15 < -0.20:
        return 'recovering'
    if short_opposing and m15 is not None and m15 > 0.20:
        return 'weakening'

    # Five- and fifteen-minute movement carry more weight than one minute noise.
    weighted = 0.0
    weight = 0.0
    for value, w in ((m1, 1.0), (m5, 2.0), (m15, 2.5)):
        if value is None:
            continue
        weighted += value * w
        weight += w
    score = weighted / weight if weight else 0.0

    if score >= 0.20:
        return 'supportive'
    if score <= -0.20:
        return 'opposing'
    if short_supportive:
        return 'recovering'
    if short_opposing:
        return 'weakening'
    return 'mixed'


def _path_extremes(
    post_created_at: datetime,
    source_time_price: float | None,
    bars: list[dict],
    current_price: float,
) -> tuple[float, float]:
    post_time = _utc(post_created_at)
    highs: list[float] = [current_price]
    lows: list[float] = [current_price]
    if source_time_price and source_time_price > 0:
        highs.append(float(source_time_price))
        lows.append(float(source_time_price))

    for bar in bars:
        open_time = bar.get('open_time')
        if not isinstance(open_time, datetime):
            continue
        open_time = _utc(open_time)
        minute_start = open_time.replace(second=0, microsecond=0)
        minute_end = minute_start + timedelta(minutes=1)
        # The minute containing the Threads timestamp may include a high/low
        # that happened before the post. Ignore that bar's extremes rather than
        # falsely claiming a TP/SL was touched after the signal.
        if minute_start <= post_time < minute_end:
            continue
        if open_time <= post_time:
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

    return max(highs), min(lows)


def evaluate_signal_viability(
    *,
    side: str,
    event_type: str,
    current_price: float | None,
    post_created_at: datetime,
    entry_low: float | None,
    entry_high: float | None,
    entry_kind: str,
    source_time_price: float | None,
    targets: list[float] | None,
    stop_loss: float | None,
    bars: list[dict] | None,
    max_chase_pct: float,
    no_entry_max_age_seconds: int,
    now: datetime | None = None,
    history_truncated: bool = False,
) -> SignalViability:
    """Evaluate whether an already-published futures signal is useful *now*.

    This is deliberately deterministic. The LLM interprets the source post;
    Binance prices determine what happened afterward. Positive directional
    movement always means the market moved with the signal (LONG up / SHORT
    down), while negative movement means it moved against the signal.
    """

    now = _utc(now or datetime.now(timezone.utc))
    post_time = _utc(post_created_at)
    age_seconds = max(0.0, (now - post_time).total_seconds())
    side = str(side or '').upper()
    event_type = str(event_type or 'other')
    targets = [float(value) for value in (targets or []) if value is not None and float(value) > 0]
    bars = list(bars or [])

    if side not in {'LONG', 'SHORT'} or current_price is None or float(current_price) <= 0:
        return SignalViability(
            status='unavailable', label='NO MARKET CONTEXT', execution_ok=False,
            viability_score=0.0, reason='No valid side/current Binance price is available.',
            current_price=float(current_price) if current_price else None,
            entry_reference_price=None, entry_relation='unknown', entry_move_pct=None,
            directional_move_pct=None, best_directional_move_pct=None,
            worst_directional_move_pct=None, high_since_post=None, low_since_post=None,
            tp_hit_count=0, targets_total=len(targets), next_target=None,
            next_target_distance_pct=None, tp1_progress_pct=None,
            stop_loss_touched=False, momentum_1m_pct=None, momentum_5m_pct=None,
            momentum_15m_pct=None, momentum_state='unknown',
            post_age_seconds=round(age_seconds, 3), history_truncated=history_truncated,
        )

    current_price = float(current_price)
    multiplier = 1.0 if side == 'LONG' else -1.0

    low = float(entry_low) if entry_low is not None and float(entry_low) > 0 else None
    high = float(entry_high) if entry_high is not None and float(entry_high) > 0 else None
    if low is None and high is not None:
        low = high
    if high is None and low is not None:
        high = low
    if low is not None and high is not None:
        low, high = min(low, high), max(low, high)

    if entry_kind == 'market_now' and source_time_price and source_time_price > 0:
        low = high = float(source_time_price)

    entry_reference = None
    entry_relation = 'no_entry'
    raw_entry_move = None
    directional_move = None
    if low is not None and high is not None:
        entry_reference = (low + high) / 2.0
        if low <= current_price <= high:
            entry_relation = 'in_entry_zone'
            raw_entry_move = 0.0
            directional_move = 0.0
        elif current_price > high:
            entry_relation = 'above_entry'
            raw_entry_move = _pct_change(current_price, high)
            directional_move = raw_entry_move * multiplier if raw_entry_move is not None else None
            entry_reference = high
        else:
            entry_relation = 'below_entry'
            raw_entry_move = _pct_change(current_price, low)
            directional_move = raw_entry_move * multiplier if raw_entry_move is not None else None
            entry_reference = low

    high_since, low_since = _path_extremes(post_time, source_time_price, bars, current_price)

    best_directional = None
    worst_directional = None
    if entry_reference and entry_reference > 0:
        if side == 'LONG':
            best_directional = _pct_change(high_since, entry_reference)
            worst_directional = _pct_change(low_since, entry_reference)
        else:
            best_raw = _pct_change(low_since, entry_reference)
            worst_raw = _pct_change(high_since, entry_reference)
            best_directional = -best_raw if best_raw is not None else None
            worst_directional = -worst_raw if worst_raw is not None else None

    stop_touched = False
    if stop_loss is not None and float(stop_loss) > 0:
        stop = float(stop_loss)
        stop_touched = low_since <= stop if side == 'LONG' else high_since >= stop

    valid_targets = sorted(set(targets), reverse=(side == 'SHORT'))
    if side == 'LONG':
        hit_targets = [target for target in valid_targets if high_since >= target]
    else:
        hit_targets = [target for target in valid_targets if low_since <= target]
    tp_hit_count = len(hit_targets)
    next_target = valid_targets[tp_hit_count] if tp_hit_count < len(valid_targets) else None

    next_target_distance = None
    if next_target and current_price > 0:
        raw = _pct_change(next_target, current_price)
        next_target_distance = raw if side == 'LONG' else (-raw if raw is not None else None)

    tp1_progress = None
    if valid_targets and entry_reference and entry_reference > 0:
        target = valid_targets[0]
        if side == 'LONG' and target > entry_reference:
            tp1_progress = ((current_price - entry_reference) / (target - entry_reference)) * 100.0
        elif side == 'SHORT' and target < entry_reference:
            tp1_progress = ((entry_reference - current_price) / (entry_reference - target)) * 100.0

    m1 = _directional_momentum(side, current_price, bars, now, 1)
    m5 = _directional_momentum(side, current_price, bars, now, 5)
    m15 = _directional_momentum(side, current_price, bars, now, 15)
    momentum = _momentum_state(m1, m5, m15)

    max_chase_pct = max(0.0, float(max_chase_pct))

    status = 'watch'
    label = 'WATCH'
    execution_ok = False
    score = 50.0
    reason = 'Insufficient evidence to classify current viability.'

    if event_type in LIFECYCLE_TYPES:
        status = 'update_only'
        label = 'UPDATE ONLY'
        score = 0.0
        reason = f'{event_type.replace("_", " ")} is lifecycle context, not a new entry.'
    elif event_type not in NEW_SETUP_TYPES:
        status = 'research_only'
        label = 'RESEARCH ONLY'
        score = 20.0
        reason = f'{event_type.replace("_", " ")} is not classified as a new trade setup.'
    elif stop_touched:
        status = 'invalidated'
        label = 'INVALIDATED · SL TOUCHED'
        score = 0.0
        reason = 'The Binance path since the post crossed the source stop-loss level.'
    elif valid_targets and tp_hit_count == len(valid_targets):
        status = 'targets_complete'
        label = 'TOO LATE · TARGETS COMPLETE'
        score = 5.0
        reason = 'All source targets were already reached after the signal.'
    elif tp_hit_count > 0:
        status = 'target_hit'
        label = f'LATE · TP{tp_hit_count} HIT'
        score = max(10.0, 45.0 - (tp_hit_count - 1) * 10.0)
        reason = 'At least one source take-profit target was already reached; a new entry would not reproduce the original opportunity.'
    elif entry_kind == 'market_now' and age_seconds > max(0, int(no_entry_max_age_seconds)):
        status = 'stale_market_call'
        label = 'STALE · MARKET-NOW CALL'
        score = 10.0
        reason = 'The source instructed entry at market/now, but Raeved discovered the post outside the allowed freshness window.'
    elif entry_reference is None:
        fresh = age_seconds <= max(0, int(no_entry_max_age_seconds))
        if fresh and entry_kind == 'market_now':
            status = 'fresh_market_call'
            label = 'FRESH MARKET CALL'
            execution_ok = momentum != 'opposing'
            score = 75.0 if execution_ok else 45.0
            reason = 'The source called for immediate market entry and the post is still fresh.'
        else:
            status = 'no_entry_reference'
            label = 'NO ENTRY REFERENCE'
            score = 25.0
            reason = 'No grounded source entry is available for a reliable current-entry comparison.'
    elif directional_move is not None and directional_move > max_chase_pct:
        status = 'too_late'
        label = 'TOO LATE · EXTENDED'
        score = max(5.0, 40.0 - (directional_move - max_chase_pct) * 5.0)
        reason = f'Price has already moved {directional_move:.2f}% in the signal direction beyond the configured chase tolerance.'
    elif entry_relation == 'in_entry_zone':
        if momentum == 'opposing':
            status = 'entry_zone_weak'
            label = 'ENTRY ZONE · TREND AGAINST'
            score = 55.0
            reason = 'Price is still in the source entry zone, but recent momentum is moving against the signal.'
        else:
            status = 'entry_zone'
            label = 'ENTRY ZONE · STILL FEASIBLE'
            execution_ok = True
            score = 90.0 if momentum == 'supportive' else 82.0
            reason = 'Current price remains inside the source entry zone and the setup has not been invalidated.'
    elif directional_move is not None and directional_move >= 0:
        status = 'moving_as_expected'
        label = 'STILL VIABLE · MOVING WITH SIGNAL'
        execution_ok = momentum != 'opposing'
        score = 78.0 if momentum == 'supportive' else 68.0 if execution_ok else 48.0
        reason = f'Price is {directional_move:.2f}% beyond the entry in the intended direction but has not exceeded the chase tolerance.'
    else:
        adverse = abs(directional_move or 0.0)
        if momentum in {'supportive', 'recovering'}:
            status = 'better_price_recovering'
            label = 'BETTER PRICE · RECOVERING'
            execution_ok = True
            score = max(55.0, 82.0 - adverse * 4.0)
            reason = f'Current price is {adverse:.2f}% better than the source entry for this side and recent momentum is turning back toward the signal direction.'
        elif momentum == 'opposing':
            status = 'against_signal'
            label = 'TREND AGAINST SIGNAL'
            score = max(10.0, 45.0 - adverse * 4.0)
            reason = f'Price is {adverse:.2f}% against the source entry and recent momentum still opposes the signal.'
        else:
            status = 'better_price_watch'
            label = 'BETTER PRICE · WAIT FOR CONFIRMATION'
            score = max(35.0, 65.0 - adverse * 3.0)
            reason = f'Current price is {adverse:.2f}% better than the source entry for this side, but recent momentum is mixed.'

    if history_truncated and score > 0:
        score = max(0.0, score - 10.0)
        reason += ' Historical path is truncated, so TP/SL path confidence is reduced.'

    return SignalViability(
        status=status,
        label=label,
        execution_ok=execution_ok,
        viability_score=round(max(0.0, min(100.0, score)), 2),
        reason=reason,
        current_price=_round(current_price),
        entry_reference_price=_round(entry_reference),
        entry_relation=entry_relation,
        entry_move_pct=_round(raw_entry_move),
        directional_move_pct=_round(directional_move),
        best_directional_move_pct=_round(best_directional),
        worst_directional_move_pct=_round(worst_directional),
        high_since_post=_round(high_since),
        low_since_post=_round(low_since),
        tp_hit_count=tp_hit_count,
        targets_total=len(valid_targets),
        next_target=_round(next_target),
        next_target_distance_pct=_round(next_target_distance),
        tp1_progress_pct=_round(tp1_progress),
        stop_loss_touched=stop_touched,
        momentum_1m_pct=_round(m1),
        momentum_5m_pct=_round(m5),
        momentum_15m_pct=_round(m15),
        momentum_state=momentum,
        post_age_seconds=round(age_seconds, 3),
        history_truncated=history_truncated,
    )
