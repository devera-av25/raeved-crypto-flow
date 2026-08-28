import copy

from ..paper import FuturesPaperExecutor
from ..store import Store
from .models import ExecutionContext, ExecutionResult


class PaperExecutionAdapter:
    """Current signal-isolated paper executor behind the shared execution API."""

    name = 'paper'

    def __init__(self, paper: FuturesPaperExecutor, store: Store) -> None:
        self.paper = paper
        self.store = store

    async def execute(self, context: ExecutionContext) -> ExecutionResult:
        execution_signal = context.signal.model_copy(update={'side': context.intent.side})
        previous_portfolio = copy.deepcopy(self.paper.portfolio)
        trade = self.paper.simulate(
            execution_signal,
            context.market_price,
            context.all_prices,
            execution_plan=context.execution_plan,
        )
        if not trade:
            return ExecutionResult(
                intent_id=context.intent.id,
                adapter=self.name,
                status='rejected',
                reason='paper portfolio rejected the authorized intent',
            )

        try:
            await self.store.save_trade_and_account_state(trade, self.paper.state_dump())
        except Exception:
            self.paper.portfolio = previous_portfolio
            raise

        return ExecutionResult(
            intent_id=context.intent.id,
            adapter=self.name,
            status='executed',
            reason='paper trade opened',
            trade_id=trade.id,
            fill_price=trade.fill_price,
        )
