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


class Signal(BaseModel):
    post_id: str
    username: str
    symbol: str
    side: Literal['BUY', 'SELL', 'NONE']
    score: float
    reason: str
    analysis: AIAnalysis
    created_at: datetime = Field(default_factory=utc_now)


class PaperTrade(BaseModel):
    id: str
    signal_post_id: str
    symbol: str
    side: Literal['BUY', 'SELL']
    quantity: float
    signal_price: float
    fill_price: float
    fee_usdt: float
    notional_usdt: float
    created_at: datetime = Field(default_factory=utc_now)
