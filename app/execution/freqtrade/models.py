from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


TechnicalSide = Literal['LONG', 'SHORT', 'NONE']
TechnicalAlignment = Literal['confirm', 'neutral', 'conflict', 'adjust', 'unavailable']


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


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
        return cls(
            pair=str(payload.get('pair') or ''),
            timeframe=str(payload.get('timeframe') or ''),
            strategy=str(payload.get('strategy') or '') or None,
            columns=columns,
            rows=rows,
            last_analyzed=_parse_datetime(payload.get('last_analyzed')),
        )

    @property
    def latest(self) -> dict[str, Any] | None:
        return self.rows[-1] if self.rows else None


class FreqtradeOpenTrade(BaseModel):
    trade_id: str
    pair: str
    side: TechnicalSide = 'NONE'
    is_open: bool = True
    enter_tag: str | None = None
    open_rate: float | None = None
    current_rate: float | None = None
    amount: float | None = None
    stake_amount: float | None = None
    leverage: float | None = None
    profit_ratio: float | None = None
    profit_abs: float | None = None
    stop_loss_abs: float | None = None
    liquidation_price: float | None = None
    open_date: datetime | None = None
    open_fill_date: datetime | None = None
    close_rate: float | None = None
    close_date: datetime | None = None
    exit_reason: str | None = None
    has_open_orders: bool = False

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> 'FreqtradeOpenTrade':
        raw_direction = str(payload.get('trade_direction') or payload.get('direction') or payload.get('side') or '').strip().lower()
        if raw_direction in {'short', 'sell'} or payload.get('is_short') is True:
            side: TechnicalSide = 'SHORT'
        elif raw_direction in {'long', 'buy'} or payload.get('is_short') is False:
            side = 'LONG'
        else:
            side = 'NONE'
        return cls(
            trade_id=str(payload.get('trade_id', payload.get('id', ''))),
            pair=str(payload.get('pair') or ''),
            side=side,
            is_open=bool(payload.get('is_open', True)),
            enter_tag=str(payload.get('enter_tag')) if payload.get('enter_tag') is not None else None,
            open_rate=_optional_float(payload.get('open_rate')),
            current_rate=_optional_float(payload.get('current_rate')),
            amount=_optional_float(payload.get('amount')),
            stake_amount=_optional_float(payload.get('stake_amount')),
            leverage=_optional_float(payload.get('leverage')),
            profit_ratio=_optional_float(payload.get('profit_ratio')),
            profit_abs=_optional_float(payload.get('profit_abs')),
            stop_loss_abs=_optional_float(payload.get('stop_loss_abs')),
            liquidation_price=_optional_float(payload.get('liquidation_price')),
            open_date=_parse_datetime(payload.get('open_date') or payload.get('open_date_utc')),
            open_fill_date=_parse_datetime(payload.get('open_fill_date') or payload.get('open_fill_date_utc')),
            close_rate=_optional_float(payload.get('close_rate')),
            close_date=_parse_datetime(payload.get('close_date') or payload.get('close_date_utc')),
            exit_reason=str(payload.get('exit_reason')) if payload.get('exit_reason') is not None else None,
            has_open_orders=bool(payload.get('has_open_orders', False)),
        )


class FreqtradeTechnicalAssessment(BaseModel):
    pair: str
    symbol: str
    requested_side: TechnicalSide = 'NONE'
    strategy_signal_side: TechnicalSide = 'NONE'
    trend_side: TechnicalSide = 'NONE'
    signal_class: str = 'none'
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
    signal_class: str = 'unknown'
    strategy: str | None = None
    timeframe: str
    candle_at: datetime | None = None
    detected_at: datetime = Field(default_factory=utc_now)
    close_price: float | None = None
    technical_strength: float | None = Field(default=None, ge=0, le=100)
    indicators: dict[str, Any] = Field(default_factory=dict)
    coordination_state: str
    coordination_reason: str
    research_same_direction_lots: int = 0
    research_opposing_lots: int = 0
    execution_collision: bool = False
    execution_collision_trade_id: str | None = None
    execution_collision_side: TechnicalSide = 'NONE'
    execution_collision_reason: str = ''
    execution_state_verified: bool = True
    eligible_external: bool


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
