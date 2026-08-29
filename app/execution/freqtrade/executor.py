from datetime import datetime, timedelta, timezone
from typing import Any

from .assessment import assess_frame
from .client import FreqtradeClient, FreqtradeClientError
from .dryrun_store import FreqtradeDryRunStore
from .journal import FreqtradeJournal
from .models import FreqtradeOpenTrade, FreqtradeOpportunity


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        out = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return out.replace(tzinfo=timezone.utc) if out.tzinfo is None else out.astimezone(timezone.utc)


def _intent_id_from_tag(tag: str | None) -> str | None:
    value = str(tag or '')
    prefix = 'raeved-intent:'
    return value[len(prefix):] if value.startswith(prefix) else None


class FreqtradeDryRunExecutor:
    """Raeved-controlled Freqtrade dry-run executor and Phase-5 research cohort."""

    def __init__(
        self,
        client: FreqtradeClient,
        journal: FreqtradeJournal,
        database_path: str,
        *,
        enabled: bool = False,
        auto_authorize: bool = True,
        min_strength: float = 80,
        risk_budget_usdt: float = 10,
        max_stake_usdt: float = 100,
        leverage: float = 1,
        stop_atr_multiple: float = 1,
        take_profit_rr: float = 2,
        retry_delay_seconds: int = 30,
        max_submit_attempts: int = 2,
        intent_max_age_seconds: int = 300,
        max_concurrent_trades: int = 20,
        reserved_freqtrade_slots: int = 10,
        timeframe: str = '5m',
    ) -> None:
        self.client, self.journal = client, journal
        self.store = FreqtradeDryRunStore(database_path)
        self.enabled = bool(enabled)
        self.auto_authorize = bool(auto_authorize)
        self.min_strength = max(0.0, min(100.0, float(min_strength)))
        self.risk_budget = max(0.01, float(risk_budget_usdt))
        self.max_stake = max(0.01, float(max_stake_usdt))
        self.leverage = max(1.0, float(leverage))
        self.stop_atr = max(0.1, float(stop_atr_multiple))
        self.tp_rr = max(0.1, float(take_profit_rr))
        self.retry_delay = max(1, int(retry_delay_seconds))
        self.max_attempts = max(1, int(max_submit_attempts))
        self.max_age = max(1, int(intent_max_age_seconds))
        self.max_concurrent = max(1, int(max_concurrent_trades))
        self.reserved_ft_slots = max(0, min(self.max_concurrent, int(reserved_freqtrade_slots)))
        self.timeframe = str(timeframe or '5m')
        self.last_error: str | None = None
        self.last_run_at: datetime | None = None
        self.ready = False
        self.latest_trades: list[dict[str, Any]] = []
        self.latest_executions: list[dict[str, Any]] = []
        self.latest_research: dict[str, Any] = {}

    @property
    def social_capacity(self) -> int:
        return max(0, self.max_concurrent - self.reserved_ft_slots)

    async def tick(self, opportunities: list[FreqtradeOpportunity]) -> None:
        self.last_run_at = datetime.now(timezone.utc)
        if not self.enabled:
            self.ready = False
            await self._snapshot([])
            return
        try:
            config = await self.client.show_config() or {}
            reason = self._config_block_reason(config)
            self.ready = reason is None
            if reason:
                self.last_error = reason
                await self._snapshot(await self.client.status())
                return
            open_trades = await self.client.status()
            await self._reconcile_existing(open_trades)
            if self.auto_authorize:
                await self._authorize_opportunities(opportunities, open_trades)
            await self._submit_pending(open_trades)
            open_trades = await self.client.status()
            await self._reconcile_existing(open_trades)
            await self._manage_exits(open_trades)
            self.last_error = None
            await self._snapshot(await self.client.status())
        except Exception as exc:
            self.last_error = f'Freqtrade dry-run executor failed: {exc}'
            try:
                await self._snapshot(await self.client.status())
            except Exception:
                pass

    def _config_block_reason(self, cfg: dict[str, Any]) -> str | None:
        exchange = cfg.get('exchange')
        exchange_name = exchange.get('name') if isinstance(exchange, dict) else exchange
        if cfg.get('dry_run') is not True:
            return 'Dry-run execution refused: Freqtrade does not report dry_run=true.'
        if str(cfg.get('trading_mode') or '').lower() != 'futures':
            return 'Dry-run execution refused: Freqtrade is not in futures mode.'
        if str(cfg.get('margin_mode') or '').lower() != 'isolated':
            return 'Dry-run execution refused: Freqtrade is not using isolated margin.'
        if str(exchange_name or '').lower() != 'binance':
            return 'Dry-run execution refused: Freqtrade exchange is not Binance.'
        if cfg.get('force_entry_enable') is not True:
            return 'Dry-run execution refused: force_entry_enable is not true.'
        configured_max = int(cfg.get('max_open_trades') or 0)
        if configured_max > 0 and configured_max < self.max_concurrent:
            return (
                f'Dry-run execution refused: Freqtrade max_open_trades={configured_max} '
                f'is below Raeved research capacity {self.max_concurrent}.'
            )
        return None

    async def _authorize_opportunities(self, opportunities, open_trades) -> None:
        open_pairs = {t.pair for t in open_trades}
        active = await self.store.list_active()
        reserved_pairs = {x['pair'] for x in active if x.get('status') != 'closed'}
        slots = max(0, self.max_concurrent - len(open_trades))
        for opp in opportunities:
            if slots <= 0:
                break
            if not opp.eligible_external or not opp.execution_state_verified or opp.execution_collision:
                continue
            if opp.pair in open_pairs or opp.pair in reserved_pairs:
                continue
            intent = await self.journal.get_intent_by_idempotency_key(f'freqtrade-opportunity:{opp.key}')
            if not intent or intent.get('state') != 'observed':
                continue
            strength = _num(opp.technical_strength)
            if strength is None or strength < self.min_strength:
                continue
            created = _dt(intent.get('created_at'))
            if created and datetime.now(timezone.utc) - created > timedelta(seconds=self.max_age):
                await self.journal.transition_intent(
                    intent['id'], expected_state='observed', new_state='canceled', reason='dryrun-intent-expired'
                )
                continue

            frame = await self.client.pair_candles(opp.pair, self.timeframe, limit=2)
            assessment = assess_frame(frame)
            atr = _num(assessment.indicators.get('atr'))
            entry = _num(assessment.close_price) or _num(opp.close_price)
            if not atr or atr <= 0 or not entry or entry <= 0:
                continue
            risk_distance = atr * self.stop_atr
            stop = entry - risk_distance if opp.side == 'LONG' else entry + risk_distance
            target = entry + risk_distance * self.tp_rr if opp.side == 'LONG' else entry - risk_distance * self.tp_rr
            rr = abs(target - entry) / max(abs(entry - stop), 1e-12)
            snapshot = {
                'signal_class': assessment.signal_class or opp.signal_class,
                'technical_strength': assessment.technical_strength if assessment.technical_strength is not None else strength,
                'strategy': assessment.strategy or opp.strategy,
                'timeframe': self.timeframe,
                'candle_at': assessment.candle_at.isoformat() if assessment.candle_at else None,
                'close_price': entry,
                'indicators': dict(assessment.indicators or opp.indicators),
                'planned_stop_loss': stop,
                'planned_target': target,
                'planned_rr': rr,
            }
            ok = await self.journal.transition_intent(
                intent['id'],
                expected_state='observed',
                new_state='authorized',
                reason='freqtrade-dryrun-auto-authorized',
                payload={
                    'entry': entry,
                    'stop_loss': stop,
                    'targets': [target],
                    'weighted_rr': rr,
                    'risk_budget_usdt': self.risk_budget,
                    'signal_class': snapshot['signal_class'],
                },
            )
            if ok:
                stake = self._stake(entry, stop, self.leverage)
                await self.store.prepare(
                    intent_id=intent['id'],
                    pair=opp.pair,
                    side=opp.side,
                    enter_tag=f"raeved-intent:{intent['id']}",
                    stake_usdt=stake,
                    leverage=self.leverage,
                    signal_class=str(snapshot['signal_class'] or 'unknown'),
                    technical_snapshot=snapshot,
                )
                await self._set_ready_plan(intent['id'], stop, [target])
                reserved_pairs.add(opp.pair)
                slots -= 1

    async def _set_ready_plan(self, intent_id: str, stop: float, targets: list[float]) -> None:
        import json
        import aiosqlite

        async with aiosqlite.connect(self.store.path, timeout=15) as db:
            await db.execute(
                'UPDATE freqtrade_dryrun_executions SET stop_loss=?,targets_json=?,updated_at=? WHERE intent_id=?',
                (float(stop), json.dumps(targets), datetime.now(timezone.utc).isoformat(), str(intent_id)),
            )
            await db.commit()

    def _stake(self, entry: float, stop: float, leverage: float) -> float:
        distance_pct = abs(entry - stop) / max(entry, 1e-12)
        if distance_pct <= 1e-9:
            return self.max_stake
        return max(0.01, min(self.max_stake, self.risk_budget / (distance_pct * max(1.0, leverage))))

    async def _submit_pending(self, open_trades: list[FreqtradeOpenTrade]) -> None:
        by_tag = {t.enter_tag: t for t in open_trades if t.enter_tag}
        all_intents = await self.journal.list_intents(limit=500)
        intent_by_id = {str(item.get('id')): item for item in all_intents}
        intents = sorted(
            [item for item in all_intents if item.get('state') in {
                'authorized', 'failed_retriable', 'dryrun_submit_pending', 'dryrun_submitted'
            }],
            key=lambda item: str(item.get('created_at') or ''),
        )
        social_open = 0
        for trade in open_trades:
            intent_id = _intent_id_from_tag(trade.enter_tag)
            linked = intent_by_id.get(str(intent_id)) if intent_id else None
            if linked and linked.get('origin') != 'freqtrade':
                social_open += 1
        submissions_this_tick = 0
        social_submissions_this_tick = 0
        claimed_pairs: dict[str, str] = {}

        for intent in intents:
            execution = await self.store.get(intent['id'])
            if execution is None:
                pair = intent.get('pair')
                stop = _num(intent.get('stop_loss'))
                entry = _num(intent.get('reference_entry'))
                if not pair or not stop or not entry:
                    continue
                leverage = max(1.0, _num(intent.get('requested_leverage')) or self.leverage)
                technical = intent.get('technical_assessment') if isinstance(intent.get('technical_assessment'), dict) else {}
                await self.store.prepare(
                    intent_id=intent['id'],
                    pair=pair,
                    side=intent['side'],
                    enter_tag=f"raeved-intent:{intent['id']}",
                    stake_usdt=self._stake(entry, stop, leverage),
                    leverage=leverage,
                    signal_class=str(technical.get('signal_class') or 'social'),
                    technical_snapshot=technical,
                )
                await self._set_ready_plan(intent['id'], stop, [float(x) for x in intent.get('targets') or []])
                execution = await self.store.get(intent['id'])
            if not execution:
                continue

            tag = execution['enter_tag']
            pair = execution['pair']
            if tag in by_tag:
                await self._record_fill(intent, execution, by_tag[tag])
                claimed_pairs[pair] = intent['id']
                continue
            if any(t.pair == pair for t in open_trades):
                await self._conflict(intent, 'Freqtrade already has an open trade for this pair.')
                continue
            owner = claimed_pairs.get(pair)
            if owner and owner != intent['id']:
                await self._conflict(
                    intent,
                    f'Another Raeved Freqtrade intent ({owner}) is already pending for {pair}; '
                    'Freqtrade permits only one open trade per pair.',
                )
                continue

            created = _dt(intent.get('created_at'))
            if created and datetime.now(timezone.utc) - created > timedelta(seconds=self.max_age):
                await self._cancel(intent, 'dryrun-intent-expired-before-submit')
                continue

            is_ft_origin = intent.get('origin') == 'freqtrade'
            if not is_ft_origin and social_open + social_submissions_this_tick >= self.social_capacity:
                await self._cancel(
                    intent,
                    f'dryrun-social-capacity-reserved: {self.reserved_ft_slots} of '
                    f'{self.max_concurrent} slots are reserved for Freqtrade-origin research.',
                )
                continue
            if len(open_trades) + submissions_this_tick >= self.max_concurrent:
                await self._cancel(intent, 'dryrun-total-capacity-full')
                continue

            claimed_pairs[pair] = intent['id']
            last = _dt(execution.get('last_submission_at'))
            if last and datetime.now(timezone.utc) - last < timedelta(seconds=self.retry_delay):
                continue
            attempts = int(execution.get('submission_attempts') or 0)
            if attempts >= self.max_attempts:
                previous_error = str(execution.get('last_error') or '').strip()
                detail = f'dryrun-submit-attempt-limit after {attempts}/{self.max_attempts} attempts'
                if previous_error:
                    detail += f': {previous_error}'
                await self._terminal(
                    intent,
                    'dryrun-submit-attempt-limit',
                    detail=detail,
                    attempts=attempts,
                )
                continue

            state = intent['state']
            if state in {'authorized', 'failed_retriable'}:
                ok = await self.journal.transition_intent(
                    intent['id'], expected_state=state, new_state='dryrun_submit_pending', reason='dryrun-submit-prepared'
                )
                if not ok:
                    continue
            await self.store.record_attempt(intent['id'])
            try:
                reason = self._config_block_reason(await self.client.show_config() or {})
                if reason:
                    raise FreqtradeClientError(reason)
                trade = await self.client.force_enter_dryrun(
                    pair=pair,
                    side=execution['side'],
                    stake_amount=float(execution['stake_usdt']),
                    leverage=float(execution['leverage']),
                    entry_tag=tag,
                )
                if trade and trade.trade_id:
                    await self._mark_submitted_and_fill(intent['id'], trade, execution)
                    submissions_this_tick += 1
                    if not is_ft_origin:
                        social_submissions_this_tick += 1
            except FreqtradeClientError as exc:
                current = await self.client.status()
                found = next((t for t in current if t.enter_tag == tag), None)
                if found:
                    await self._mark_submitted_and_fill(intent['id'], found, execution)
                    submissions_this_tick += 1
                    if not is_ft_origin:
                        social_submissions_this_tick += 1
                else:
                    cur = await self.journal.get_intent_by_idempotency_key(intent['idempotency_key'])
                    if cur and cur.get('state') == 'dryrun_submit_pending':
                        await self.journal.transition_intent(
                            intent['id'],
                            expected_state='dryrun_submit_pending',
                            new_state='failed_retriable',
                            reason='dryrun-submit-ambiguous',
                            payload={'error': str(exc)},
                        )
                    await self.store.error(intent['id'], str(exc))

    async def _mark_submitted_and_fill(self, intent_id: str, trade: FreqtradeOpenTrade, execution: dict) -> None:
        intent = await self._intent(intent_id)
        if not intent:
            return
        state = intent['state']
        if state == 'dryrun_submit_pending':
            await self.journal.transition_intent(
                intent_id,
                expected_state=state,
                new_state='dryrun_submitted',
                reason='dryrun-trade-created',
                payload={'trade_id': trade.trade_id},
            )
        intent = await self._intent(intent_id)
        if intent and intent['state'] == 'dryrun_submitted':
            await self._record_fill(intent, execution, trade)

    async def _record_fill(self, intent: dict, execution: dict, trade: FreqtradeOpenTrade) -> None:
        fill = _num(trade.open_rate)
        if not fill:
            return
        planned_entry = _num(intent.get('reference_entry')) or _num((execution.get('technical_snapshot') or {}).get('close_price')) or fill
        stop = _num(execution.get('stop_loss')) or _num(intent.get('stop_loss'))
        targets = [float(x) for x in (execution.get('targets') or intent.get('targets') or [])]
        if stop:
            delta = fill - planned_entry
            stop += delta
            targets = [x + delta for x in targets]
        await self.store.filled(
            intent['id'],
            trade_id=trade.trade_id,
            fill_price=fill,
            stop_loss=stop or fill,
            targets=targets,
        )
        current = await self._intent(intent['id'])
        if current and current['state'] == 'dryrun_submitted':
            await self.journal.transition_intent(
                intent['id'],
                expected_state='dryrun_submitted',
                new_state='dryrun_filled',
                reason='dryrun-fill-reconciled',
                payload={'trade_id': trade.trade_id, 'fill_price': fill},
            )

    async def _reconcile_existing(self, open_trades: list[FreqtradeOpenTrade]) -> None:
        by_id = {str(t.trade_id): t for t in open_trades}
        by_tag = {t.enter_tag: t for t in open_trades if t.enter_tag}
        for execution in await self.store.list_active(200):
            trade = by_id.get(str(execution.get('trade_id'))) or by_tag.get(execution.get('enter_tag'))
            intent = await self._intent(execution['intent_id'])
            if trade and intent and intent.get('state') in {'dryrun_submit_pending', 'dryrun_submitted', 'failed_retriable'}:
                await self._mark_submitted_and_fill(intent['id'], trade, execution)
            elif not trade and execution.get('status') in {'open', 'exit_pending'}:
                detail = None
                if execution.get('trade_id'):
                    try:
                        detail = await self.client.trade(execution['trade_id'])
                    except FreqtradeClientError:
                        detail = None
                await self.store.closed(
                    execution['intent_id'],
                    close_price=_num(detail.close_rate) if detail else None,
                    reason=(detail.exit_reason if detail and detail.exit_reason else execution.get('exit_reason') or 'freqtrade-position-no-longer-open'),
                    pnl_abs=_num(detail.profit_abs) if detail else None,
                    pnl_ratio=_num(detail.profit_ratio) if detail else None,
                    closed_at=detail.close_date if detail else None,
                )

    async def _manage_exits(self, open_trades: list[FreqtradeOpenTrade]) -> None:
        by_id = {str(t.trade_id): t for t in open_trades}
        for execution in await self.store.list_active(200):
            if execution.get('status') not in {'open', 'exit_pending'}:
                continue
            trade = by_id.get(str(execution.get('trade_id')))
            if not trade:
                continue
            price = _num(trade.current_rate) or _num(trade.open_rate)
            stop = _num(execution.get('stop_loss'))
            targets = execution.get('targets') or []
            target = _num(targets[-1]) if targets else None
            if not price or not stop or not target:
                continue
            long = execution['side'] == 'LONG'
            trigger = 'SL' if (price <= stop if long else price >= stop) else 'TP' if (price >= target if long else price <= target) else None
            if not trigger or execution.get('status') == 'exit_pending':
                continue
            await self.store.exit_pending(execution['intent_id'], trigger)
            try:
                reason = self._config_block_reason(await self.client.show_config() or {})
                if reason:
                    raise FreqtradeClientError(reason)
                await self.client.force_exit_dryrun(trade_id=trade.trade_id)
                remaining = await self.client.status()
                if not any(str(t.trade_id) == str(trade.trade_id) for t in remaining):
                    detail = None
                    try:
                        detail = await self.client.trade(trade.trade_id)
                    except FreqtradeClientError:
                        detail = None
                    await self.store.closed(
                        execution['intent_id'],
                        close_price=_num(detail.close_rate) if detail and detail.close_rate is not None else price,
                        reason=detail.exit_reason if detail and detail.exit_reason else trigger,
                        pnl_abs=_num(detail.profit_abs) if detail else _num(trade.profit_abs),
                        pnl_ratio=_num(detail.profit_ratio) if detail else _num(trade.profit_ratio),
                        closed_at=detail.close_date if detail else None,
                    )
            except FreqtradeClientError as exc:
                await self.store.error(execution['intent_id'], str(exc), status='exit_pending')

    async def _conflict(self, intent: dict, reason: str) -> None:
        state = intent.get('state')
        if state in {'observed', 'authorized'}:
            await self.journal.transition_intent(
                intent['id'], expected_state=state, new_state='conflicted', reason=reason
            )
        elif state in {'failed_retriable', 'dryrun_submit_pending', 'dryrun_submitted'}:
            await self.journal.transition_intent(
                intent['id'], expected_state=state, new_state='failed_terminal', reason='dryrun-pair-conflict', payload={'error': reason}
            )
        await self.store.error(intent['id'], reason, status='conflicted')

    async def _cancel(self, intent: dict, reason: str) -> None:
        state = intent.get('state')
        if state in {'observed', 'authorized', 'failed_retriable', 'dryrun_submit_pending', 'dryrun_submitted'}:
            await self.journal.transition_intent(
                intent['id'], expected_state=state, new_state='canceled', reason=reason
            )
        await self.store.error(intent['id'], reason, status='canceled')

    async def _terminal(
        self,
        intent: dict,
        reason: str,
        *,
        detail: str | None = None,
        attempts: int | None = None,
    ) -> None:
        state = intent['state']
        payload = {}
        if detail:
            payload['error'] = detail
        if attempts is not None:
            payload['submission_attempts'] = int(attempts)
        if state in {'dryrun_submit_pending', 'dryrun_submitted', 'failed_retriable'}:
            await self.journal.transition_intent(
                intent['id'],
                expected_state=state,
                new_state='failed_terminal',
                reason=reason,
                payload=payload,
            )
        await self.store.error(intent['id'], detail or reason, status='failed_terminal')

    async def _intent(self, intent_id: str) -> dict | None:
        rows = await self.journal.list_intents(limit=500)
        return next((x for x in rows if x.get('id') == str(intent_id)), None)

    async def _snapshot(self, trades: list[FreqtradeOpenTrade]) -> None:
        self.latest_trades = [t.model_dump(mode='json') for t in trades]
        self.latest_executions = await self.store.list_recent(100)
        self.latest_research = await self.store.research_summary()

    def payload(self) -> dict[str, Any]:
        return {
            'enabled': self.enabled,
            'ready': self.ready,
            'last_error': self.last_error,
            'last_run_at': self.last_run_at.isoformat() if self.last_run_at else None,
            'risk_budget_usdt': self.risk_budget,
            'max_stake_usdt': self.max_stake,
            'max_concurrent_trades': self.max_concurrent,
            'reserved_freqtrade_slots': self.reserved_ft_slots,
            'social_capacity': self.social_capacity,
            'max_submit_attempts': self.max_attempts,
            'open_trades': self.latest_trades,
            'executions': self.latest_executions,
            'research': self.latest_research,
        }
