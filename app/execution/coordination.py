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
    """Classify how a future external opportunity overlaps Raeved paper lots.

    This encodes the agreed rule for Freqtrade-originated opportunities:
    absence of an equivalent Raeved position must not veto the technical trade.
    Existing same-side exposure should be coordinated rather than blindly
    doubled, while opposite or mixed exposure is an explicit conflict state.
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
            allow_new_external_position=False,
            same_direction_lots=same,
            opposing_lots=opposite,
            reason='Raeved already carries both same-side and opposing signal lots for this contract.',
        )
    if same:
        return PositionCoordination(
            state='same_direction_existing',
            allow_new_external_position=False,
            same_direction_lots=same,
            opposing_lots=0,
            reason='An equivalent Raeved position already exists; coordinate instead of blindly doubling exposure.',
        )
    if opposite:
        return PositionCoordination(
            state='opposing_position_conflict',
            allow_new_external_position=False,
            same_direction_lots=0,
            opposing_lots=opposite,
            reason='Raeved carries opposing exposure for this contract; use the conflict/reversal policy.',
        )
    return PositionCoordination(
        state='no_raeved_position',
        allow_new_external_position=True,
        same_direction_lots=0,
        opposing_lots=0,
        reason='No equivalent Raeved position exists; an independent external opportunity remains eligible.',
    )
