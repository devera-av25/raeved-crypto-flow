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
    """Fixed semantic source score plus independent deterministic market viability.

    The two scores deliberately answer different questions:
    - source_score: did Raeved clearly understand a directional source call?
    - viability_score: is the effective trade plan still attractive *now* based
      on Binance movement?

    ``market_adjustment`` is retained only as a backwards-compatible display
    delta (V - source score). It is NOT used to calculate V or execution.
    """

    source_score: float
    market_adjustment: float
    viability: SignalViability
    raeved_plan: RaevedDerivedPlan | None
    source_score_floor: float
    viability_threshold: float
    source_gate_ok: bool

    @property
    def execution_ok(self) -> bool:
        return self.viability.execution_ok

    @property
    def viability_score(self) -> float:
        return self.viability.viability_score

    def model_dump(self) -> dict[str, Any]:
        payload = self.viability.model_dump()
        payload['source_score'] = round(float(self.source_score), 2)
        payload['source_score_floor'] = round(float(self.source_score_floor), 2)
        payload['source_gate_ok'] = bool(self.source_gate_ok)
        payload['viability_threshold'] = round(float(self.viability_threshold), 2)
        payload['market_adjustment'] = round(float(self.market_adjustment), 2)
        payload['market_delta_vs_source'] = round(float(self.market_adjustment), 2)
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


def _assessment(
    *,
    source_score: float,
    source_score_floor: float,
    viability_threshold: float,
    result: SignalViability,
    plan: RaevedDerivedPlan | None,
) -> DynamicSignalAssessment:
    source_score = max(0.0, min(100.0, float(source_score)))
    source_score_floor = max(0.0, min(100.0, float(source_score_floor)))
    viability_threshold = max(0.0, min(100.0, float(viability_threshold)))
    market_score = max(0.0, min(100.0, float(result.viability_score)))
    source_gate_ok = source_score >= source_score_floor

    # Market viability stays independent from source quality. Execution requires
    # both a minimally trustworthy semantic interpretation and sufficiently good
    # current market conditions.
    execution_ok = bool(
        result.execution_ok
        and source_gate_ok
        and market_score >= viability_threshold
    )
    gate_text = 'PASS' if source_gate_ok else 'BLOCK'
    result = replace(
        result,
        execution_ok=execution_ok,
        viability_score=round(market_score, 2),
        reason=(
            f'{result.reason} Source quality {source_score:.2f} '
            f'({gate_text}, floor {source_score_floor:.2f}); '
            f'independent market viability V{market_score:.2f} '
            f'(threshold {viability_threshold:.2f}).'
        ),
    )
    return DynamicSignalAssessment(
        source_score=source_score,
        market_adjustment=market_score - source_score,
        viability=result,
        raeved_plan=plan,
        source_score_floor=source_score_floor,
        viability_threshold=viability_threshold,
        source_gate_ok=source_gate_ok,
    )


def evaluate_dynamic_signal(
    *,
    source_score: float,
    source_score_floor: float,
    viability_threshold: float,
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
    """Re-evaluate one fixed LLM interpretation using Binance only.

    Source quality is frozen when DeepSeek interprets the post. Raeved fills any
    missing Entry/TP/SL once at detection, producing an effective plan. From then
    on V is calculated entirely from that effective plan and Binance movement;
    source-plan completeness is informational and never an additive V penalty.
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
        result = replace(
            result,
            status='update_only' if event_type in LIFECYCLE_TYPES else 'research_only',
            label='UPDATE ONLY' if event_type in LIFECYCLE_TYPES else 'RESEARCH ONLY',
            execution_ok=False,
            viability_score=0.0 if event_type in LIFECYCLE_TYPES else 20.0,
            reason=(
                f'{event_type.replace("_", " ")} is lifecycle context, not a new entry.'
                if event_type in LIFECYCLE_TYPES
                else f'{event_type.replace("_", " ")} is not a directional candidate class.'
            ),
        )
        return _assessment(
            source_score=source_score,
            source_score_floor=source_score_floor,
            viability_threshold=viability_threshold,
            result=result,
            plan=plan,
        )

    # "NOW" belongs to source semantics. Even though Raeved has a complete
    # derived plan, an old immediate-entry instruction must not be revived later.
    if source_entry_kind == 'market_now':
        age_seconds = max(0.0, (now_dt - post_dt).total_seconds())
        if age_seconds > max(0, int(no_entry_max_age_seconds)):
            result = replace(
                result,
                status='stale_market_call',
                label='STALE · MARKET-NOW CALL',
                execution_ok=False,
                viability_score=10.0,
                reason='The source explicitly said market/now, but that immediate-entry instruction has expired.',
            )

    return _assessment(
        source_score=source_score,
        source_score_floor=source_score_floor,
        viability_threshold=viability_threshold,
        result=result,
        plan=plan,
    )
