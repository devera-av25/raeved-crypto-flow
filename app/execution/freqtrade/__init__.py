import asyncio

from ...config import get_settings
from .assessment import assess_frame
from .client import FreqtradeClient, FreqtradeClientError
from .executor import FreqtradeDryRunExecutor
from .journal import FreqtradeJournal
from .models import FreqtradeOpenTrade, FreqtradeOpportunity, FreqtradePairFrame, FreqtradeTechnicalAssessment
from .monitor import FreqtradeObservationService as _ObservationService
from .observed_visibility import install_observed_visibility
from .open_trade_identity import resolve_open_trade_intents
from .prospective_v2 import FreqtradeProspectiveV2Research, V2_RESEARCH_VERSION, V2_RULE
from .shadow_patch import install_shadow_research_patch
from .research_integrity import install_research_integrity_guards
from .symbols import to_freqtrade_pair, to_raeved_symbol


install_observed_visibility()
install_shadow_research_patch()
install_research_integrity_guards()


class FreqtradeObservationService(_ObservationService):
    """Observer plus Raeved-controlled Freqtrade dry-run/research execution."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        settings = get_settings()
        self.dryrun_executor = None
        self.v2_research = None
        self._dryrun_intents = []
        self._open_trade_intents = []
        self._v2_collector = {
            'mode': 'fresh_read_only',
            'pairs_attempted': 0,
            'pairs_succeeded': 0,
            'active_signals': 0,
            'errors': [],
        }
        self._v2_payload = {
            'enabled': False,
            'version': V2_RESEARCH_VERSION,
            'rule': dict(V2_RULE),
            'summary': {},
            'by_underlying_mode': [],
            'recent': [],
            'collector': dict(self._v2_collector),
            'last_error': None,
        }
        if self.journal is not None:
            self.dryrun_executor = FreqtradeDryRunExecutor(
                self.client,
                self.journal,
                settings.database_path,
                enabled=settings.freqtrade_dryrun_execution_enabled,
                auto_authorize=settings.freqtrade_dryrun_auto_authorize,
                min_strength=settings.freqtrade_dryrun_min_strength,
                risk_budget_usdt=settings.freqtrade_dryrun_risk_budget_usdt,
                max_stake_usdt=settings.freqtrade_dryrun_max_stake_usdt,
                leverage=settings.freqtrade_dryrun_leverage,
                stop_atr_multiple=settings.freqtrade_dryrun_stop_atr_multiple,
                take_profit_rr=settings.freqtrade_dryrun_take_profit_rr,
                retry_delay_seconds=settings.freqtrade_dryrun_retry_delay_seconds,
                max_submit_attempts=settings.freqtrade_dryrun_max_submit_attempts,
                intent_max_age_seconds=settings.freqtrade_dryrun_intent_max_age_seconds,
                max_concurrent_trades=settings.freqtrade_dryrun_max_concurrent_trades,
                reserved_freqtrade_slots=settings.freqtrade_dryrun_reserved_freqtrade_slots,
                timeframe=self.timeframe,
                shadow_duplicate_research_enabled=getattr(
                    settings,
                    'freqtrade_shadow_duplicate_research_enabled',
                    True,
                ),
            )
            self.v2_research = FreqtradeProspectiveV2Research(
                self.client,
                self.journal,
                settings.database_path,
                enabled=settings.freqtrade_v2_research_enabled,
                universe_symbols=settings.freqtrade_v2_universe_symbols,
                timeframe=self.timeframe,
                concurrency=settings.freqtrade_poll_concurrency,
            )

    async def _fresh_v2_opportunities(self) -> list[FreqtradeOpportunity]:
        """Read fresh candles for V2 without changing the V1 opportunity/execution path.

        V1 deliberately keeps the legacy ``super().poll_opportunities()`` behavior.
        V2 gets an independent read-only scan so one failing pair cannot force the
        prospective cohort to replay an old opportunity set forever.
        """
        if self.v2_research is None or not self.v2_research.enabled:
            self._v2_collector = {
                'mode': 'fresh_read_only',
                'pairs_attempted': 0,
                'pairs_succeeded': 0,
                'active_signals': 0,
                'errors': [],
            }
            return []

        pairs = await self.client.whitelist()
        if self.v2_research.universe:
            allowed = self.v2_research.universe
            filtered: list[str] = []
            for pair in pairs:
                try:
                    if to_raeved_symbol(pair).upper() in allowed:
                        filtered.append(pair)
                except ValueError:
                    continue
            pairs = filtered

        semaphore = asyncio.Semaphore(self.concurrency)

        async def inspect(pair: str) -> tuple[FreqtradeOpportunity | None, str | None]:
            async with semaphore:
                try:
                    symbol = to_raeved_symbol(pair)
                except ValueError:
                    return None, None
                try:
                    frame = await self.client.pair_candles(pair, self.timeframe, limit=2)
                except FreqtradeClientError as exc:
                    return None, f'{pair}: {exc}'

                assessment = assess_frame(frame)
                side = assessment.strategy_signal_side
                if side not in {'LONG', 'SHORT'}:
                    return None, None
                candle_key = assessment.candle_at.isoformat() if assessment.candle_at else 'latest'
                signal_class = assessment.signal_class or 'unknown'
                return FreqtradeOpportunity(
                    key=f'{pair}|{side}|{signal_class}|{candle_key}',
                    pair=pair,
                    symbol=symbol,
                    side=side,
                    signal_class=signal_class,
                    strategy=assessment.strategy,
                    timeframe=self.timeframe,
                    candle_at=assessment.candle_at,
                    close_price=assessment.close_price,
                    technical_strength=assessment.technical_strength,
                    indicators=dict(assessment.indicators),
                    coordination_state='v2_observation_only',
                    coordination_reason=(
                        'Independent fresh read-only V2 collector; V1 execution '
                        'coordination is intentionally not evaluated here.'
                    ),
                    execution_collision=False,
                    execution_collision_reason=(
                        'V2 is research-only and never submits an additional trade.'
                    ),
                    execution_state_verified=False,
                    eligible_external=False,
                ), None

        results = await asyncio.gather(*(inspect(pair) for pair in pairs))
        opportunities = [item for item, _ in results if item is not None]
        errors = [error for _, error in results if error]
        self._v2_collector = {
            'mode': 'fresh_read_only',
            'pairs_attempted': len(pairs),
            'pairs_succeeded': len(pairs) - len(errors),
            'active_signals': len(opportunities),
            'errors': errors[:10],
        }
        return opportunities

    async def poll_opportunities(self):
        # This value remains the exact V1 result and is still the only list fed
        # into the dry-run executor below.
        opportunities = await super().poll_opportunities()

        # V2 now performs an independent fresh, read-only candle scan. This fixes
        # stale prospective progression without changing V1 authorization,
        # execution, trade capacity, or the existing V2 rule / historical rows.
        if self.v2_research is not None:
            try:
                fresh_v2_opportunities = await self._fresh_v2_opportunities()
                await self.v2_research.capture(fresh_v2_opportunities)
                await self.v2_research.manage_open()
                self._v2_payload = await self.v2_research.payload()
                self._v2_payload['collector'] = dict(self._v2_collector)
            except Exception as exc:
                self._v2_payload = {
                    'enabled': self.v2_research.enabled,
                    'version': V2_RESEARCH_VERSION,
                    'rule': dict(V2_RULE),
                    'summary': {},
                    'by_underlying_mode': [],
                    'recent': [],
                    'collector': dict(self._v2_collector),
                    'last_error': f'Prospective V2 research failed: {exc}',
                }

        if self.dryrun_executor is not None:
            await self.dryrun_executor.tick(opportunities)
            executions = {x['intent_id']: x for x in self.dryrun_executor.latest_executions}
            self._dryrun_intents = []
            for intent in await self.journal.list_intents(limit=100):
                merged = dict(intent)
                execution = executions.get(intent.get('id'))
                if execution:
                    merged.update({f'execution_{k}': v for k, v in execution.items() if k != 'intent_id'})
                if merged.get('origin') == 'freqtrade' and merged.get('state') == 'observed':
                    decision = merged.get('decision') if isinstance(merged.get('decision'), dict) else {}
                    block_reason = str(decision.get('execution_block_reason') or '').strip()
                    if block_reason and not merged.get('execution_last_error'):
                        merged['execution_last_error'] = block_reason
                self._dryrun_intents.append(merged)

            self._open_trade_intents = await resolve_open_trade_intents(
                journal=self.journal,
                store=self.dryrun_executor.store,
                open_trades=self.dryrun_executor.latest_trades,
                recent_intents=self._dryrun_intents,
                recent_executions=self.dryrun_executor.latest_executions,
            )

            # Refresh underlying native/shadow classification after V1 has had a
            # chance to authorize or shadow the same opportunity this tick.
            if self.v2_research is not None:
                refreshed = await self.v2_research.payload()
                refreshed['collector'] = dict(self._v2_collector)
                self._v2_payload = refreshed
        return opportunities

    def payload(self) -> dict:
        payload = super().payload()
        payload['dryrun_execution'] = self.dryrun_executor.payload() if self.dryrun_executor else {
            'enabled': False,
            'ready': False,
            'open_trades': [],
            'executions': [],
            'research': {},
        }
        payload['dryrun_execution']['intents'] = list(self._dryrun_intents)
        payload['dryrun_execution']['open_trade_intents'] = list(self._open_trade_intents)
        payload['prospective_v2'] = dict(self._v2_payload)
        return payload


__all__ = [
    'FreqtradeClient', 'FreqtradeClientError', 'FreqtradeDryRunExecutor', 'FreqtradeJournal',
    'FreqtradeObservationService', 'FreqtradeOpenTrade', 'FreqtradeOpportunity', 'FreqtradePairFrame',
    'FreqtradeTechnicalAssessment', 'FreqtradeProspectiveV2Research', 'V2_RESEARCH_VERSION', 'V2_RULE',
    'assess_frame', 'to_freqtrade_pair', 'to_raeved_symbol',
]


def _install_dashboard_extension() -> None:
    try:
        from ... import viability_ui as viability_module
        from ...execution_diagnostics_ui import execution_diagnostics_ui_injection
        from ...freqtrade_shadow_ui import freqtrade_shadow_ui_injection
        from ...freqtrade_ui import freqtrade_ui_injection
        from ...freqtrade_v2_ui import freqtrade_v2_ui_injection
    except Exception:
        return
    original = viability_module.viability_ui_injection
    if getattr(original, '_raeved_freqtrade_extended', False):
        return

    def combined_injection() -> str:
        return (
            original()
            + execution_diagnostics_ui_injection()
            + freqtrade_ui_injection()
            + freqtrade_shadow_ui_injection()
            + freqtrade_v2_ui_injection()
        )

    combined_injection._raeved_freqtrade_extended = True  # type: ignore[attr-defined]
    viability_module.viability_ui_injection = combined_injection


_install_dashboard_extension()
