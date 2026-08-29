from typing import Any

from .journal import FreqtradeJournal
from .models import FreqtradeOpportunity


def _block_reason(opportunity: FreqtradeOpportunity) -> str | None:
    if not opportunity.execution_state_verified:
        return (
            opportunity.execution_collision_reason
            or 'Freqtrade open-trade state could not be verified; external execution is disabled.'
        )
    if opportunity.execution_collision:
        return (
            opportunity.execution_collision_reason
            or f'Freqtrade already has an open trade for {opportunity.pair}.'
        )
    if not opportunity.eligible_external:
        return (
            opportunity.execution_collision_reason
            or 'Freqtrade opportunity is not externally eligible.'
        )
    return None


def install_observed_visibility() -> None:
    """Persist enough context to explain why an FT opportunity stayed observed.

    Observation is a real research state, but it must never look like an unexplained
    no-op. Signal class/indicator context and any execution blocker are refreshed
    while the intent remains observed so the dashboard can explain the decision.
    """
    original = FreqtradeJournal.create_observed_intent
    if getattr(original, '_raeved_observed_visibility', False):
        return

    async def create_observed_intent_with_visibility(
        self: FreqtradeJournal,
        opportunity: FreqtradeOpportunity,
    ) -> dict[str, Any]:
        intent = await original(self, opportunity)
        if intent.get('state') != 'observed':
            return intent

        technical = dict(intent.get('technical_assessment') or {})
        technical.update({
            'strategy': opportunity.strategy,
            'timeframe': opportunity.timeframe,
            'candle_at': opportunity.candle_at.isoformat() if opportunity.candle_at else None,
            'technical_strength': opportunity.technical_strength,
            'signal_class': opportunity.signal_class,
            'indicators': dict(opportunity.indicators or {}),
        })
        decision = dict(intent.get('decision') or {})
        decision.update({
            'eligible_external': opportunity.eligible_external,
            'execution_state_verified': opportunity.execution_state_verified,
            'execution_collision': opportunity.execution_collision,
            'execution_collision_trade_id': opportunity.execution_collision_trade_id,
            'execution_collision_reason': opportunity.execution_collision_reason,
            'execution_block_reason': _block_reason(opportunity),
            'research_overlap_state': opportunity.coordination_state,
            'research_overlap_reason': opportunity.coordination_reason,
        })
        await self.refresh_observed_intent(
            idempotency_key=f'freqtrade-opportunity:{opportunity.key}',
            reference_entry=opportunity.close_price,
            technical_assessment=technical,
            decision=decision,
        )
        refreshed = await self.get_intent_by_idempotency_key(
            f'freqtrade-opportunity:{opportunity.key}'
        )
        return refreshed or intent

    create_observed_intent_with_visibility._raeved_observed_visibility = True  # type: ignore[attr-defined]
    create_observed_intent_with_visibility._raeved_observed_visibility_original = original  # type: ignore[attr-defined]
    FreqtradeJournal.create_observed_intent = create_observed_intent_with_visibility  # type: ignore[assignment]


install_observed_visibility()
