from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from .adaptive_plan import derive_adaptive_plan
from .derived_plan import RaevedDerivedPlan
from .indicators import IndicatorContext, market_indicator_context
from .viability import LIFECYCLE_TYPES, SignalViability, evaluate_signal_viability


CANDIDATE_EVENT_TYPES = {
    'new_trade_setup',
    'trade_signal',
    'directional_call',
}


@dataclass(frozen=True)
class DynamicSignalAssessment:
    """Fixed semantic source score plus independent deterministic market viability."""

    source_score: float
    market_adjustment: float
    viability: SignalViability
    raeved_plan: RaevedDerivedPlan | None
    source_score_floor: float
    viability_threshold: float
    source_gate_ok: bool
    indicators: IndicatorContext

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
        payload['target_basis'] = 'raeved-adaptive' if self.raeved_plan else 'unavailable'
        payload['derived_targets_advisory'] = bool(self.raeved_plan)
        payload['indicators'] = self.indicators.model_dump()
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
    indicator_bars: list[dict] | None,
) -> DynamicSignalAssessment:
    source_score = max(0.0, min(100.0, float(source_score)))
    source_score_floor = max(0.0, min(100.0, float(source_score_floor)))
    viability_threshold = max(0.0, min(100.0, float(viability_threshold)))
    market_score = max(0.0, min(100.0, float(result.viability_score)))
    source_gate_ok = source_score >= source_score_floor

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
        indicators=market_indicator_context(indicator_bars),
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
    indicator_bars: list[dict] | None = None,
    max_chase_pct: float,
    plan_start_at=None,
    now=None,
    history_truncated: bool = False,
) -> DynamicSignalAssessment:
    """Re-evaluate one accepted Threads signal using Binance only.

    The source remains an attribution/context signal, not an immutable copy-trade
    order. While unfilled, Raeved constructs a fresh adaptive Entry/TP/SL plan from
    the current Binance price, ATR and recent structure. That adaptive plan may move
    on every evaluation. Only the final execution plan is frozen at the actual fill.

    ``THREADS_MAX_POST_AGE_SECONDS`` remains the sole freshness/lifetime gate and is
    enforced outside this function.
    """

    event_type = str(event_type or 'other')
    normalized_event = 'new_trade_setup' if event_type in CANDIDATE_EVENT_TYPES else event_type
    now_dt = _utc(now or datetime.now(timezone.utc))
    source_reference = raeved_plan

    adaptive_plan = None
    if current_price is not None and float(current_price) > 0 and source_reference is not None:
        adaptive_plan = derive_adaptive_plan(
            side=side,
            current_price=float(current_price),
            now=now_dt,
            bars=list(bars or []),
            source_entry_low=source_reference.entry_low if source_reference.entry_origin == 'source' else None,
            source_entry_high=source_reference.entry_high if source_reference.entry_origin == 'source' else None,
            source_entry_kind=source_entry_kind,
            source_targets=(source_reference.targets if source_reference.targets_origin == 'source' else []),
            source_stop_loss=(source_reference.stop_loss if source_reference.stop_origin == 'source' else None),
        )

    plan = adaptive_plan or source_reference
    path_start = now_dt if adaptive_plan else _utc(plan_start_at or post_created_at)

    result = evaluate_signal_viability(
        side=side,
        event_type=normalized_event,
        current_price=current_price,
        post_created_at=path_start,
        entry_low=plan.entry_low if plan else None,
        entry_high=plan.entry_high if plan else None,
        entry_kind='explicit_entry' if plan else 'none',
        source_time_price=None,
        targets=plan.targets if plan else [],
        stop_loss=plan.stop_loss if plan else None,
        bars=bars,
        max_chase_pct=max_chase_pct,
        now=now_dt,
        history_truncated=history_truncated,
        target_hits_gate_entry=False,
    )

    # An adaptive entry is intentionally centered on the current market, so being
    # "inside the entry zone" is not enough by itself. Require actual short-term
    # directional confirmation before an adaptive trade can cross the entry gate.
    if adaptive_plan and event_type in CANDIDATE_EVENT_TYPES:
        momentum = result.momentum_state
        if momentum == 'supportive':
            result = replace(
                result,
                status='adaptive_ready',
                label='ADAPTIVE SETUP · CONFIRMED',
                execution_ok=True,
                viability_score=84.0,
                reason='Raeved rebuilt the plan at current market price and recent momentum supports the source direction.',
            )
        elif momentum == 'recovering':
            result = replace(
                result,
                status='adaptive_ready',
                label='ADAPTIVE SETUP · RECOVERING',
                execution_ok=True,
                viability_score=78.0,
                reason='Raeved rebuilt the plan at current market price and 1m/5m momentum is recovering toward the source direction.',
            )
        elif momentum == 'opposing':
            result = replace(
                result,
                status='adaptive_against',
                label='ADAPTIVE SETUP · TREND AGAINST',
                execution_ok=False,
                viability_score=45.0,
                reason='The adaptive plan is valid geometrically, but recent Binance momentum still opposes the source direction.',
            )
        else:
            result = replace(
                result,
                status='adaptive_wait',
                label='ADAPTIVE SETUP · WAIT FOR CONFIRMATION',
                execution_ok=False,
                viability_score=68.0,
                reason='The adaptive plan is valid, but market confirmation is not yet strong enough to enter.',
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
                else f'{event_type.replace("_", " ")} is not a fresh directional signal class.'
            ),
        )

    return _assessment(
        source_score=source_score,
        source_score_floor=source_score_floor,
        viability_threshold=viability_threshold,
        result=result,
        plan=plan,
        indicator_bars=indicator_bars,
    )
