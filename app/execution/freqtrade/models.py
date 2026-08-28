from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


TechnicalSide = Literal['LONG', 'SHORT', 'NONE']
TechnicalAlignment = Literal['confirm', 'neutral', 'conflict', 'adjust', 'unavailable']


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class FreqtradePairFrame(BaseModel):
    pair: str
    timeframe: str
    strategy: str | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    last_analyzed: datetime | None = None

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> 'FreqtradePairFrame':
        columns = [str(value) for value in payload.get('columns') or []]
        raw_data = payload.get('data') or []
        rows: list[dict[str, Any]] = []
        if isinstance(raw_data, list):
            for item in raw_data:
                if isinstance(item, dict):
                    rows.append(dict(item))
                elif isinstance(item, list) and columns:
                    rows.append({column: item[index] if index < len(item) else None for index, column in enumerate(columns)})

        last_analyzed = payload.get('last_analyzed')
        parsed_last: datetime | None = None
        if isinstance(last_analyzed, datetime):
            parsed_last = last_analyzed
        elif isinstance(last_analyzed, str) and last_analyzed:
            try:
                parsed_last = datetime.fromisoformat(last_analyzed.replace('Z', '+00:00'))
            except ValueError:
                parsed_last = None
        if parsed_last is not None and parsed_last.tzinfo is None:
            parsed_last = parsed_last.replace(tzinfo=timezone.utc)

        return cls(
            pair=str(payload.get('pair') or ''),
            timeframe=str(payload.get('timeframe') or ''),
            strategy=str(payload.get('strategy') or '') or None,
            columns=columns,
            rows=rows,
            last_analyzed=parsed_last,
        )

    @property
    def latest(self) -> dict[str, Any] | None:
        return self.rows[-1] if self.rows else None


class FreqtradeTechnicalAssessment(BaseModel):
    pair: str
    symbol: str
    requested_side: TechnicalSide = 'NONE'
    strategy_signal_side: TechnicalSide = 'NONE'
    trend_side: TechnicalSide = 'NONE'
    alignment: TechnicalAlignment
    technical_strength: float | None = Field(default=None, ge=0, le=100)
    close_price: float | None = None
    candle_at: datetime | None = None
    strategy: str | None = None
    timeframe: str | None = None
    proposed_entry_price: float | None = None
    proposed_stop_loss: float | None = None
    indicators: dict[str, Any] = Field(default_factory=dict)
    reason: str


class FreqtradeOpportunity(BaseModel):
    key: str
    pair: str
    symbol: str
    side: Literal['LONG', 'SHORT']
    strategy: str | None = None
    timeframe: str
    candle_at: datetime | None = None
    detected_at: datetime = Field(default_factory=utc_now)
    close_price: float | None = None
    technical_strength: float | None = Field(default=None, ge=0, le=100)
    coordination_state: str
    eligible_external: bool
    coordination_reason: str
