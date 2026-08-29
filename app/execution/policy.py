from dataclasses import dataclass
from datetime import datetime

from ..execution_plan import PaperExecutionPlan
from ..models import Signal
from ..paper import FuturesPaperExecutor
from ..store import Store
from .diagnostics import record_execution_diagnostic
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

    async def _record(
        self,
        signal_id: int,
        *,
        status: str,
        reason: str,
        terminal: bool,
        details: dict | None = None,
    ) -> None:
        await record_execution_diagnostic(
            self.store,
            signal_id,
            status=status,
            stage='execution_policy',
            reason=reason,
            terminal=terminal,
            details=details,
        )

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
            reason = 'unsupported execution side'
            await self._record(signal_id, status='blocked', reason=reason, terminal=True)
            return AuthorizationDecision(False, True, reason)
        if not execution_plan.valid:
            reason = 'execution plan is invalid'
            await self._record(signal_id, status='blocked', reason=reason, terminal=False)
            return AuthorizationDecision(False, False, reason)

        if has_image_evidence and not self.image_execution_enabled:
            reason = 'image-derived execution remains disabled; research decision retained only'
            await self._record(
                signal_id,
                status='research_only',
                reason=reason,
                terminal=True,
                details={
                    'has_image_evidence': True,
                    'image_execution_enabled': False,
                },
            )
            return AuthorizationDecision(False, True, reason)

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
                reason = 'daily-loss circuit breaker is active'
                await self._record(
                    signal_id,
                    status='blocked',
                    reason=reason,
                    terminal=False,
                    details={
                        'equity_usdt': equity,
                        'max_daily_loss_pct': self.max_daily_loss_pct,
                    },
                )
                return AuthorizationDecision(False, False, reason)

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
        await self._record(
            signal_id,
            status='authorized',
            reason='all execution-policy gates passed',
            terminal=False,
            details={
                'mode': mode,
                'viability_score': float(viability_score),
                'planned_entry_price': float(execution_plan.entry_price),
                'stop_loss': float(execution_plan.stop_loss),
                'targets': [float(value) for value in execution_plan.targets],
            },
        )
        return AuthorizationDecision(True, False, 'authorized', intent)
