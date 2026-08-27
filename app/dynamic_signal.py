from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from .derived_plan import RaevedDerivedPlan
from .viability import LIFECYCLE_TYPES, SignalViability, evaluate_signal_viability


CANDIDATE_EVENT_TYPES = {
    'new_trade_setup',
    'trade_signal',
    'directional_call',
    'market_analysis',
}


@dataclass(frozen=True)
class DynamicSignalAssessment:
    """Fixed source score plus deterministic market-confirmation adjustment."""

    source_score: float
    market_adjustment: float
    viability: SignalViability
    raeved_plan: RaevedDerivedPlan | None

    @property
    def execution_ok(self) -> bool:
        return self.viability.execution_ok

    @property
    def viability_score(self) -> float:
        return self.viability.viability_score

    def model_dump(self) -> dict[str, Any]:
        payload = self.viability.model_dump()
        payload['source_score'] = round(float(self.source_score), 2)
        payload['market_adjustment'] = round(float(self.market_adjustment), 2)
        payload['raeved_plan'] = self.raeved_plan.model_dump() if self.raeved_plan else None
        return payload


def _utc(value) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _momentum_strength_bonus(result: SignalViability) -> float:
    weighted = 0.0
    weight = 0.0
    for value, w in (
        (result.momentum_1m_pct, 1.0),
        (result.momentum_5m_pct, 2.0),
        (result.momentum_15m_pct, 2.5),
    ):
        if value is None:
            continue
        weighted += float(value) * w
        weight += w
    if not weight:
        return 0.0
    directional_pct = weighted / weight
    return min(15.0, max(0.0, directional_pct) * 10.0)


def _dynamic_score(source_score: float, result: SignalViability, max_chase_pct: float) -> tuple[float, float]:
    base = max(0.0, min(100.0, float(source_score)))
    status = result.status
    strength = _momentum_strength_bonus(result)
    directional = float(result.directional_move_pct or 0.0)

    if status in {'invalidated', 'update_only'}:
        return 0.0, -base
    if status == 'targets_complete':
        score = min(8.0, base)
        return score, score - base
    if status == 'target_hit':
        score = max(10.0, min(45.0, base - 25.0))
        return score, score - base
    if status == 'stale_market_call':
        score = min(15.0, base)
        return score, score - base
    if status == 'too_late':
        excess = max(0.0, directional - max(0.0, float(max_chase_pct)))
        score = max(5.0, base - 30.0 - excess * 5.0)
        return score, score - base

    if status == 'entry_zone':
        adjustment = 15.0 + strength
    elif status == 'entry_zone_weak':
        adjustment = -20.0
    elif status == 'moving_as_expected':
        adjustment = 15.0 + strength
    elif status == 'better_price_recovering':
        adjustment = 20.0 + strength - abs(min(0.0, directional)) * 2.0
    elif status == 'better_price_watch':
        adjustment = 5.0 - abs(min(0.0, directional))
    elif status == 'against_signal':
        adjustment = -25.0 - abs(min(0.0, directional)) * 2.0
    elif status == 'fresh_market_call':
        adjustment = 15.0 + strength
    elif status == 'no_entry_reference':
        adjustment = -20.0
    else:
        adjustment = strength if result.momentum_state == 'supportive' else 0.0

    score = max(0.0, min(100.0, base + adjustment))
    return score, score - base


def evaluate_dynamic_signal(
    *,
    source_score: float,
    execution_threshold: float,
    event_type: str,
    side: str,
    current_price: float | None,
    post_created_at,
    source_time_price: float | None,
    source_entry_kind: str,
    raeved_plan: RaevedDerivedPlan | None,
    bars: list[dict] | None,
    max_chase_pct: float,
    no_entry_max_age_seconds: int,
    plan_start_at=None,
    now=None,
    history_truncated: bool = False,
) -> DynamicSignalAssessment:
    """Re-score one fixed LLM interpretation from Binance market movement only.

    The immutable source score is the baseline. Missing entry/TP/SL values are
    supplied by ``raeved_plan``. When any of those values are Raeved-derived,
    path-based TP/SL checks begin at detection/plan creation, never before the
    generated levels existed. Fully source-authored plans keep source-post path
    semantics.
    """

    event_type = str(event_type or 'other')
    normalized_event = 'new_trade_setup' if event_type in CANDIDATE_EVENT_TYPES else event_type
    plan = raeved_plan
    now_dt = _utc(now or datetime.now(timezone.utc))
    post_dt = _utc(post_created_at)
    inferred_plan_start = plan_start_at or (plan.plan_created_at if plan else None) or post_dt
    plan_dt = _utc(inferred_plan_start)

    fully_source_authored = bool(
        plan
        and plan.entry_origin == 'source'
        and plan.targets_origin == 'source'
        and plan.stop_origin == 'source'
    )
    path_start = post_dt if fully_source_authored else plan_dt
    path_source_price = source_time_price if fully_source_authored else None

    result = evaluate_signal_viability(
        side=side,
        event_type=normalized_event,
        current_price=current_price,
        post_created_at=path_start,
        entry_low=plan.entry_low if plan else None,
        entry_high=plan.entry_high if plan else None,
        entry_kind='explicit_entry' if plan else 'none',
        source_time_price=path_source_price,
        targets=plan.targets if plan else [],
        stop_loss=plan.stop_loss if plan else None,
        bars=bars,
        max_chase_pct=max_chase_pct,
        no_entry_max_age_seconds=no_entry_max_age_seconds,
        now=now_dt,
        history_truncated=history_truncated,
    )

    if event_type in LIFECYCLE_TYPES or event_type not in CANDIDATE_EVENT_TYPES:
        score = 0.0 if event_type in LIFECYCLE_TYPES else min(float(source_score), 20.0)
        adjustment = score - float(source_score)
        result = replace(
            result,
            status='update_only' if event_type in LIFECYCLE_TYPES else 'research_only',
            label='UPDATE ONLY' if event_type in LIFECYCLE_TYPES else 'RESEARCH ONLY',
            execution_ok=False,
            viability_score=round(max(0.0, score), 2),
            reason=(
                f'{event_type.replace("_", " ")} is lifecycle context, not a new entry.'
                if event_type in LIFECYCLE_TYPES
                else f'{event_type.replace("_", " ")} is not a directional candidate class.'
            ),
        )
        return DynamicSignalAssessment(float(source_score), adjustment, result, plan)

    if source_entry_kind == 'market_now':
        age_seconds = max(0.0, (now_dt - post_dt).total_seconds())
        if age_seconds > max(0, int(no_entry_max_age_seconds)):
            score = min(15.0, float(source_score))
            adjustment = score - float(source_score)
            result = replace(
                result,
                status='stale_market_call',
                label='STALE · MARKET-NOW CALL',
                execution_ok=False,
                viability_score=round(score, 2),
                reason='The source explicitly said market/now, but that immediate-entry instruction has expired.',
            )
            return DynamicSignalAssessment(float(source_score), adjustment, result, plan)

    score, adjustment = _dynamic_score(source_score, result, max_chase_pct)
    execution_ok = result.execution_ok and score >= max(0.0, float(execution_threshold))
    result = replace(
        result,
        execution_ok=execution_ok,
        viability_score=round(score, 2),
        reason=(
            f'{result.reason} Source score {float(source_score):.2f}; '
            f'market adjustment {adjustment:+.2f}; dynamic viability {score:.2f}.'
        ),
    )
    return DynamicSignalAssessment(float(source_score), adjustment, result, plan)
