import asyncio
from datetime import datetime, timezone

from ..coordination import evaluate_raeved_position_overlap
from ...paper import FuturesPaperExecutor
from .assessment import assess_frame
from .client import FreqtradeClient, FreqtradeClientError
from .models import FreqtradeOpportunity, FreqtradeTechnicalAssessment
from .symbols import to_freqtrade_pair, to_raeved_symbol


class FreqtradeObservationService:
    """Read Freqtrade strategy state without granting Raeved order authority."""

    def __init__(
        self,
        client: FreqtradeClient,
        paper: FuturesPaperExecutor,
        *,
        timeframe: str = '5m',
        concurrency: int = 4,
        minimum_stop_atr_multiple: float = 1.0,
    ) -> None:
        self.client = client
        self.paper = paper
        self.timeframe = str(timeframe or '5m')
        self.concurrency = max(1, min(int(concurrency), 12))
        self.minimum_stop_atr_multiple = max(0.0, float(minimum_stop_atr_multiple))
        self.latest_opportunities: dict[str, FreqtradeOpportunity] = {}
        self.last_error: str | None = None
        self.last_poll_at: datetime | None = None
        self.last_health: dict | None = None
        self.last_config: dict | None = None

    @property
    def configured(self) -> bool:
        return self.client.configured

    async def close(self) -> None:
        await self.client.close()

    async def refresh_status(self) -> None:
        """Refresh descriptive bot state without preventing opportunity polling."""
        if not self.configured:
            return
        errors: list[str] = []
        try:
            self.last_health = await self.client.health()
        except FreqtradeClientError as exc:
            errors.append(str(exc))
        try:
            self.last_config = await self.client.show_config()
        except FreqtradeClientError as exc:
            errors.append(str(exc))
        if errors:
            self.last_error = '; '.join(errors)

    async def _resolve_pair(self, symbol: str) -> str | None:
        wanted = str(symbol or '').upper()
        pairs = await self.client.whitelist()
        for pair in pairs:
            try:
                if to_raeved_symbol(pair) == wanted:
                    return pair
            except ValueError:
                continue
        candidate = to_freqtrade_pair(wanted)
        return candidate if candidate in pairs else None

    async def assess_raeved_plan(
        self,
        *,
        symbol: str,
        side: str,
        planned_entry_price: float,
        planned_stop_loss: float,
    ) -> FreqtradeTechnicalAssessment:
        if not self.configured:
            return FreqtradeTechnicalAssessment(
                pair=to_freqtrade_pair(symbol),
                symbol=str(symbol).upper(),
                requested_side=str(side).upper(),
                alignment='unavailable',
                timeframe=self.timeframe,
                reason='Freqtrade assessment is disabled or not configured.',
            )
        try:
            pair = await self._resolve_pair(symbol)
            if pair is None:
                return FreqtradeTechnicalAssessment(
                    pair=to_freqtrade_pair(symbol),
                    symbol=str(symbol).upper(),
                    requested_side=str(side).upper(),
                    alignment='unavailable',
                    timeframe=self.timeframe,
                    reason='The contract is not in Freqtrade current whitelist/analyzed pair set.',
                )
            frame = await self.client.pair_candles(pair, self.timeframe, limit=3)
            result = assess_frame(
                frame,
                requested_side=str(side).upper(),
                planned_entry_price=float(planned_entry_price),
                planned_stop_loss=float(planned_stop_loss),
                minimum_stop_atr_multiple=self.minimum_stop_atr_multiple,
            )
            self.last_error = None
            return result
        except (FreqtradeClientError, ValueError) as exc:
            self.last_error = str(exc)
            return FreqtradeTechnicalAssessment(
                pair=to_freqtrade_pair(symbol),
                symbol=str(symbol).upper(),
                requested_side=str(side).upper(),
                alignment='unavailable',
                timeframe=self.timeframe,
                reason=f'Freqtrade assessment unavailable: {exc}',
            )

    async def poll_opportunities(self) -> list[FreqtradeOpportunity]:
        """Observe independent Freqtrade entries and classify Raeved overlap.

        No trade is submitted. An active Freqtrade entry with no equivalent
        Raeved position is explicitly retained as externally eligible.
        """
        if not self.configured:
            self.latest_opportunities = {}
            return []

        try:
            pairs = await self.client.whitelist()
            semaphore = asyncio.Semaphore(self.concurrency)

            async def inspect(pair: str) -> FreqtradeOpportunity | None:
                async with semaphore:
                    try:
                        symbol = to_raeved_symbol(pair)
                    except ValueError:
                        return None
                    frame = await self.client.pair_candles(pair, self.timeframe, limit=2)
                    assessment = assess_frame(frame)
                    side = assessment.strategy_signal_side
                    if side not in {'LONG', 'SHORT'}:
                        return None
                    coordination = evaluate_raeved_position_overlap(self.paper, symbol, side)
                    candle_key = assessment.candle_at.isoformat() if assessment.candle_at else 'latest'
                    return FreqtradeOpportunity(
                        key=f'{pair}|{side}|{candle_key}',
                        pair=pair,
                        symbol=symbol,
                        side=side,
                        strategy=assessment.strategy,
                        timeframe=self.timeframe,
                        candle_at=assessment.candle_at,
                        close_price=assessment.close_price,
                        technical_strength=assessment.technical_strength,
                        coordination_state=coordination.state,
                        eligible_external=coordination.allow_new_external_position,
                        coordination_reason=coordination.reason,
                    )

            results = await asyncio.gather(*(inspect(pair) for pair in pairs))
            opportunities = [item for item in results if item is not None]
            self.latest_opportunities = {item.key: item for item in opportunities}
            self.last_poll_at = datetime.now(timezone.utc)
            self.last_error = None
            return opportunities
        except FreqtradeClientError as exc:
            self.last_error = str(exc)
            self.last_poll_at = datetime.now(timezone.utc)
            return list(self.latest_opportunities.values())

    def payload(self) -> dict:
        return {
            'configured': self.configured,
            'timeframe': self.timeframe,
            'last_poll_at': self.last_poll_at.isoformat() if self.last_poll_at else None,
            'last_error': self.last_error,
            'health': self.last_health,
            'config': self._safe_config_payload(),
            'opportunities': [
                item.model_dump(mode='json')
                for item in sorted(
                    self.latest_opportunities.values(),
                    key=lambda value: value.detected_at,
                    reverse=True,
                )
            ],
        }

    def _safe_config_payload(self) -> dict | None:
        if not self.last_config:
            return None
        allowed = {
            'version', 'api_version', 'dry_run', 'trading_mode', 'margin_mode',
            'short_allowed', 'stake_currency', 'max_open_trades', 'timeframe',
            'strategy', 'state', 'runmode', 'position_adjustment_enable',
            'force_entry_enable',
        }
        payload = {key: value for key, value in self.last_config.items() if key in allowed}
        exchange = self.last_config.get('exchange')
        if isinstance(exchange, str):
            payload['exchange'] = exchange
        elif isinstance(exchange, dict) and exchange.get('name'):
            payload['exchange'] = {'name': exchange['name']}
        return payload
