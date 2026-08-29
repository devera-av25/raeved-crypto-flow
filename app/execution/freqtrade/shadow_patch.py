from datetime import datetime, timezone
from typing import Any

from .client import FreqtradeClientError
from .executor import FreqtradeDryRunExecutor
from .shadow_research import FreqtradeResearchSummary, FreqtradeShadowResearch


def install_shadow_research_patch() -> None:
    """Add research shadowing without changing native mutation methods."""
    original_init = FreqtradeDryRunExecutor.__init__
    if getattr(original_init, '_raeved_shadow_research', False):
        return

    def init_with_shadow(
        self: FreqtradeDryRunExecutor,
        *args,
        shadow_duplicate_research_enabled: bool = True,
        **kwargs,
    ) -> None:
        original_init(self, *args, **kwargs)
        self.shadow_duplicate_research_enabled = bool(shadow_duplicate_research_enabled)
        self.shadow_research = FreqtradeShadowResearch(
            self.client,
            self.journal,
            self.store.path,
            enabled=self.shadow_duplicate_research_enabled,
            timeframe=self.timeframe,
            min_strength=self.min_strength,
            stop_atr_multiple=self.stop_atr,
            take_profit_rr=self.tp_rr,
            risk_budget_usdt=self.risk_budget,
            max_stake_usdt=self.max_stake,
            leverage=self.leverage,
            intent_max_age_seconds=self.max_age,
        )
        self.research_summary = FreqtradeResearchSummary(self.store.path)
        self.latest_shadow_error = None

    async def snapshot_with_shadow(self: FreqtradeDryRunExecutor, trades) -> None:
        self.latest_trades = [t.model_dump(mode='json') for t in trades]
        native = await self.store.list_recent(150)
        for row in native:
            row.setdefault('execution_mode', 'native')
        shadow = await self.shadow_research.list_recent(limit=150) if self.shadow_duplicate_research_enabled else []
        combined = native + shadow
        combined.sort(key=lambda row: str(row.get('updated_at') or ''), reverse=True)
        self.latest_executions = combined[:250]
        self.latest_research = await self.research_summary.summarize()

    async def tick_with_shadow(self: FreqtradeDryRunExecutor, opportunities) -> None:
        self.last_run_at = datetime.now(timezone.utc)
        if not self.enabled:
            self.ready = False
            await snapshot_with_shadow(self, [])
            return

        try:
            config = await self.client.show_config() or {}
            config_reason = self._config_block_reason(config)
            self.ready = config_reason is None

            if config_reason:
                self.last_error = config_reason
                try:
                    open_trades = await self.client.status()
                except Exception:
                    open_trades = []
                if self.auto_authorize and self.shadow_duplicate_research_enabled:
                    try:
                        await self.shadow_research.capture_blocked(
                            opportunities,
                            open_pairs={t.pair for t in open_trades},
                            native_reserved_pairs=set(),
                            native_slots=0,
                            global_block_reason=config_reason,
                        )
                    except Exception as exc:
                        self.latest_shadow_error = f'FT shadow capture failed: {exc}'
                try:
                    await self.shadow_research.manage_open()
                    if self.shadow_research.last_error:
                        self.latest_shadow_error = self.shadow_research.last_error
                except Exception as exc:
                    self.latest_shadow_error = f'FT shadow scoring failed: {exc}'
                await snapshot_with_shadow(self, open_trades)
                return

            try:
                open_trades = await self.client.status()
            except FreqtradeClientError as exc:
                # Native state is unknown, so native execution stays fail-closed.
                # The technical observation itself is still valuable and can be
                # captured safely as mutation-free shadow research.
                self.ready = False
                self.last_error = f'Freqtrade native state unavailable: {exc}'
                if self.auto_authorize and self.shadow_duplicate_research_enabled:
                    try:
                        await self.shadow_research.capture_blocked(
                            opportunities,
                            open_pairs=set(),
                            native_reserved_pairs=set(),
                            native_slots=0,
                            global_block_reason=self.last_error,
                        )
                    except Exception as shadow_exc:
                        self.latest_shadow_error = f'FT shadow capture failed: {shadow_exc}'
                try:
                    await self.shadow_research.manage_open()
                except Exception as shadow_exc:
                    self.latest_shadow_error = f'FT shadow scoring failed: {shadow_exc}'
                await snapshot_with_shadow(self, [])
                return

            await self._reconcile_existing(open_trades)

            if self.auto_authorize:
                active_native = await self.store.list_active(500)
                native_reserved_pairs = {
                    str(row.get('pair'))
                    for row in active_native
                    if row.get('pair') and row.get('status') in {'ready', 'submitting', 'error'}
                }
                pending_native = sum(
                    1 for row in active_native
                    if row.get('status') in {'ready', 'submitting', 'error'}
                )
                native_slots = max(0, self.max_concurrent - len(open_trades) - pending_native)
                if self.shadow_duplicate_research_enabled:
                    try:
                        await self.shadow_research.capture_blocked(
                            opportunities,
                            open_pairs={t.pair for t in open_trades},
                            native_reserved_pairs=native_reserved_pairs,
                            native_slots=native_slots,
                        )
                        self.latest_shadow_error = None
                    except Exception as exc:
                        # Shadow observability must never prevent native dry-run.
                        self.latest_shadow_error = f'FT shadow capture failed: {exc}'
                await self._authorize_opportunities(opportunities, open_trades)

            await self._submit_pending(open_trades)
            open_trades = await self.client.status()
            await self._reconcile_existing(open_trades)
            await self._manage_exits(open_trades)

            if self.shadow_duplicate_research_enabled:
                try:
                    await self.shadow_research.manage_open()
                    if self.shadow_research.last_error:
                        self.latest_shadow_error = self.shadow_research.last_error
                except Exception as exc:
                    self.latest_shadow_error = f'FT shadow scoring failed: {exc}'

            self.last_error = None
            await snapshot_with_shadow(self, await self.client.status())
        except Exception as exc:
            self.last_error = f'Freqtrade dry-run executor failed: {exc}'
            try:
                if self.shadow_duplicate_research_enabled:
                    await self.shadow_research.manage_open()
            except Exception as shadow_exc:
                self.latest_shadow_error = f'FT shadow scoring failed: {shadow_exc}'
            try:
                await snapshot_with_shadow(self, await self.client.status())
            except Exception:
                try:
                    await snapshot_with_shadow(self, [])
                except Exception:
                    pass

    original_payload = FreqtradeDryRunExecutor.payload

    def payload_with_shadow(self: FreqtradeDryRunExecutor) -> dict[str, Any]:
        payload = original_payload(self)
        payload['shadow_duplicate_research_enabled'] = bool(self.shadow_duplicate_research_enabled)
        payload['shadow_error'] = self.latest_shadow_error
        payload['shadow_open'] = sum(
            1 for row in self.latest_executions
            if row.get('execution_mode') == 'shadow' and row.get('status') == 'open'
        )
        return payload

    init_with_shadow._raeved_shadow_research = True  # type: ignore[attr-defined]
    FreqtradeDryRunExecutor.__init__ = init_with_shadow  # type: ignore[assignment]
    FreqtradeDryRunExecutor.tick = tick_with_shadow  # type: ignore[assignment]
    FreqtradeDryRunExecutor._snapshot = snapshot_with_shadow  # type: ignore[assignment]
    FreqtradeDryRunExecutor.payload = payload_with_shadow  # type: ignore[assignment]


install_shadow_research_patch()
