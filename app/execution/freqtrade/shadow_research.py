import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite

from .client import FreqtradeClient, FreqtradeClientError
from .journal import FreqtradeJournal
from .models import FreqtradeOpportunity, FreqtradePairFrame


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).astimezone(timezone.utc).isoformat()


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        out = value
    elif value:
        try:
            out = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except ValueError:
            return None
    else:
        return None
    return out.replace(tzinfo=timezone.utc) if out.tzinfo is None else out.astimezone(timezone.utc)


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def install_shadow_intent_states() -> None:
    """Extend the durable intent state machine for non-native research trades."""
    from . import journal as journal_module

    journal_module.INTENT_STATES.update({'shadow_open', 'shadow_closed'})
    journal_module.INTENT_TRANSITIONS.setdefault('observed', set()).add('shadow_open')
    journal_module.INTENT_TRANSITIONS['shadow_open'] = {'shadow_closed'}
    journal_module.INTENT_TRANSITIONS['shadow_closed'] = set()
    # Shadow trades are active research, but they are never pending native orders.
    journal_module.PENDING_INTENT_STATES.discard('shadow_open')
    journal_module.PENDING_INTENT_STATES.discard('shadow_closed')


install_shadow_intent_states()


class FreqtradeShadowResearch:
    """Independent research lifecycle for FT signals blocked from native execution.

    This class never calls a Freqtrade mutation endpoint. It freezes the signal-time
    technical snapshot and simulates that one signal independently so the one-trade-
    per-pair rule does not censor later research observations.
    """

    def __init__(
        self,
        client: FreqtradeClient,
        journal: FreqtradeJournal,
        database_path: str,
        *,
        enabled: bool = True,
        timeframe: str = '5m',
        min_strength: float = 80.0,
        stop_atr_multiple: float = 1.0,
        take_profit_rr: float = 2.0,
        risk_budget_usdt: float = 10.0,
        max_stake_usdt: float = 100.0,
        leverage: float = 1.0,
        intent_max_age_seconds: int = 300,
        concurrency: int = 4,
    ) -> None:
        self.client = client
        self.journal = journal
        self.path = str(database_path)
        self.enabled = bool(enabled)
        self.timeframe = str(timeframe or '5m')
        self.min_strength = max(0.0, min(100.0, float(min_strength)))
        self.stop_atr = max(0.1, float(stop_atr_multiple))
        self.tp_rr = max(0.1, float(take_profit_rr))
        self.risk_budget = max(0.01, float(risk_budget_usdt))
        self.max_stake = max(0.01, float(max_stake_usdt))
        self.leverage = max(1.0, float(leverage))
        self.max_age = max(1, int(intent_max_age_seconds))
        self.concurrency = max(1, min(int(concurrency), 12))
        self._ready = False
        self.last_error: str | None = None

    async def init(self) -> None:
        if self._ready:
            return
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('PRAGMA busy_timeout=15000')
            await db.executescript('''
                CREATE TABLE IF NOT EXISTS freqtrade_shadow_executions (
                    intent_id TEXT PRIMARY KEY,
                    pair TEXT NOT NULL,
                    side TEXT NOT NULL,
                    status TEXT NOT NULL,
                    execution_mode TEXT NOT NULL DEFAULT 'shadow',
                    signal_class TEXT NOT NULL DEFAULT 'unknown',
                    technical_snapshot_json TEXT NOT NULL DEFAULT '{}',
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_price REAL NOT NULL,
                    stake_usdt REAL NOT NULL,
                    leverage REAL NOT NULL,
                    native_block_reason TEXT NOT NULL,
                    signal_candle_at TEXT,
                    opened_at TEXT NOT NULL,
                    last_price REAL,
                    close_price REAL,
                    exit_reason TEXT,
                    closed_at TEXT,
                    pnl_abs REAL,
                    pnl_ratio REAL,
                    realized_r REAL,
                    holding_seconds REAL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_freqtrade_shadow_status
                    ON freqtrade_shadow_executions(status, updated_at);
                CREATE INDEX IF NOT EXISTS idx_freqtrade_shadow_pair
                    ON freqtrade_shadow_executions(pair, status);
            ''')
            await db.commit()
        self._ready = True

    def _stake(self, entry: float, stop: float) -> float:
        distance_pct = abs(entry - stop) / max(entry, 1e-12)
        if distance_pct <= 1e-9:
            return self.max_stake
        return max(
            0.01,
            min(self.max_stake, self.risk_budget / (distance_pct * self.leverage)),
        )

    def _plan(self, opportunity: FreqtradeOpportunity) -> dict[str, Any] | None:
        strength = _num(opportunity.technical_strength)
        entry = _num(opportunity.close_price)
        indicators = dict(opportunity.indicators or {})
        atr = _num(indicators.get('atr'))
        if strength is None or strength < self.min_strength or not entry or entry <= 0 or not atr or atr <= 0:
            return None
        distance = atr * self.stop_atr
        long = opportunity.side == 'LONG'
        stop = entry - distance if long else entry + distance
        target = entry + distance * self.tp_rr if long else entry - distance * self.tp_rr
        rr = abs(target - entry) / max(abs(entry - stop), 1e-12)
        snapshot = {
            'signal_class': opportunity.signal_class or 'unknown',
            'technical_strength': strength,
            'strategy': opportunity.strategy,
            'timeframe': opportunity.timeframe,
            'candle_at': opportunity.candle_at.isoformat() if opportunity.candle_at else None,
            'close_price': entry,
            'indicators': indicators,
            'planned_stop_loss': stop,
            'planned_target': target,
            'planned_rr': rr,
            'research_execution_mode': 'shadow',
        }
        return {
            'entry': entry,
            'stop': stop,
            'target': target,
            'rr': rr,
            'stake': self._stake(entry, stop),
            'snapshot': snapshot,
        }

    async def capture_blocked(
        self,
        opportunities: list[FreqtradeOpportunity],
        *,
        open_pairs: set[str],
        native_reserved_pairs: set[str],
        native_slots: int,
        global_block_reason: str | None = None,
    ) -> set[str]:
        """Shadow every qualifying signal which cannot be represented natively now.

        The native slot budget is consumed in opportunity order only for candidates
        that have a valid frozen ATR plan. All other qualifying candidates are
        immediately shadowed instead of waiting for the pair/capacity to free later.
        """
        if not self.enabled:
            return set()
        await self.init()
        shadowed: set[str] = set()
        budget = max(0, int(native_slots))
        reserved = set(native_reserved_pairs)
        now = _now()

        for opportunity in opportunities:
            intent = await self.journal.get_intent_by_idempotency_key(
                f'freqtrade-opportunity:{opportunity.key}'
            )
            if not intent or intent.get('state') != 'observed':
                continue
            created = _dt(intent.get('created_at'))
            if created and now - created > timedelta(seconds=self.max_age):
                continue
            plan = self._plan(opportunity)
            if plan is None:
                continue

            blocker: str | None = None
            if global_block_reason:
                blocker = global_block_reason
            elif not opportunity.execution_state_verified:
                blocker = (
                    opportunity.execution_collision_reason
                    or 'Freqtrade open-trade state could not be verified; native execution is unavailable.'
                )
            elif opportunity.execution_collision or opportunity.pair in open_pairs:
                blocker = (
                    opportunity.execution_collision_reason
                    or f'Freqtrade already has an open trade for {opportunity.pair}.'
                )
            elif opportunity.pair in reserved:
                blocker = (
                    f'Another native Freqtrade intent is already pending for {opportunity.pair}; '
                    'the later technical signal is captured independently as shadow research.'
                )
            elif not opportunity.eligible_external:
                blocker = (
                    opportunity.execution_collision_reason
                    or 'Freqtrade opportunity is not eligible for native external execution.'
                )
            elif budget > 0:
                budget -= 1
                reserved.add(opportunity.pair)
                continue
            else:
                blocker = (
                    'Native Freqtrade research capacity is currently full; '
                    'the signal is captured immediately as shadow research instead of being delayed.'
                )

            opened = await self._open_shadow(intent, opportunity, plan, blocker)
            if opened:
                shadowed.add(str(intent['id']))
        return shadowed

    async def _open_shadow(
        self,
        intent: dict[str, Any],
        opportunity: FreqtradeOpportunity,
        plan: dict[str, Any],
        blocker: str,
    ) -> bool:
        now = _iso()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            cur = await db.execute('''
                INSERT OR IGNORE INTO freqtrade_shadow_executions (
                    intent_id,pair,side,status,signal_class,technical_snapshot_json,
                    entry_price,stop_loss,target_price,stake_usdt,leverage,
                    native_block_reason,signal_candle_at,opened_at,last_price,updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ''', (
                str(intent['id']), opportunity.pair, opportunity.side, 'open',
                str(opportunity.signal_class or 'unknown'), json.dumps(plan['snapshot']),
                float(plan['entry']), float(plan['stop']), float(plan['target']),
                float(plan['stake']), float(self.leverage), str(blocker),
                opportunity.candle_at.isoformat() if opportunity.candle_at else None,
                now, float(plan['entry']), now,
            ))
            await db.commit()
        if cur.rowcount == 0:
            return True

        transitioned = await self.journal.transition_intent(
            intent['id'],
            expected_state='observed',
            new_state='shadow_open',
            reason='freqtrade-shadow-research-opened',
            payload={
                'native_block_reason': blocker,
                'entry': plan['entry'],
                'stop_loss': plan['stop'],
                'targets': [plan['target']],
                'weighted_rr': plan['rr'],
                'signal_class': opportunity.signal_class,
                'technical_strength': opportunity.technical_strength,
                'execution_mode': 'shadow',
            },
        )
        if transitioned:
            return True

        # A concurrent state change won. Keep the orphan out of research rather
        # than double-counting one opportunity as native and shadow.
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                "UPDATE freqtrade_shadow_executions SET status='discarded',exit_reason=?,updated_at=? WHERE intent_id=? AND status='open'",
                ('intent-state-race-prevented-shadow', _iso(), str(intent['id'])),
            )
            await db.commit()
        return False

    async def manage_open(self) -> None:
        """Score open shadow trades from post-entry Freqtrade candle movement."""
        if not self.enabled:
            return
        await self.init()
        rows = await self.list_open(limit=1000)
        if not rows:
            self.last_error = None
            return
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(str(row['pair']), []).append(row)

        semaphore = asyncio.Semaphore(self.concurrency)

        async def fetch(pair: str) -> tuple[str, FreqtradePairFrame | None, str | None]:
            async with semaphore:
                try:
                    frame = await self.client.pair_candles(pair, self.timeframe, limit=2)
                    return pair, frame, None
                except FreqtradeClientError as exc:
                    return pair, None, str(exc)

        fetched = await asyncio.gather(*(fetch(pair) for pair in grouped))
        errors: list[str] = []
        for pair, frame, error in fetched:
            if error or frame is None:
                errors.append(f'{pair}: {error or "no frame"}')
                continue
            await self._score_pair_rows(grouped[pair], frame)
        self.last_error = '; '.join(errors[:5]) if errors else None

    async def _score_pair_rows(self, rows: list[dict[str, Any]], frame: FreqtradePairFrame) -> None:
        latest = frame.latest or {}
        candle_at = _dt(latest.get('date'))
        high = _num(latest.get('high'))
        low = _num(latest.get('low'))
        close = _num(latest.get('close'))
        if close is None:
            return

        for row in rows:
            signal_candle = _dt(row.get('signal_candle_at'))
            # Never use high/low from the signal candle: those extrema may have
            # occurred before the research entry was frozen.
            can_use_extrema = candle_at is not None and signal_candle is not None and candle_at > signal_candle
            stop = float(row['stop_loss'])
            target = float(row['target_price'])
            long = row['side'] == 'LONG'
            if can_use_extrema and high is not None and low is not None:
                stop_hit = low <= stop if long else high >= stop
                target_hit = high >= target if long else low <= target
                if stop_hit and target_hit:
                    await self._close_shadow(
                        row,
                        close_price=None,
                        reason='SHADOW_AMBIGUOUS_BOTH_TOUCHED_SAME_CANDLE',
                        scored=False,
                    )
                    continue
                if stop_hit:
                    await self._close_shadow(row, close_price=stop, reason='SHADOW_SL', scored=True)
                    continue
                if target_hit:
                    await self._close_shadow(row, close_price=target, reason='SHADOW_TP', scored=True)
                    continue
            else:
                # Fallback for a missing signal candle timestamp: only current
                # post-entry close is safe; historical extrema are not.
                stop_hit = close <= stop if long else close >= stop
                target_hit = close >= target if long else close <= target
                if stop_hit:
                    await self._close_shadow(row, close_price=stop, reason='SHADOW_SL_CLOSE_ONLY', scored=True)
                    continue
                if target_hit:
                    await self._close_shadow(row, close_price=target, reason='SHADOW_TP_CLOSE_ONLY', scored=True)
                    continue
            await self._touch(row['intent_id'], close)

    async def _touch(self, intent_id: str, price: float) -> None:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                'UPDATE freqtrade_shadow_executions SET last_price=?,updated_at=? WHERE intent_id=? AND status=\'open\'',
                (float(price), _iso(), str(intent_id)),
            )
            await db.commit()

    async def _close_shadow(
        self,
        row: dict[str, Any],
        *,
        close_price: float | None,
        reason: str,
        scored: bool,
    ) -> None:
        now_dt = _now()
        entry = float(row['entry_price'])
        stop = float(row['stop_loss'])
        close = _num(close_price)
        realized_r = None
        pnl_ratio = None
        pnl_abs = None
        if scored and close is not None:
            risk = abs(entry - stop)
            if risk > 1e-12:
                directional = (close - entry) * (1.0 if row['side'] == 'LONG' else -1.0)
                realized_r = directional / risk
            directional_pct = ((close - entry) / max(entry, 1e-12)) * (1.0 if row['side'] == 'LONG' else -1.0)
            pnl_ratio = directional_pct * float(row.get('leverage') or 1.0)
            pnl_abs = float(row.get('stake_usdt') or 0.0) * pnl_ratio
        opened = _dt(row.get('opened_at'))
        holding = max(0.0, (now_dt - opened).total_seconds()) if opened else None

        async with aiosqlite.connect(self.path, timeout=15) as db:
            cur = await db.execute('''
                UPDATE freqtrade_shadow_executions SET
                    status='closed',close_price=?,exit_reason=?,closed_at=?,pnl_abs=?,
                    pnl_ratio=?,realized_r=?,holding_seconds=?,updated_at=?
                WHERE intent_id=? AND status='open'
            ''', (
                close, reason, now_dt.isoformat(), pnl_abs, pnl_ratio, realized_r,
                holding, now_dt.isoformat(), str(row['intent_id']),
            ))
            await db.commit()
        if cur.rowcount != 1:
            return
        try:
            await self.journal.transition_intent(
                row['intent_id'],
                expected_state='shadow_open',
                new_state='shadow_closed',
                reason='freqtrade-shadow-research-closed',
                payload={
                    'exit_reason': reason,
                    'close_price': close,
                    'realized_r': realized_r,
                    'scored': bool(scored and realized_r is not None),
                    'execution_mode': 'shadow',
                },
            )
        except Exception:
            # Outcome persistence is authoritative; a journal display failure must
            # not reopen or rescore the shadow trade.
            pass

    async def list_open(self, *, limit: int = 500) -> list[dict[str, Any]]:
        await self.init()
        return await self._list("status='open'", limit)

    async def list_recent(self, *, limit: int = 100) -> list[dict[str, Any]]:
        await self.init()
        return await self._list('1=1', limit)

    async def _list(self, where: str, limit: int) -> list[dict[str, Any]]:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                f'SELECT * FROM freqtrade_shadow_executions WHERE {where} ORDER BY updated_at DESC LIMIT ?',
                (max(1, min(int(limit), 2000)),),
            )).fetchall()
        return [self._decode(dict(row)) for row in rows]

    @staticmethod
    def _decode(item: dict[str, Any]) -> dict[str, Any]:
        try:
            snapshot = json.loads(item.pop('technical_snapshot_json') or '{}')
        except (TypeError, json.JSONDecodeError):
            snapshot = {}
        item['technical_snapshot'] = snapshot if isinstance(snapshot, dict) else {}
        item['fill_price'] = item.get('entry_price')
        item['targets'] = [item.get('target_price')] if item.get('target_price') is not None else []
        item['submission_attempts'] = 0
        item['last_submission_at'] = None
        item['last_error'] = item.get('native_block_reason')
        item['trade_id'] = None
        return item


