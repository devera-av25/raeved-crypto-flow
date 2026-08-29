import json
from datetime import datetime, timezone
from typing import Any

import aiosqlite


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
        return float(value)
    except (TypeError, ValueError):
        return None


class FreqtradeDryRunStore:
    """Execution state plus Phase-5 technical entry/outcome research data."""

    def __init__(self, path: str):
        self.path = str(path)
        self._ready = False

    async def init(self) -> None:
        if self._ready:
            return
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.executescript('''
                CREATE TABLE IF NOT EXISTS freqtrade_dryrun_executions (
                    intent_id TEXT PRIMARY KEY,
                    pair TEXT NOT NULL,
                    side TEXT NOT NULL,
                    enter_tag TEXT NOT NULL UNIQUE,
                    trade_id TEXT,
                    status TEXT NOT NULL,
                    stake_usdt REAL,
                    leverage REAL,
                    fill_price REAL,
                    stop_loss REAL,
                    targets_json TEXT NOT NULL DEFAULT '[]',
                    submission_attempts INTEGER NOT NULL DEFAULT 0,
                    last_submission_at TEXT,
                    exit_reason TEXT,
                    close_price REAL,
                    filled_at TEXT,
                    closed_at TEXT,
                    last_error TEXT,
                    updated_at TEXT NOT NULL,
                    signal_class TEXT,
                    technical_snapshot_json TEXT NOT NULL DEFAULT '{}',
                    close_pnl_abs REAL,
                    close_pnl_ratio REAL,
                    realized_r REAL,
                    holding_seconds REAL
                );
                CREATE INDEX IF NOT EXISTS idx_freqtrade_dryrun_status
                    ON freqtrade_dryrun_executions(status, updated_at);
                CREATE INDEX IF NOT EXISTS idx_freqtrade_dryrun_trade
                    ON freqtrade_dryrun_executions(trade_id);
            ''')
            columns = {
                str(row[1]) for row in await (await db.execute(
                    'PRAGMA table_info(freqtrade_dryrun_executions)'
                )).fetchall()
            }
            additions = {
                'signal_class': 'TEXT',
                'technical_snapshot_json': "TEXT NOT NULL DEFAULT '{}'",
                'close_pnl_abs': 'REAL',
                'close_pnl_ratio': 'REAL',
                'realized_r': 'REAL',
                'holding_seconds': 'REAL',
            }
            for name, declaration in additions.items():
                if name not in columns:
                    await db.execute(
                        f'ALTER TABLE freqtrade_dryrun_executions ADD COLUMN {name} {declaration}'
                    )
            await db.commit()
        self._ready = True

    async def get(self, intent_id: str) -> dict[str, Any] | None:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                'SELECT * FROM freqtrade_dryrun_executions WHERE intent_id=?',
                (str(intent_id),),
            )).fetchone()
        return self._decode(row)

    async def prepare(
        self,
        *,
        intent_id: str,
        pair: str,
        side: str,
        enter_tag: str,
        stake_usdt: float,
        leverage: float,
        signal_class: str | None = None,
        technical_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        await self.init()
        now = _now()
        snapshot_json = json.dumps(technical_snapshot or {})
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''
                INSERT INTO freqtrade_dryrun_executions
                    (intent_id,pair,side,enter_tag,status,stake_usdt,leverage,
                     signal_class,technical_snapshot_json,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(intent_id) DO UPDATE SET
                    pair=excluded.pair,side=excluded.side,stake_usdt=excluded.stake_usdt,
                    leverage=excluded.leverage,
                    signal_class=COALESCE(excluded.signal_class,freqtrade_dryrun_executions.signal_class),
                    technical_snapshot_json=CASE
                        WHEN excluded.technical_snapshot_json <> '{}' THEN excluded.technical_snapshot_json
                        ELSE freqtrade_dryrun_executions.technical_snapshot_json END,
                    updated_at=excluded.updated_at
            ''', (
                str(intent_id), pair, side, enter_tag, 'ready', stake_usdt, leverage,
                signal_class, snapshot_json, now,
            ))
            await db.commit()
        return (await self.get(intent_id)) or {}

    async def record_attempt(self, intent_id: str) -> int:
        await self.init()
        now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                status='submitting', submission_attempts=submission_attempts+1,
                last_submission_at=?,last_error=NULL,updated_at=? WHERE intent_id=?''',
                (now, now, str(intent_id)))
            row = await (await db.execute(
                'SELECT submission_attempts FROM freqtrade_dryrun_executions WHERE intent_id=?',
                (str(intent_id),))).fetchone()
            await db.commit()
        return int(row[0]) if row else 0

    async def error(self, intent_id: str, message: str, *, status: str = 'error') -> None:
        await self.init()
        now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions
                SET status=?,last_error=?,updated_at=? WHERE intent_id=?''',
                (status, str(message), now, str(intent_id)))
            await db.commit()

    async def filled(
        self,
        intent_id: str,
        *,
        trade_id: str,
        fill_price: float,
        stop_loss: float,
        targets: list[float],
    ) -> None:
        await self.init()
        now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                trade_id=?,status='open',fill_price=?,stop_loss=?,targets_json=?,
                filled_at=COALESCE(filled_at,?),last_error=NULL,updated_at=? WHERE intent_id=?''',
                (str(trade_id), float(fill_price), float(stop_loss), json.dumps(targets), now, now, str(intent_id)))
            await db.commit()

    async def exit_pending(self, intent_id: str, reason: str) -> None:
        await self.init()
        now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                status='exit_pending',exit_reason=?,updated_at=? WHERE intent_id=?''',
                (str(reason), now, str(intent_id)))
            await db.commit()

    async def closed(
        self,
        intent_id: str,
        *,
        close_price: float | None,
        reason: str,
        pnl_abs: float | None = None,
        pnl_ratio: float | None = None,
        closed_at: datetime | str | None = None,
    ) -> None:
        await self.init()
        execution = await self.get(intent_id) or {}
        closed_dt = _dt(closed_at) or datetime.now(timezone.utc)
        closed_iso = closed_dt.isoformat()
        fill = _num(execution.get('fill_price'))
        stop = _num(execution.get('stop_loss'))
        close = _num(close_price)
        realized_r = None
        if fill is not None and stop is not None and close is not None:
            risk = abs(fill - stop)
            if risk > 1e-12:
                directional_move = (close - fill) * (1.0 if execution.get('side') == 'LONG' else -1.0)
                realized_r = directional_move / risk
        filled_dt = _dt(execution.get('filled_at'))
        holding_seconds = max(0.0, (closed_dt - filled_dt).total_seconds()) if filled_dt else None
        now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                status='closed',close_price=?,closed_at=?,exit_reason=?,last_error=NULL,
                close_pnl_abs=?,close_pnl_ratio=?,realized_r=?,holding_seconds=?,updated_at=?
                WHERE intent_id=?''', (
                    close, closed_iso, str(reason), _num(pnl_abs), _num(pnl_ratio),
                    realized_r, holding_seconds, now, str(intent_id),
                ))
            await db.commit()

    async def list_active(self, limit: int = 100) -> list[dict[str, Any]]:
        return await self._list("status IN ('ready','submitting','error','open','exit_pending')", limit)

    async def list_recent(self, limit: int = 100) -> list[dict[str, Any]]:
        return await self._list('1=1', limit)

    async def research_summary(self) -> dict[str, Any]:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute('''
                SELECT e.*, i.origin, i.technical_assessment_json
                FROM freqtrade_dryrun_executions e
                LEFT JOIN external_execution_intents i ON i.id = e.intent_id
                WHERE e.status = 'closed'
                ORDER BY e.closed_at DESC
            ''')).fetchall()

        outcomes: list[dict[str, Any]] = []
        for raw in rows:
            item = dict(raw)
            try:
                stored_snapshot = json.loads(item.get('technical_snapshot_json') or '{}')
            except (TypeError, json.JSONDecodeError):
                stored_snapshot = {}
            try:
                intent_snapshot = json.loads(item.get('technical_assessment_json') or '{}')
            except (TypeError, json.JSONDecodeError):
                intent_snapshot = {}
            snapshot = stored_snapshot if isinstance(stored_snapshot, dict) and stored_snapshot else intent_snapshot
            if not isinstance(snapshot, dict):
                snapshot = {}
            indicators = snapshot.get('indicators') if isinstance(snapshot.get('indicators'), dict) else {}
            signal_class = str(
                item.get('signal_class')
                or snapshot.get('signal_class')
                or indicators.get('signal_class')
                or 'unknown'
            )
            outcomes.append({
                'intent_id': item.get('intent_id'),
                'origin': str(item.get('origin') or 'unknown'),
                'pair': item.get('pair'),
                'side': item.get('side'),
                'signal_class': signal_class,
                'technical_strength': _num(snapshot.get('technical_strength')),
                'realized_r': _num(item.get('realized_r')),
                'pnl_abs': _num(item.get('close_pnl_abs')),
                'pnl_ratio': _num(item.get('close_pnl_ratio')),
                'holding_seconds': _num(item.get('holding_seconds')),
                'fill_price': _num(item.get('fill_price')),
                'close_price': _num(item.get('close_price')),
                'exit_reason': item.get('exit_reason'),
                'closed_at': item.get('closed_at'),
                'indicators': indicators,
            })

        ft = [row for row in outcomes if row['origin'] == 'freqtrade']
        return {
            'overall': self._metrics(outcomes),
            'freqtrade': self._metrics(ft),
            'by_origin': self._group(outcomes, lambda row: row['origin']),
            'freqtrade_by_signal': self._group(ft, lambda row: row['signal_class']),
            'freqtrade_by_strength': self._group(ft, lambda row: self._strength_bucket(row.get('technical_strength'))),
            'freqtrade_by_side': self._group(ft, lambda row: row['side']),
            'recent_closed': outcomes[:25],
        }

    async def _list(self, where: str, limit: int) -> list[dict[str, Any]]:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                f'SELECT * FROM freqtrade_dryrun_executions WHERE {where} ORDER BY updated_at DESC LIMIT ?',
                (max(1, min(int(limit), 500)),))).fetchall()
        return [self._decode(row) for row in rows if row is not None]

    @classmethod
    def _group(cls, rows: list[dict[str, Any]], key_fn) -> list[dict[str, Any]]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            key = str(key_fn(row) or 'unknown')
            groups.setdefault(key, []).append(row)
        result = []
        for key, values in groups.items():
            result.append({'key': key, **cls._metrics(values)})
        return sorted(result, key=lambda row: (-int(row['scored']), str(row['key'])))

    @staticmethod
    def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
        scored = [row for row in rows if _num(row.get('realized_r')) is not None]
        r_values = [float(row['realized_r']) for row in scored]
        wins = [value for value in r_values if value > 0]
        losses = [value for value in r_values if value < 0]
        hold = [float(row['holding_seconds']) for row in rows if _num(row.get('holding_seconds')) is not None]
        positive = sum(wins)
        negative = abs(sum(losses))
        return {
            'closed': len(rows),
            'scored': len(scored),
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': (len(wins) / len(scored)) if scored else None,
            'expectancy_r': (sum(r_values) / len(r_values)) if r_values else None,
            'avg_win_r': (sum(wins) / len(wins)) if wins else None,
            'avg_loss_r': (sum(losses) / len(losses)) if losses else None,
            'profit_factor_r': (positive / negative) if negative > 1e-12 else None,
            'avg_holding_seconds': (sum(hold) / len(hold)) if hold else None,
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

    @staticmethod
    def _decode(row) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        try:
            item['targets'] = json.loads(item.pop('targets_json') or '[]')
        except (TypeError, json.JSONDecodeError):
            item['targets'] = []
        try:
            item['technical_snapshot'] = json.loads(item.pop('technical_snapshot_json') or '{}')
        except (TypeError, json.JSONDecodeError):
            item['technical_snapshot'] = {}
        return item
