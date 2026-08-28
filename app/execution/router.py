from .models import ExecutionContext, ExecutionMode, ExecutionResult
from .paper_adapter import PaperExecutionAdapter
from .shadow_adapter import ShadowExecutionAdapter


class ExecutionRouter:
    """Route authorized intents to an executor without coupling callers to it.

    Freqtrade will be added as another adapter. Keeping routing explicit now
    lets the current paper/shadow modes preserve behavior while establishing a
    stable integration boundary for external execution later.
    """

    def __init__(
        self,
        paper: PaperExecutionAdapter,
        shadow: ShadowExecutionAdapter,
    ) -> None:
        self.adapters = {
            'paper': paper,
            'shadow': shadow,
        }

    async def execute(self, context: ExecutionContext, mode: ExecutionMode) -> ExecutionResult:
        adapter = self.adapters.get(mode)
        if adapter is None:
            return ExecutionResult(
                intent_id=context.intent.id,
                adapter=str(mode),
                status='rejected',
                reason=f'unsupported execution mode: {mode}',
            )
        return await adapter.execute(context)
