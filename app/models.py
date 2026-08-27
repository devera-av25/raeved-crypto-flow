from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SocialPost(BaseModel):
    id: str
    username: str
    text: str
    created_at: datetime
    detected_at: datetime = Field(default_factory=utc_now)
    url: str | None = None


class MarketSnapshot(BaseModel):
    symbol: str
    price: float
    event_time: datetime = Field(default_factory=utc_now)


class TradePlanExtraction(BaseModel):
    """Structured source-authored futures setup extracted by the LLM.

    These fields are semantic extraction only. Raeved still verifies extracted
    values against the source text and applies deterministic market/risk gates
    before anything can become a paper execution.
    """

    entries: list[float] = Field(default_factory=list)
    entry_low: float | None = Field(default=None, gt=0)
    entry_high: float | None = Field(default=None, gt=0)
    entry_kind: Literal[
        'explicit_entry',
        'entry_zone',
        'entry_ladder',
        'buy_sell_zone',
        'side_price_shorthand',
        'market_now',
        'trigger',
        'none',
    ] = 'none'
    targets: list[float] = Field(default_factory=list)
    stop_loss: float | None = Field(default=None, gt=0)
    source_leverage_min: float | None = Field(default=None, gt=0)
    source_leverage_max: float | None = Field(default=None, gt=0)
    margin_mode: Literal['cross', 'isolated', 'unspecified'] = 'unspecified'


class AIAnalysis(BaseModel):
    relevant: bool = False
    assets: list[str] = []
    event_type: str = 'other'
    direction: Literal['bullish', 'bearish', 'neutral'] = 'neutral'
    impact: float = Field(default=0, ge=0, le=1)
    confidence: float = Field(default=0, ge=0, le=1)
    urgency: float = Field(default=0, ge=0, le=1)
    risk: float = Field(default=1, ge=0, le=1)
    requires_verification: bool = False
    trade_plan: TradePlanExtraction = Field(default_factory=TradePlanExtraction)


class Signal(BaseModel):
    post_id: str
    username: str
    symbol: str
    side: Literal['LONG', 'SHORT', 'NONE']
    score: float
    reason: str
    analysis: AIAnalysis
    created_at: datetime = Field(default_factory=utc_now)


class PaperTrade(BaseModel):
    id: str
    signal_post_id: str
    symbol: str
    side: Literal['LONG', 'SHORT']
    quantity: float
    signal_price: float
    fill_price: float
    fee_usdt: float
    notional_usdt: float
    created_at: datetime = Field(default_factory=utc_now)


class PaperExit(BaseModel):
    """A TP/SL reduction of one signal-attributed paper lot."""

    id: str
    parent_trade_id: str
    signal_post_id: str
    username: str
    symbol: str
    position_side: Literal['LONG', 'SHORT']
    quantity: float
    trigger_type: Literal['TP', 'SL']
    trigger_index: int | None = None
    trigger_price: float
    fill_price: float
    fee_usdt: float
    realized_pnl_usdt: float
    created_at: datetime = Field(default_factory=utc_now)


class RuntimeSettingsUpdate(BaseModel):
    """Settings that are safe to update while the paper-only app is running."""

    min_source_score: float | None = Field(default=None, ge=0, le=100)
    # Backwards-compatible name for the dynamic market-viability threshold.
    min_signal_score: float | None = Field(default=None, ge=0, le=100)
    # Minimum reward:risk to the first remaining TP after the actual paper fill.
    min_execution_rr: float | None = Field(default=None, ge=0, le=10)
    max_position_pct: float | None = Field(default=None, gt=0, le=0.50)
    max_asset_exposure_pct: float | None = Field(default=None, gt=0, le=1.0)
    paper_fee_rate: float | None = Field(default=None, ge=0, le=0.05)
    paper_slippage_rate: float | None = Field(default=None, ge=0, le=0.05)
    paper_leverage: float | None = Field(default=None, ge=1, le=20)
    threads_poll_seconds: int | None = Field(default=None, ge=5, le=3600)
    threads_fetch_limit: int | None = Field(default=None, ge=1, le=50)
    # Sole post-age freshness gate for both ingestion and execution consideration.
    threads_max_post_age_seconds: int | None = Field(default=None, ge=0, le=86400)
    threads_watchlist: list[str] | None = None
    analytics_snapshot_seconds: int | None = Field(default=None, ge=5, le=300)
    entry_max_deviation_pct: float | None = Field(default=None, ge=0, le=0.25)
