from dataclasses import asdict, dataclass
from typing import Any

from .derived_plan import RaevedDerivedPlan


@dataclass(frozen=True)
class PaperExecutionPlan:
    """Per-fill management plan created only when Raeved actually enters.

    The detection/source plan remains frozen for research. The adaptive Raeved
    plan may move while unfilled; this execution plan is anchored exactly once to
    the simulated fill and then becomes immutable position-management state.
    """

    entry_price: float
    targets: list[float]
    stop_loss: float
    targets_origin: str
    stop_origin: str
    reference_entry_price: float
    reference_risk_distance: float
    risk_distance: float
    risk_distance_pct: float
    first_target_rr: float | None
    weighted_target_rr: float | None
    minimum_rr: float
    valid: bool
    reason: str

    def model_dump(self) -> dict[str, Any]:
        return asdict(self)


def _ordered_targets(side: str, values: list[float]) -> list[float]:
    clean = sorted({float(value) for value in values if value is not None and float(value) > 0})
    return clean if side == 'LONG' else list(reversed(clean))


def _target_ahead(side: str, target: float, fill: float) -> bool:
    return target > fill if side == 'LONG' else target < fill


def build_execution_plan(
    reference_plan: RaevedDerivedPlan | None,
    *,
    side: str,
    fill_price: float,
    minimum_rr: float = 1.0,
) -> PaperExecutionPlan | None:
    """Freeze the final TP/SL plan at one actual paper fill.

    Multi-target economics use the same equal target allocation that paper
    position management uses. This avoids rejecting an otherwise attractive
    3-TP/6-TP setup solely because TP1 is intentionally close.
    """

    side = str(side or '').upper()
    if reference_plan is None or side not in {'LONG', 'SHORT'}:
        return None
    if fill_price is None or float(fill_price) <= 0:
        return None

    fill = float(fill_price)
    minimum_rr = max(0.0, float(minimum_rr))
    direction = 1.0 if side == 'LONG' else -1.0

    # Source stops are preserved only for legacy/source-based reference plans.
    # Adaptive plans use their current risk distance and re-anchor at the fill.
    if reference_plan.stop_origin == 'source':
        stop = float(reference_plan.stop_loss)
        stop_origin = 'source'
    else:
        stop = fill - direction * float(reference_plan.risk_distance)
        stop_origin = 'derived_reanchored_to_fill'

    stop_geometry_ok = (side == 'LONG' and stop < fill) or (side == 'SHORT' and stop > fill)
    if not stop_geometry_ok:
        return PaperExecutionPlan(
            entry_price=round(fill, 12),
            targets=[],
            stop_loss=round(stop, 12),
            targets_origin=reference_plan.targets_origin,
            stop_origin=stop_origin,
            reference_entry_price=float(reference_plan.entry_price),
            reference_risk_distance=float(reference_plan.risk_distance),
            risk_distance=0.0,
            risk_distance_pct=0.0,
            first_target_rr=None,
            weighted_target_rr=None,
            minimum_rr=minimum_rr,
            valid=False,
            reason='The stop is no longer on the protective side of the actual fill.',
        )

    risk_distance = abs(fill - stop)
    if risk_distance <= 0:
        return None

    if reference_plan.targets_origin == 'source':
        targets = _ordered_targets(side, list(reference_plan.targets))
        targets_origin = 'source'
        # Kept for backwards compatibility with source-anchored callers. The
        # adaptive execution path normally supplies Raeved-owned targets instead.
        first = targets[0] if targets else None
        if first is None or not _target_ahead(side, first, fill):
            return PaperExecutionPlan(
                entry_price=round(fill, 12),
                targets=[round(value, 12) for value in targets],
                stop_loss=round(stop, 12),
                targets_origin=targets_origin,
                stop_origin=stop_origin,
                reference_entry_price=float(reference_plan.entry_price),
                reference_risk_distance=float(reference_plan.risk_distance),
                risk_distance=round(risk_distance, 12),
                risk_distance_pct=round((risk_distance / fill) * 100.0, 6),
                first_target_rr=0.0,
                weighted_target_rr=0.0,
                minimum_rr=minimum_rr,
                valid=False,
                reason='The actual fill is already at or beyond the first source-authored target.',
            )
    else:
        # Raeved-owned plans preserve their risk unit but freeze fresh targets at
        # the actual fill. This prevents pre-fill plan drift from becoming a fake
        # historical fill while keeping the execution geometry deterministic.
        targets = [fill + direction * risk_distance * multiple for multiple in (1.0, 2.0, 3.0)]
        targets_origin = 'adaptive_reanchored_to_fill'

    if not targets:
        return None

    ahead_targets = [float(target) for target in targets if _target_ahead(side, float(target), fill)]
    if not ahead_targets:
        return PaperExecutionPlan(
            entry_price=round(fill, 12),
            targets=[round(float(value), 12) for value in targets],
            stop_loss=round(stop, 12),
            targets_origin=targets_origin,
            stop_origin=stop_origin,
            reference_entry_price=round(float(reference_plan.entry_price), 12),
            reference_risk_distance=round(float(reference_plan.risk_distance), 12),
            risk_distance=round(risk_distance, 12),
            risk_distance_pct=round((risk_distance / fill) * 100.0, 6),
            first_target_rr=0.0,
            weighted_target_rr=0.0,
            minimum_rr=round(minimum_rr, 6),
            valid=False,
            reason='No remaining take-profit target is ahead of the actual fill.',
        )

    rewards = [abs(target - fill) for target in ahead_targets]
    first_rr = rewards[0] / risk_distance
    # Paper management scales out equally across all targets, so the expected
    # reward unit is the equal-weight average reward distance.
    weighted_reward = sum(rewards) / len(rewards)
    weighted_rr = weighted_reward / risk_distance
    rr_ok = weighted_rr + 1e-12 >= minimum_rr
    reason = (
        f'Execution plan anchored to fill; weighted target R:R {weighted_rr:.2f} '
        f'(TP1 {first_rr:.2f}) meets minimum {minimum_rr:.2f}.'
        if rr_ok
        else f'Weighted target R:R {weighted_rr:.2f} (TP1 {first_rr:.2f}) is below '
        f'minimum {minimum_rr:.2f} after the actual fill.'
    )

    return PaperExecutionPlan(
        entry_price=round(fill, 12),
        targets=[round(float(value), 12) for value in targets],
        stop_loss=round(stop, 12),
        targets_origin=targets_origin,
        stop_origin=stop_origin,
        reference_entry_price=round(float(reference_plan.entry_price), 12),
        reference_risk_distance=round(float(reference_plan.risk_distance), 12),
        risk_distance=round(risk_distance, 12),
        risk_distance_pct=round((risk_distance / fill) * 100.0, 6),
        first_target_rr=round(first_rr, 6),
        weighted_target_rr=round(weighted_rr, 6),
        minimum_rr=round(minimum_rr, 6),
        valid=bool(rr_ok),
        reason=reason,
    )
