import logging

from ..config import get_settings
from .freqtrade.journal import FreqtradeJournal
from .freqtrade.symbols import to_freqtrade_pair
from .models import ExecutionContext, ExecutionMode, ExecutionResult
from .paper_adapter import PaperExecutionAdapter
from .shadow_adapter import ShadowExecutionAdapter

log = logging.getLogger(__name__)


class ExecutionRouter:
    """Route paper/shadow execution and optionally journal Raeved-authorized dry-run intents."""

    def __init__(self, paper: PaperExecutionAdapter, shadow: ShadowExecutionAdapter) -> None:
        self.adapters = {'paper': paper, 'shadow': shadow}
        settings = get_settings()
        self.external_journal = FreqtradeJournal(settings.database_path) if settings.freqtrade_dryrun_execution_enabled else None
        self.external_risk_usdt = max(.01, float(settings.freqtrade_dryrun_risk_budget_usdt))
        self.external_leverage = max(1., float(settings.freqtrade_dryrun_leverage))

    async def execute(self, context: ExecutionContext, mode: ExecutionMode) -> ExecutionResult:
        adapter = self.adapters.get(mode)
        if adapter is None:
            return ExecutionResult(context.intent.id, str(mode), 'rejected', f'unsupported execution mode: {mode}')
        result = await adapter.execute(context)
        if self.external_journal and mode == 'paper' and result.status == 'executed' and context.intent.origin == 'raeved':
            try:
                await self._mirror(context, result)
            except Exception:
                log.exception('Failed to mirror Raeved intent into Freqtrade dry-run journal')
        return result

    async def _mirror(self, context: ExecutionContext, result: ExecutionResult) -> None:
        intent = context.intent
        key = intent.signal_id if intent.signal_id is not None else intent.signal_post_id or intent.id
        await self.external_journal.create_intent(
            idempotency_key=f'raeved-authorized:{key}:{intent.decision_version}',
            origin='raeved', signal_id=intent.signal_id, symbol=intent.symbol,
            pair=to_freqtrade_pair(intent.symbol), side=intent.side,
            reference_entry=float(intent.planned_entry_price), stop_loss=float(intent.stop_loss),
            targets=[float(x) for x in intent.targets], weighted_rr=intent.weighted_target_rr,
            risk_budget_usdt=self.external_risk_usdt, requested_leverage=self.external_leverage,
            decision={
                'authorization': 'raeved-paper-policy', 'source_score': intent.source_score,
                'viability_score': intent.viability_score, 'paper_trade_id': result.trade_id,
                'paper_fill_price': result.fill_price, 'decision_version': intent.decision_version,
            }, state='authorized', expires_at=intent.expires_at,
        )
