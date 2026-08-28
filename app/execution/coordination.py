from dataclasses import dataclass
from typing import Literal

from ..paper import FuturesPaperExecutor


PositionOverlapState = Literal[
    'no_raeved_position',
    'same_direction_existing',
    'opposing_position_conflict',
    'mixed_raeved_exposure',
]


@dataclass(frozen=True)
class PositionCoordination:
    state: PositionOverlapState
    allow_new_external_position: bool
    same_direction_lots: int
    opposing_lots: int
    reason: str


def evaluate_raeved_position_overlap(
    paper: FuturesPaperExecutor,
    symbol: str,
    side: str,
) -> PositionCoordination:
    """Classify research overlap with Raeved paper lots.

    Raeved paper/shadow positions are counterfactual research ledgers, so they
    cannot create a hard collision in Freqtrade's executable ledger. Same-side,
    opposite-side, and mixed paper exposure remain important coordination
    metadata, but actual external eligibility is decided from Freqtrade's own
    open-trade state.
    """

    symbol = str(symbol or '').upper()
    side = str(side or '').upper()
    if side not in {'LONG', 'SHORT'}:
        raise ValueError(f'Unsupported position side: {side}')

    same = 0
    opposite = 0
    for lot in paper.portfolio.open_lots.get(symbol, []):
        if float(lot.get('quantity') or 0.0) <= 1e-12:
            continue
        lot_side = str(lot.get('side') or '').upper()
        if lot_side == side:
            same += 1
        elif lot_side in {'LONG', 'SHORT'}:
            opposite += 1

    if same and opposite:
        return PositionCoordination(
            state='mixed_raeved_exposure',
            allow_new_external_position=True,
            same_direction_lots=same,
            opposing_lots=opposite,
            reason=(
                'Research overlap: Raeved paper carries both same-side and opposing '
                'lots. Preserve this as advisory conflict context; it is not an '
                'executable Freqtrade collision.'
            ),
        )
    if same:
        return PositionCoordination(
            state='same_direction_existing',
            allow_new_external_position=True,
            same_direction_lots=same,
            opposing_lots=0,
            reason=(
                'Research overlap: an equivalent Raeved paper position exists. '
                'Coordinate attribution/exposure analysis without treating the '
                'paper ledger as an executable Freqtrade blocker.'
            ),
        )
    if opposite:
        return PositionCoordination(
            state='opposing_position_conflict',
            allow_new_external_position=True,
            same_direction_lots=0,
            opposing_lots=opposite,
            reason=(
                'Research overlap: Raeved paper carries opposing exposure. Record '
                'the conflict for analysis, but only actual Freqtrade open-trade '
                'state can hard-block an external entry.'
            ),
        )
    return PositionCoordination(
        state='no_raeved_position',
        allow_new_external_position=True,
        same_direction_lots=0,
        opposing_lots=0,
        reason='No Raeved paper position overlaps this independent external opportunity.',
    )
