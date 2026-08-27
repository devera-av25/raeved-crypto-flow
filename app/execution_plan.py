from dataclasses import asdict, dataclass
from typing import Any

from .derived_plan import RaevedDerivedPlan


@dataclass(frozen=True)
class PaperExecutionPlan:
    """Per-fill management plan created only when Raeved actually enters.

    The detection-time RaevedDerivedPlan remains frozen for viability/research.
    This execution plan is anchored exactly once to the simulated fill:
    - source-authored TP/SL prices remain absolute,
    - Raeved-derived TP/SL values are re-anchored to the actual fill,
    - mixed plans preserve source fields and recalculate only derived fields.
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
    minimum_rr: float
    valid: bool
    reason: str

    def model_dump(self) -> dict[str, Any]:
        return asdict(self)


def _ordered_targets(side: str, values: list[float]) -> list[float]:
    clean = sorted({float(value) for value in values if value is not None and float(value) > 0})
    return clean if side == 'LONG' else list(reversed(clean))


def build_execution_plan(
    reference_plan: RaevedDerivedPlan | None,
    *,
    side: str,
    fill_price: float,
    minimum_rr: float = 1.0,
) -> PaperExecutionPlan | None:
    """Build the immutable TP/SL plan for one actual paper fill.

    The reference plan is never mutated. A source price remains exactly where the
    source placed it. A Raeved-derived price follows the actual executable fill.
    """

    side = str(side or '').upper()
    if reference_plan is None or side not in {'LONG', 'SHORT'}:
        return None
    if fill_price is None or float(fill_price) <= 0:
        return None

    fill = float(fill_price)
    minimum_rr = max(0.0, float(minimum_rr))
    direction = 1.0 if side == 'LONG' else -1.0

    # Preserve a source stop exactly. Otherwise preserve the detection-time risk
    # distance while moving the derived stop to the actual fill.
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
            minimum_rr=minimum_rr,
            valid=False,
            reason='The preserved source stop is no longer on the protective side of the actual fill.',
        )

    risk_distance = abs(fill - stop)
    if risk_distance <= 0:
        return None

    if reference_plan.targets_origin == 'source':
        targets = _ordered_targets(side, list(reference_plan.targets))
        targets_origin = 'source'
        # If the actual fill is already at/past any first authored target, the
        # original reward geometry has already been consumed. Do not silently
        # skip TP1 and pretend a later TP was the original opportunity.
        first = targets[0] if targets else None
        first_target_ahead = bool(
            first is not None
            and ((side == 'LONG' and first > fill) or (side == 'SHORT' and first < fill))
        )
        if not first_target_ahead:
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
                minimum_rr=minimum_rr,
                valid=False,
                reason='The actual fill is already at or beyond the first source-authored target.',
            )
    else:
        targets = [fill + direction * risk_distance * multiple for multiple in (1.0, 2.0, 3.0)]
        targets_origin = 'derived_reanchored_to_fill'

    if not targets:
        return None

    first_reward = abs(float(targets[0]) - fill)
    first_rr = first_reward / risk_distance if risk_distance > 0 else None
    rr_ok = first_rr is not None and first_rr + 1e-12 >= minimum_rr
    reason = (
        f'Execution plan anchored to fill; first-target R:R {first_rr:.2f} meets minimum {minimum_rr:.2f}.'
        if rr_ok
        else f'First-target R:R {first_rr or 0.0:.2f} is below minimum {minimum_rr:.2f} after the actual fill.'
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
        first_target_rr=round(first_rr, 6) if first_rr is not None else None,
        minimum_rr=round(minimum_rr, 6),
        valid=bool(rr_ok),
        reason=reason,
    )
