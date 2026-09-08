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
    media_type: str | None = None
    media_urls: list[str] = Field(default_factory=list)


class ImageEvidence(BaseModel):
    """Facts visibly extracted from one image attached to a Threads post."""

    media_url: str
    sha256: str
    visible_text: str = ''
    assets: list[str] = Field(default_factory=list)
    direction: Literal['bullish', 'bearish', 'neutral'] = 'neutral'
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
    extraction_confidence: float = Field(default=0, ge=0, le=1)


class MarketSnapshot(BaseModel):
    symbol: str
    price: float
    event_time: datetime = Field(default_factory=utc_now)


class TradePlanExtraction(BaseModel):
    """Source-authored setup facts extracted from Threads text and image evidence."""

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
    assets: list[str] = Field(default_factory=list)
    event_type: str = 'other'
    direction: Literal['bullish', 'bearish', 'neutral'] = 'neutral'
    impact: float = Field(default=0, ge=0, le=1)
    confidence: float = Field(default=0, ge=0, le=1)
    urgency: float = Field(default=0, ge=0, le=1)
    risk: float = Field(default=1, ge=0, le=1)
    requires_verification: bool = False
    trade_plan: TradePlanExtraction = Field(default_factory=TradePlanExtraction)


class EvidenceSnippet(BaseModel):
    claim: str
    text: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class SignalEvidence(BaseModel):
    asset: list[EvidenceSnippet] = Field(default_factory=list)
    direction: list[EvidenceSnippet] = Field(default_factory=list)
    plan: list[EvidenceSnippet] = Field(default_factory=list)
    image: list[ImageEvidence] = Field(default_factory=list)


class Signal(BaseModel):
    """Lightweight interpreted signal used only for provenance/evidence helpers."""

    post_id: str
    username: str
    symbol: str
    side: Literal['LONG', 'SHORT', 'NONE']
    score: float = 0
    reason: str = ''
    analysis: AIAnalysis
    evidence: SignalEvidence = Field(default_factory=SignalEvidence)
    created_at: datetime = Field(default_factory=utc_now)


class RuntimeSettingsUpdate(BaseModel):
    threads_poll_seconds: int | None = Field(default=None, ge=5, le=3600)
    threads_poll_concurrency: int | None = Field(default=None, ge=1, le=12)
    threads_fetch_limit: int | None = Field(default=None, ge=1, le=50)
    threads_max_post_age_seconds: int | None = Field(default=None, ge=0, le=7 * 86400)
    threads_watchlist: list[str] | None = None
    paper_trading_enabled: bool | None = None
    paper_initial_balance: float | None = Field(default=None, gt=0)
    paper_margin_pct: float | None = Field(default=None, gt=0, le=100)
    paper_max_exposure_pct: float | None = Field(default=None, gt=0, le=100)
    paper_leverage: int | None = Field(default=None, ge=1, le=50)
    paper_max_open: int | None = Field(default=None, ge=0, le=1000)
    paper_fee_rate_pct: float | None = Field(default=None, ge=0.0, le=5.0)
    paper_force_tp_enabled: bool | None = None
    paper_force_tp_pct: float | None = Field(default=None, gt=0, le=10000)
    paper_force_tp_mode: Literal['roe', 'price'] | None = None


class SignalStatusUpdate(BaseModel):
    status: Literal['unreviewed', 'traded', 'ignored']


class ManualTradeUpdate(BaseModel):
    state: Literal['open', 'closed']
    close_reason: Literal[
        'TP',
        'SL',
        'manual_time',
        'manual_risk',
        'manual_signal_invalidated',
        'manual_non_specified',
        'manual_other',
    ] | None = None
