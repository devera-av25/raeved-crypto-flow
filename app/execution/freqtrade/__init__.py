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
        self._v2_payload = {
            'enabled': False,
            'version': V2_RESEARCH_VERSION,
            'rule': dict(V2_RULE),
            'summary': {},
            'by_underlying_mode': [],
            'recent': [],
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

    async def poll_opportunities(self):
        opportunities = await super().poll_opportunities()

        # Phase-6 V2 is intentionally captured before V1 authorization/execution
        # changes intent state. It never mutates Freqtrade or the V1 state machine.
        if self.v2_research is not None:
            try:
                await self.v2_research.capture(opportunities)
                await self.v2_research.manage_open()
                self._v2_payload = await self.v2_research.payload()
            except Exception as exc:
                self._v2_payload = {
                    'enabled': self.v2_research.enabled,
                    'version': V2_RESEARCH_VERSION,
                    'rule': dict(V2_RULE),
                    'summary': {},
                    'by_underlying_mode': [],
                    'recent': [],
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
                self._v2_payload = await self.v2_research.payload()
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
