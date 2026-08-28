import asyncio
from datetime import datetime, timezone

from ...config import get_settings
from ...paper import FuturesPaperExecutor
from ..coordination import evaluate_raeved_position_overlap
from .assessment import assess_frame
from .client import FreqtradeClient, FreqtradeClientError
from .journal import FreqtradeJournal
from .models import FreqtradeOpenTrade, FreqtradeOpportunity, FreqtradeTechnicalAssessment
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
        journal: FreqtradeJournal | None = None,
        persistence_enabled: bool = True,
    ) -> None:
        self.client = client
        self.paper = paper
        self.timeframe = str(timeframe or '5m')
        self.concurrency = max(1, min(int(concurrency), 12))
        self.minimum_stop_atr_multiple = max(0.0, float(minimum_stop_atr_multiple))
        self.journal = journal
        if self.journal is None and persistence_enabled:
            self.journal = FreqtradeJournal(get_settings().database_path)

        self.latest_opportunities: dict[str, FreqtradeOpportunity] = {}
        self.last_error: str | None = None
        self.last_status_error: str | None = None
        self.last_poll_error: str | None = None
        self.last_trade_state_error: str | None = None
        self.last_journal_error: str | None = None
        self.last_poll_at: datetime | None = None
        self.last_health: dict | None = None
        self.last_config: dict | None = None
        self.journal_summary: dict[str, int] = {
            'opportunities': 0,
            'intents': 0,
            'pending_intents': 0,
        }

    @property
    def configured(self) -> bool:
        return self.client.configured

    async def close(self) -> None:
        await self.client.close()

    def _refresh_last_error(self) -> None:
        errors = [
            self.last_status_error,
            self.last_trade_state_error,
            self.last_poll_error,
            self.last_journal_error,
        ]
        present = [value for value in errors if value]
        self.last_error = '; '.join(present) if present else None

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
        self.last_status_error = '; '.join(errors) if errors else None
        self._refresh_last_error()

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
            return result
        except (FreqtradeClientError, ValueError) as exc:
            self.last_poll_error = str(exc)
            self._refresh_last_error()
            return FreqtradeTechnicalAssessment(
                pair=to_freqtrade_pair(symbol),
                symbol=str(symbol).upper(),
                requested_side=str(side).upper(),
                alignment='unavailable',
                timeframe=self.timeframe,
                reason=f'Freqtrade assessment unavailable: {exc}',
            )

    async def poll_opportunities(self) -> list[FreqtradeOpportunity]:
        """Observe independent Freqtrade entries with two distinct overlap ledgers.

        Raeved paper/shadow overlap is advisory research context. A hard execution
        collision is derived only from Freqtrade's actual /status open-trade
        ledger. No trade is submitted by this service.
        """
        if not self.configured:
            self.latest_opportunities = {}
            return []

        self.last_poll_at = datetime.now(timezone.utc)
        try:
            pairs = await self.client.whitelist()
        except FreqtradeClientError as exc:
            self.last_poll_error = str(exc)
            self._refresh_last_error()
            return list(self.latest_opportunities.values())

        self.last_poll_error = None

        trade_state_verified = True
        open_trades: list[FreqtradeOpenTrade] = []
        try:
            open_trades = await self.client.status()
            self.last_trade_state_error = None
        except FreqtradeClientError as exc:
            # Continue observing technical signals, but do not mark them
            # externally eligible when the executable ledger cannot be verified.
            trade_state_verified = False
            self.last_trade_state_error = str(exc)

        open_by_pair: dict[str, FreqtradeOpenTrade] = {}
        for trade in open_trades:
            if trade.pair and trade.pair not in open_by_pair:
                open_by_pair[trade.pair] = trade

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

                research = evaluate_raeved_position_overlap(self.paper, symbol, side)
                collision = open_by_pair.get(pair)
                if not trade_state_verified:
                    eligible_external = False
                    collision_reason = (
                        'Freqtrade open-trade state could not be verified; external '
                        'execution eligibility is conservatively disabled.'
                    )
                elif collision is not None:
                    eligible_external = False
                    collision_reason = (
                        f'Freqtrade already has open trade {collision.trade_id or "unknown"} '
                        f'on {pair}; standard dry/live execution cannot open another '
                        'independent trade for the same pair.'
                    )
                else:
                    eligible_external = True
                    collision_reason = 'No open Freqtrade trade exists for this pair.'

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
                    coordination_state=research.state,
                    coordination_reason=research.reason,
                    research_same_direction_lots=research.same_direction_lots,
                    research_opposing_lots=research.opposing_lots,
                    execution_collision=collision is not None,
                    execution_collision_trade_id=collision.trade_id if collision else None,
                    execution_collision_side=collision.side if collision else 'NONE',
                    execution_collision_reason=collision_reason,
                    execution_state_verified=trade_state_verified,
                    eligible_external=eligible_external,
                )

        try:
            results = await asyncio.gather(*(inspect(pair) for pair in pairs))
        except FreqtradeClientError as exc:
            self.last_poll_error = str(exc)
            self._refresh_last_error()
            return list(self.latest_opportunities.values())

        opportunities = [item for item in results if item is not None]
        self.latest_opportunities = {item.key: item for item in opportunities}

        if self.journal is not None:
            try:
                for opportunity in opportunities:
                    await self.journal.upsert_opportunity(opportunity)
                    await self.journal.create_observed_intent(opportunity)
                self.journal_summary = await self.journal.summary()
                self.last_journal_error = None
            except Exception as exc:
                # Persistence failure must be visible but cannot mutate technical
                # assessment results or accidentally create an execution path.
                self.last_journal_error = f'Freqtrade journal persistence failed: {exc}'

        self._refresh_last_error()
        return opportunities

    def payload(self) -> dict:
        return {
            'configured': self.configured,
            'timeframe': self.timeframe,
            'last_poll_at': self.last_poll_at.isoformat() if self.last_poll_at else None,
            'last_error': self.last_error,
            'errors': {
                'status': self.last_status_error,
                'trade_state': self.last_trade_state_error,
                'poll': self.last_poll_error,
                'journal': self.last_journal_error,
            },
            'health': self.last_health,
            'config': self._safe_config_payload(),
            'journal': dict(self.journal_summary),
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
