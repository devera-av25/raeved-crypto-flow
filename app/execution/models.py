from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from ..execution_plan import PaperExecutionPlan
from ..models import Signal


ExecutionOrigin = Literal['raeved', 'freqtrade']
ExecutionMode = Literal['paper', 'shadow']
ExecutionStatus = Literal['executed', 'shadowed', 'blocked', 'rejected', 'failed']


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ExecutionIntent(BaseModel):
    """Durable description of one trade Raeved has authorized for execution.

    The intent captures the exact side and plan geometry that crossed Raeved's
    decision gates. Executors may consume the intent differently, but they must
    not silently change the trade thesis (asset or side).
    """

    id: str = Field(default_factory=lambda: str(uuid4()))
    origin: ExecutionOrigin
    signal_id: int | None = None
    signal_post_id: str | None = None
    username: str | None = None
    symbol: str
    side: Literal['LONG', 'SHORT']
    source_score: float | None = None
    viability_score: float | None = None
    reference_price: float = Field(gt=0)
    planned_entry_price: float = Field(gt=0)
    stop_loss: float = Field(gt=0)
    targets: list[float] = Field(default_factory=list)
    weighted_target_rr: float | None = None
    requested_leverage: float = Field(default=1.0, ge=1)
    decision_version: str = 'research-v1'
    has_image_evidence: bool = False
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime | None = None

    def expired(self, now: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        now = now or utc_now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        expiry = self.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc) >= expiry.astimezone(timezone.utc)


@dataclass(frozen=True)
class ExecutionContext:
    intent: ExecutionIntent
    signal: Signal
    execution_plan: PaperExecutionPlan
    market_price: float
    all_prices: dict[str, float]


@dataclass(frozen=True)
class ExecutionResult:
    intent_id: str
    adapter: str
    status: ExecutionStatus
    reason: str
    trade_id: str | None = None
    fill_price: float | None = None
