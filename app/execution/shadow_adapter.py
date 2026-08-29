from ..store import Store
from .diagnostics import record_execution_diagnostic
from .models import ExecutionContext, ExecutionResult


class ShadowExecutionAdapter:
    """Record a frozen plan lifecycle without consuming paper capital."""

    name = 'shadow'

    def __init__(self, store: Store) -> None:
        self.store = store

    async def execute(self, context: ExecutionContext) -> ExecutionResult:
        signal_id = context.intent.signal_id
        if signal_id is None:
            return ExecutionResult(
                intent_id=context.intent.id,
                adapter=self.name,
                status='rejected',
                reason='shadow lifecycle requires a persisted Raeved signal id',
            )
        try:
            await self.store.create_shadow_plan(
                signal_id,
                context.intent.symbol,
                context.intent.side,
                context.execution_plan.model_dump(),
            )
        except Exception as exc:
            await record_execution_diagnostic(
                self.store,
                signal_id,
                status='failed',
                stage='shadow_adapter',
                reason=f'shadow lifecycle persistence failed: {exc}',
                terminal=False,
            )
            raise
        await record_execution_diagnostic(
            self.store,
            signal_id,
            status='shadowed',
            stage='shadow_adapter',
            reason='frozen shadow lifecycle recorded',
            terminal=True,
            details={
                'symbol': context.intent.symbol,
                'side': context.intent.side,
            },
        )
        return ExecutionResult(
            intent_id=context.intent.id,
            adapter=self.name,
            status='shadowed',
            reason='frozen shadow lifecycle recorded',
        )
