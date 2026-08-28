from dataclasses import dataclass
from datetime import datetime

from ..execution_plan import PaperExecutionPlan
from ..models import Signal
from ..paper import FuturesPaperExecutor
from ..store import Store
from .models import ExecutionIntent, ExecutionMode


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    terminal: bool
    reason: str
    intent: ExecutionIntent | None = None


class ExecutionPolicy:
    """Final Raeved authorization gates before an executor sees a trade.

    Market/source viability remains upstream. This policy owns execution-only
    controls that should apply consistently regardless of which executor is
    ultimately attached (paper now, Freqtrade later).
    """

    def __init__(
        self,
        store: Store,
        paper: FuturesPaperExecutor,
        *,
        starting_cash_usdt: float,
        max_daily_loss_pct: float,
        image_execution_enabled: bool,
    ) -> None:
        self.store = store
        self.paper = paper
        self.starting_cash_usdt = float(starting_cash_usdt)
        self.max_daily_loss_pct = float(max_daily_loss_pct)
        self.image_execution_enabled = bool(image_execution_enabled)

    async def authorize_raeved(
        self,
        *,
        mode: ExecutionMode,
        signal_id: int,
        signal: Signal,
        side: str,
        execution_plan: PaperExecutionPlan,
        reference_price: float,
        viability_score: float,
        all_prices: dict[str, float],
        has_image_evidence: bool,
        requested_leverage: float,
        now: datetime,
        expires_at: datetime | None = None,
    ) -> AuthorizationDecision:
        side = str(side or '').upper()
        if side not in {'LONG', 'SHORT'}:
            return AuthorizationDecision(False, True, 'unsupported execution side')
        if not execution_plan.valid:
            return AuthorizationDecision(False, False, 'execution plan is invalid')

        if has_image_evidence and not self.image_execution_enabled:
            return AuthorizationDecision(
                False,
                True,
                'image-derived execution remains disabled; research decision retained only',
            )

        # Shadow lifecycle tracking carries no portfolio capital, so account
        # drawdown must not prevent research observation. Capital-bearing
        # executors pass through this gate.
        if mode == 'paper':
            equity = self.paper.portfolio.equity(all_prices)
            if await self.store.daily_loss_limit_reached(
                equity,
                self.starting_cash_usdt,
                self.max_daily_loss_pct,
                now,
            ):
                return AuthorizationDecision(
                    False,
                    False,
                    'daily-loss circuit breaker is active',
                )

        intent = ExecutionIntent(
            origin='raeved',
            signal_id=signal_id,
            signal_post_id=signal.post_id,
            username=signal.username,
            symbol=signal.symbol,
            side=side,
            source_score=float(signal.score),
            viability_score=float(viability_score),
            reference_price=float(reference_price),
            planned_entry_price=float(execution_plan.entry_price),
            stop_loss=float(execution_plan.stop_loss),
            targets=[float(value) for value in execution_plan.targets],
            weighted_target_rr=(
                float(execution_plan.weighted_target_rr)
                if execution_plan.weighted_target_rr is not None
                else None
            ),
            requested_leverage=max(1.0, float(requested_leverage)),
            has_image_evidence=bool(has_image_evidence),
            created_at=now,
            expires_at=expires_at,
        )
        return AuthorizationDecision(True, False, 'authorized', intent)