class FreqtradeResearchSummary:
    """Aggregate native and shadow FT outcomes without erasing execution mode."""

    def __init__(self, database_path: str):
        self.path = str(database_path)

    async def summarize(self) -> dict[str, Any]:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            native_rows = await (await db.execute('''
                SELECT e.*, i.origin, i.technical_assessment_json
                FROM freqtrade_dryrun_executions e
                LEFT JOIN external_execution_intents i ON i.id=e.intent_id
                WHERE e.status='closed'
                ORDER BY e.closed_at DESC
            ''')).fetchall()
            shadow_exists = await (await db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='freqtrade_shadow_executions'"
            )).fetchone()
            shadow_rows = []
            if shadow_exists:
                shadow_rows = await (await db.execute('''
                    SELECT * FROM freqtrade_shadow_executions
                    WHERE status='closed'
                    ORDER BY closed_at DESC
                ''')).fetchall()

        outcomes: list[dict[str, Any]] = []
        for raw in native_rows:
            item = dict(raw)
            origin = str(item.get('origin') or 'unknown')
            snapshot = self._snapshot(item.get('technical_snapshot_json'), item.get('technical_assessment_json'))
            outcomes.append(self._outcome(item, snapshot, origin=origin, execution_mode='native'))
        for raw in shadow_rows:
            item = dict(raw)
            snapshot = self._snapshot(item.get('technical_snapshot_json'), None)
            outcomes.append(self._outcome(item, snapshot, origin='freqtrade', execution_mode='shadow'))

        outcomes.sort(key=lambda row: str(row.get('closed_at') or ''), reverse=True)
        ft = [row for row in outcomes if row['origin'] == 'freqtrade']
        native_ft = [row for row in ft if row['execution_mode'] == 'native']
        shadow_ft = [row for row in ft if row['execution_mode'] == 'shadow']
        return {
            'overall': self._metrics(outcomes),
            'freqtrade': self._metrics(ft),
            'freqtrade_native': self._metrics(native_ft),
            'freqtrade_shadow': self._metrics(shadow_ft),
            'by_origin': self._group(outcomes, lambda row: row['origin']),
            'freqtrade_by_execution_mode': self._group(ft, lambda row: row['execution_mode']),
            'freqtrade_by_signal': self._group(ft, lambda row: row['signal_class']),
            'freqtrade_by_strength': self._group(ft, lambda row: self._strength_bucket(row.get('technical_strength'))),
            'freqtrade_by_side': self._group(ft, lambda row: row['side']),
            'recent_closed': outcomes[:50],
        }

    @staticmethod
    def _snapshot(primary: Any, fallback: Any) -> dict[str, Any]:
        for value in (primary, fallback):
            if isinstance(value, dict):
                if value:
                    return dict(value)
                continue
            if value:
                try:
                    decoded = json.loads(value)
                except (TypeError, json.JSONDecodeError):
                    continue
                if isinstance(decoded, dict) and decoded:
                    return decoded
        return {}

    @staticmethod
    def _outcome(item: dict[str, Any], snapshot: dict[str, Any], *, origin: str, execution_mode: str) -> dict[str, Any]:
        indicators = snapshot.get('indicators') if isinstance(snapshot.get('indicators'), dict) else {}
        signal_class = str(item.get('signal_class') or snapshot.get('signal_class') or indicators.get('signal_class') or 'unknown')
        return {
            'intent_id': item.get('intent_id'),
            'origin': origin,
            'execution_mode': execution_mode,
            'pair': item.get('pair'),
            'side': item.get('side'),
            'signal_class': signal_class,
            'technical_strength': _num(snapshot.get('technical_strength')),
            'realized_r': _num(item.get('realized_r')),
            'pnl_abs': _num(item.get('close_pnl_abs') if execution_mode == 'native' else item.get('pnl_abs')),
            'pnl_ratio': _num(item.get('close_pnl_ratio') if execution_mode == 'native' else item.get('pnl_ratio')),
            'holding_seconds': _num(item.get('holding_seconds')),
            'fill_price': _num(item.get('fill_price') if execution_mode == 'native' else item.get('entry_price')),
            'close_price': _num(item.get('close_price')),
            'exit_reason': item.get('exit_reason'),
            'closed_at': item.get('closed_at'),
            'indicators': indicators,
        }

    @classmethod
    def _group(cls, rows: list[dict[str, Any]], key_fn) -> list[dict[str, Any]]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            groups.setdefault(str(key_fn(row) or 'unknown'), []).append(row)
        return sorted(
            ({'key': key, **cls._metrics(values)} for key, values in groups.items()),
            key=lambda row: (-int(row['scored']), str(row['key'])),
        )

    @staticmethod
    def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
        scored = [row for row in rows if _num(row.get('realized_r')) is not None]
        values = [float(row['realized_r']) for row in scored]
        wins = [value for value in values if value > 0]
        losses = [value for value in values if value < 0]
        holds = [float(row['holding_seconds']) for row in rows if _num(row.get('holding_seconds')) is not None]
        positive = sum(wins)
        negative = abs(sum(losses))
        return {
            'closed': len(rows),
            'scored': len(scored),
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': len(wins) / len(scored) if scored else None,
            'expectancy_r': sum(values) / len(values) if values else None,
            'avg_win_r': sum(wins) / len(wins) if wins else None,
            'avg_loss_r': sum(losses) / len(losses) if losses else None,
            'profit_factor_r': positive / negative if negative > 1e-12 else None,
            'avg_holding_seconds': sum(holds) / len(holds) if holds else None,
        }

    @staticmethod
    def _strength_bucket(value: Any) -> str:
        strength = _num(value)
        if strength is None:
            return 'unknown'
        if strength < 80:
            return '<80'
        if strength < 85:
            return '80-84'
        if strength < 90:
            return '85-89'
        if strength < 95:
            return '90-94'
        return '95-100'
