import json
from datetime import datetime, timezone
from typing import Any

import aiosqlite


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FreqtradeDryRunStore:
    """Execution-specific state layered beside the durable intent journal."""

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
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_freqtrade_dryrun_status
                    ON freqtrade_dryrun_executions(status, updated_at);
                CREATE INDEX IF NOT EXISTS idx_freqtrade_dryrun_trade
                    ON freqtrade_dryrun_executions(trade_id);
            ''')
            await db.commit()
        self._ready = True

    async def get(self, intent_id: str) -> dict[str, Any] | None:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                'SELECT * FROM freqtrade_dryrun_executions WHERE intent_id=?', (str(intent_id),)
            )).fetchone()
        return self._decode(row)

    async def prepare(self, *, intent_id: str, pair: str, side: str, enter_tag: str,
                      stake_usdt: float, leverage: float) -> dict[str, Any]:
        await self.init(); now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''
                INSERT INTO freqtrade_dryrun_executions
                    (intent_id,pair,side,enter_tag,status,stake_usdt,leverage,updated_at)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(intent_id) DO UPDATE SET
                    pair=excluded.pair,side=excluded.side,stake_usdt=excluded.stake_usdt,
                    leverage=excluded.leverage,updated_at=excluded.updated_at
            ''', (str(intent_id), pair, side, enter_tag, 'ready', stake_usdt, leverage, now))
            await db.commit()
        return (await self.get(intent_id)) or {}

    async def record_attempt(self, intent_id: str) -> int:
        await self.init(); now = _now()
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
        await self.init(); now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions
                SET status=?,last_error=?,updated_at=? WHERE intent_id=?''',
                (status, str(message), now, str(intent_id)))
            await db.commit()

    async def filled(self, intent_id: str, *, trade_id: str, fill_price: float,
                     stop_loss: float, targets: list[float]) -> None:
        await self.init(); now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                trade_id=?,status='open',fill_price=?,stop_loss=?,targets_json=?,
                filled_at=COALESCE(filled_at,?),last_error=NULL,updated_at=? WHERE intent_id=?''',
                (str(trade_id), float(fill_price), float(stop_loss), json.dumps(targets), now, now, str(intent_id)))
            await db.commit()

    async def exit_pending(self, intent_id: str, reason: str) -> None:
        await self.init(); now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                status='exit_pending',exit_reason=?,updated_at=? WHERE intent_id=?''',
                (str(reason), now, str(intent_id)))
            await db.commit()

    async def closed(self, intent_id: str, *, close_price: float | None, reason: str) -> None:
        await self.init(); now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                status='closed',close_price=?,closed_at=?,exit_reason=?,last_error=NULL,updated_at=?
                WHERE intent_id=?''', (close_price, now, str(reason), now, str(intent_id)))
            await db.commit()

    async def list_active(self, limit: int = 100) -> list[dict[str, Any]]:
        return await self._list("status IN ('ready','submitting','error','open','exit_pending')", limit)

    async def list_recent(self, limit: int = 100) -> list[dict[str, Any]]:
        return await self._list('1=1', limit)

    async def _list(self, where: str, limit: int) -> list[dict[str, Any]]:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                f'SELECT * FROM freqtrade_dryrun_executions WHERE {where} ORDER BY updated_at DESC LIMIT ?',
                (max(1, min(int(limit), 500)),))).fetchall()
        return [self._decode(row) for row in rows if row is not None]

    @staticmethod
    def _decode(row) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        try: item['targets'] = json.loads(item.pop('targets_json') or '[]')
        except (TypeError, json.JSONDecodeError): item['targets'] = []
        return item
