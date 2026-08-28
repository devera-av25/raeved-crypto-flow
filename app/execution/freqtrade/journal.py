import asyncio
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

import aiosqlite

from .models import FreqtradeOpportunity


INTENT_STATES = {
    'observed',
    'authorized',
    'dryrun_submit_pending',
    'dryrun_submitted',
    'dryrun_filled',
    'rejected',
    'conflicted',
    'canceled',
    'failed_retriable',
    'failed_terminal',
}

INTENT_TRANSITIONS = {
    'observed': {'authorized', 'rejected', 'conflicted', 'canceled'},
    'authorized': {'dryrun_submit_pending', 'rejected', 'conflicted', 'canceled'},
    'dryrun_submit_pending': {'dryrun_submitted', 'failed_retriable', 'failed_terminal', 'canceled'},
    'dryrun_submitted': {'dryrun_filled', 'failed_retriable', 'failed_terminal', 'canceled'},
    'failed_retriable': {'dryrun_submit_pending', 'failed_terminal', 'canceled'},
    'dryrun_filled': set(),
    'rejected': set(),
    'conflicted': set(),
    'canceled': set(),
    'failed_terminal': set(),
}

PENDING_INTENT_STATES = {
    'observed',
    'authorized',
    'dryrun_submit_pending',
    'dryrun_submitted',
    'failed_retriable',
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class FreqtradeJournal:
    """Durable observation and future external-execution intent journal.

    This class contains no order-submission behavior. It only persists what was
    observed, what was authorized, and how an intent state changed.
    """

    def __init__(self, path: str):
        self.path = str(path)
        self._initialized = False
        self._init_lock = asyncio.Lock()

    async def init(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            async with aiosqlite.connect(self.path, timeout=15) as db:
                await db.execute('PRAGMA journal_mode=WAL')
                await db.execute('PRAGMA synchronous=NORMAL')
                await db.execute('PRAGMA busy_timeout=15000')
                await db.executescript(
                    '''
                    CREATE TABLE IF NOT EXISTS freqtrade_opportunities (
                        key TEXT PRIMARY KEY,
                        pair TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        side TEXT NOT NULL,
                        strategy TEXT,
                        timeframe TEXT NOT NULL,
                        candle_at TEXT,
                        close_price REAL,
                        technical_strength REAL,
                        research_overlap_json TEXT NOT NULL,
                        execution_collision_json TEXT NOT NULL,
                        eligible_external INTEGER NOT NULL,
                        first_seen_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        raw_json TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS external_execution_intents (
                        id TEXT PRIMARY KEY,
                        idempotency_key TEXT NOT NULL UNIQUE,
                        origin TEXT NOT NULL,
                        signal_id INTEGER,
                        freqtrade_opportunity_key TEXT,
                        symbol TEXT NOT NULL,
                        pair TEXT,
                        side TEXT NOT NULL,
                        reference_entry REAL,
                        stop_loss REAL,
                        targets_json TEXT NOT NULL DEFAULT '[]',
                        weighted_rr REAL,
                        risk_budget_usdt REAL,
                        requested_leverage REAL,
                        technical_assessment_json TEXT NOT NULL DEFAULT '{}',
                        decision_json TEXT NOT NULL DEFAULT '{}',
                        state TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        expires_at TEXT
                    );

                    CREATE TABLE IF NOT EXISTS external_execution_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        intent_id TEXT NOT NULL,
                        from_state TEXT,
                        to_state TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        payload_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_freqtrade_opportunities_last_seen
                        ON freqtrade_opportunities(last_seen_at);
                    CREATE INDEX IF NOT EXISTS idx_external_execution_intents_state
                        ON external_execution_intents(state);
                    CREATE INDEX IF NOT EXISTS idx_external_execution_intents_updated
                        ON external_execution_intents(updated_at);
                    CREATE INDEX IF NOT EXISTS idx_external_execution_events_intent
                        ON external_execution_events(intent_id, id);
                    '''
                )
                await db.commit()
            self._initialized = True

    async def upsert_opportunity(self, opportunity: FreqtradeOpportunity) -> None:
        await self.init()
        now = _utc_now_iso()
        research_overlap = {
            'state': opportunity.coordination_state,
            'reason': opportunity.coordination_reason,
            'same_direction_lots': opportunity.research_same_direction_lots,
            'opposing_lots': opportunity.research_opposing_lots,
        }
        execution_collision = {
            'verified': opportunity.execution_state_verified,
            'collision': opportunity.execution_collision,
            'trade_id': opportunity.execution_collision_trade_id,
            'side': opportunity.execution_collision_side,
            'reason': opportunity.execution_collision_reason,
        }
        raw = opportunity.model_dump(mode='json')
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                '''
                INSERT INTO freqtrade_opportunities (
                    key, pair, symbol, side, strategy, timeframe, candle_at,
                    close_price, technical_strength, research_overlap_json,
                    execution_collision_json, eligible_external, first_seen_at,
                    last_seen_at, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    strategy = excluded.strategy,
                    close_price = excluded.close_price,
                    technical_strength = excluded.technical_strength,
                    research_overlap_json = excluded.research_overlap_json,
                    execution_collision_json = excluded.execution_collision_json,
                    eligible_external = excluded.eligible_external,
                    last_seen_at = excluded.last_seen_at,
                    raw_json = excluded.raw_json
                ''',
                (
                    opportunity.key,
                    opportunity.pair,
                    opportunity.symbol,
                    opportunity.side,
                    opportunity.strategy,
                    opportunity.timeframe,
                    opportunity.candle_at.isoformat() if opportunity.candle_at else None,
                    opportunity.close_price,
                    opportunity.technical_strength,
                    json.dumps(research_overlap),
                    json.dumps(execution_collision),
                    1 if opportunity.eligible_external else 0,
                    opportunity.detected_at.isoformat(),
                    now,
                    json.dumps(raw),
                ),
            )
            await db.commit()

    async def create_observed_intent(self, opportunity: FreqtradeOpportunity) -> dict[str, Any]:
        decision = {
            'eligible_external': opportunity.eligible_external,
            'execution_state_verified': opportunity.execution_state_verified,
            'execution_collision': opportunity.execution_collision,
            'execution_collision_trade_id': opportunity.execution_collision_trade_id,
            'execution_collision_reason': opportunity.execution_collision_reason,
            'research_overlap_state': opportunity.coordination_state,
            'research_overlap_reason': opportunity.coordination_reason,
        }
        idempotency_key = f'freqtrade-opportunity:{opportunity.key}'
        technical_assessment = {
            'strategy': opportunity.strategy,
            'timeframe': opportunity.timeframe,
            'candle_at': opportunity.candle_at.isoformat() if opportunity.candle_at else None,
            'technical_strength': opportunity.technical_strength,
        }
        intent = await self.create_intent(
            idempotency_key=idempotency_key,
            origin='freqtrade',
            symbol=opportunity.symbol,
            pair=opportunity.pair,
            side=opportunity.side,
            freqtrade_opportunity_key=opportunity.key,
            reference_entry=opportunity.close_price,
            technical_assessment=technical_assessment,
            decision=decision,
            state='observed',
        )
        if intent.get('state') == 'observed':
            await self.refresh_observed_intent(
                idempotency_key=idempotency_key,
                reference_entry=opportunity.close_price,
                technical_assessment=technical_assessment,
                decision=decision,
            )
            refreshed = await self.get_intent_by_idempotency_key(idempotency_key)
            if refreshed is not None:
                return refreshed
        return intent

    async def create_intent(
        self,
        *,
        idempotency_key: str,
        origin: str,
        symbol: str,
        side: str,
        pair: str | None = None,
        signal_id: int | None = None,
        freqtrade_opportunity_key: str | None = None,
        reference_entry: float | None = None,
        stop_loss: float | None = None,
        targets: list[float] | None = None,
        weighted_rr: float | None = None,
        risk_budget_usdt: float | None = None,
        requested_leverage: float | None = None,
        technical_assessment: dict[str, Any] | None = None,
        decision: dict[str, Any] | None = None,
        state: str = 'observed',
        expires_at: datetime | None = None,
    ) -> dict[str, Any]:
        await self.init()
        normalized_side = str(side or '').upper()
        if normalized_side not in {'LONG', 'SHORT'}:
            raise ValueError(f'Unsupported intent side: {side}')
        if state not in INTENT_STATES:
            raise ValueError(f'Unsupported intent state: {state}')
        if not str(idempotency_key or '').strip():
            raise ValueError('idempotency_key is required')

        now = _utc_now_iso()
        intent_id = str(uuid.uuid4())
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            await db.execute('BEGIN IMMEDIATE')
            try:
                cur = await db.execute(
                    '''
                    INSERT OR IGNORE INTO external_execution_intents (
                        id, idempotency_key, origin, signal_id,
                        freqtrade_opportunity_key, symbol, pair, side,
                        reference_entry, stop_loss, targets_json, weighted_rr,
                        risk_budget_usdt, requested_leverage,
                        technical_assessment_json, decision_json, state,
                        created_at, updated_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        intent_id,
                        str(idempotency_key),
                        str(origin),
                        signal_id,
                        freqtrade_opportunity_key,
                        str(symbol).upper(),
                        pair,
                        normalized_side,
                        reference_entry,
                        stop_loss,
                        json.dumps(targets or []),
                        weighted_rr,
                        risk_budget_usdt,
                        requested_leverage,
                        json.dumps(technical_assessment or {}),
                        json.dumps(decision or {}),
                        state,
                        now,
                        now,
                        expires_at.isoformat() if expires_at else None,
                    ),
                )
                if cur.rowcount == 1:
                    await db.execute(
                        '''
                        INSERT INTO external_execution_events (
                            intent_id, from_state, to_state, reason, payload_json, created_at
                        ) VALUES (?, NULL, ?, ?, ?, ?)
                        ''',
                        (
                            intent_id,
                            state,
                            'intent-created',
                            json.dumps({'idempotency_key': idempotency_key}),
                            now,
                        ),
                    )
                row = await (
                    await db.execute(
                        'SELECT * FROM external_execution_intents WHERE idempotency_key = ?',
                        (str(idempotency_key),),
                    )
                ).fetchone()
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        if row is None:
            raise RuntimeError('Failed to create or retrieve execution intent')
        return _decode_intent_row(dict(row))

    async def get_intent_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            row = await (
                await db.execute(
                    'SELECT * FROM external_execution_intents WHERE idempotency_key = ?',
                    (str(idempotency_key),),
                )
            ).fetchone()
        return _decode_intent_row(dict(row)) if row is not None else None

    async def refresh_observed_intent(
        self,
        *,
        idempotency_key: str,
        reference_entry: float | None,
        technical_assessment: dict[str, Any],
        decision: dict[str, Any],
    ) -> bool:
        """Refresh mutable observation metadata without advancing intent state."""
        await self.init()
        now = _utc_now_iso()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            cur = await db.execute(
                '''
                UPDATE external_execution_intents
                SET reference_entry = ?,
                    technical_assessment_json = ?,
                    decision_json = ?,
                    updated_at = ?
                WHERE idempotency_key = ? AND state = 'observed'
                ''',
                (
                    reference_entry,
                    json.dumps(technical_assessment),
                    json.dumps(decision),
                    now,
                    str(idempotency_key),
                ),
            )
            await db.commit()
            return cur.rowcount == 1

    async def transition_intent(
        self,
        intent_id: str,
        *,
        expected_state: str,
        new_state: str,
        reason: str,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        await self.init()
        if expected_state not in INTENT_STATES:
            raise ValueError(f'Unsupported expected state: {expected_state}')
        if new_state not in INTENT_STATES:
            raise ValueError(f'Unsupported new state: {new_state}')
        if new_state not in INTENT_TRANSITIONS[expected_state]:
            raise ValueError(f'Illegal intent transition: {expected_state} -> {new_state}')

        now = _utc_now_iso()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            await db.execute('BEGIN IMMEDIATE')
            try:
                row = await (
                    await db.execute(
                        'SELECT state FROM external_execution_intents WHERE id = ?',
                        (str(intent_id),),
                    )
                ).fetchone()
                if row is None:
                    await db.rollback()
                    raise KeyError(f'Unknown execution intent: {intent_id}')
                if str(row['state']) != expected_state:
                    await db.rollback()
                    return False

                cur = await db.execute(
                    '''
                    UPDATE external_execution_intents
                    SET state = ?, updated_at = ?
                    WHERE id = ? AND state = ?
                    ''',
                    (new_state, now, str(intent_id), expected_state),
                )
                if cur.rowcount != 1:
                    await db.rollback()
                    return False
                await db.execute(
                    '''
                    INSERT INTO external_execution_events (
                        intent_id, from_state, to_state, reason, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        str(intent_id),
                        expected_state,
                        new_state,
                        str(reason or ''),
                        json.dumps(payload or {}),
                        now,
                    ),
                )
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                raise

    async def list_opportunities(self, *, limit: int = 100) -> list[dict[str, Any]]:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (
                await db.execute(
                    '''
                    SELECT * FROM freqtrade_opportunities
                    ORDER BY last_seen_at DESC
                    LIMIT ?
                    ''',
                    (max(1, min(int(limit), 1000)),),
                )
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item['eligible_external'] = bool(item['eligible_external'])
            item['research_overlap'] = _json_object(item.pop('research_overlap_json', None))
            item['execution_collision'] = _json_object(item.pop('execution_collision_json', None))
            item['raw'] = _json_object(item.pop('raw_json', None))
            result.append(item)
        return result

    async def list_intents(
        self,
        *,
        states: set[str] | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        await self.init()
        requested_states = set(states or [])
        unknown = requested_states - INTENT_STATES
        if unknown:
            raise ValueError(f'Unsupported intent states: {sorted(unknown)}')

        query = 'SELECT * FROM external_execution_intents'
        params: list[Any] = []
        if requested_states:
            placeholders = ','.join('?' for _ in requested_states)
            query += f' WHERE state IN ({placeholders})'
            params.extend(sorted(requested_states))
        query += ' ORDER BY updated_at DESC LIMIT ?'
        params.append(max(1, min(int(limit), 1000)))

        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(query, params)).fetchall()
        return [_decode_intent_row(dict(row)) for row in rows]

    async def list_pending_intents(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return await self.list_intents(states=PENDING_INTENT_STATES, limit=limit)

    async def list_events(self, intent_id: str) -> list[dict[str, Any]]:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (
                await db.execute(
                    '''
                    SELECT * FROM external_execution_events
                    WHERE intent_id = ?
                    ORDER BY id ASC
                    ''',
                    (str(intent_id),),
                )
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item['payload'] = _json_object(item.pop('payload_json', None))
            result.append(item)
        return result

    async def summary(self) -> dict[str, int]:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            opportunity_count = int(
                (await (await db.execute('SELECT COUNT(*) FROM freqtrade_opportunities')).fetchone())[0]
            )
            intent_count = int(
                (await (await db.execute('SELECT COUNT(*) FROM external_execution_intents')).fetchone())[0]
            )
            placeholders = ','.join('?' for _ in PENDING_INTENT_STATES)
            pending_count = int(
                (
                    await (
                        await db.execute(
                            f'SELECT COUNT(*) FROM external_execution_intents WHERE state IN ({placeholders})',
                            sorted(PENDING_INTENT_STATES),
                        )
                    ).fetchone()
                )[0]
            )
        return {
            'opportunities': opportunity_count,
            'intents': intent_count,
            'pending_intents': pending_count,
        }


def _json_object(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        decoded = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _decode_intent_row(row: dict[str, Any]) -> dict[str, Any]:
    row['targets'] = json.loads(row.pop('targets_json') or '[]')
    row['technical_assessment'] = _json_object(row.pop('technical_assessment_json', None))
    row['decision'] = _json_object(row.pop('decision_json', None))
    return row
