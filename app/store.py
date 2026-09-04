import json
import os
from datetime import datetime, timedelta, timezone

import aiosqlite

from .models import AIAnalysis, SignalEvidence, SocialPost


OUTCOME_COLUMNS = {
    '30s': ('price_30s', 'return_30s', 'directional_return_30s'),
    '1m': ('price_1m', 'return_1m', 'directional_return_1m'),
    '5m': ('price_5m', 'return_5m', 'directional_return_5m'),
    '15m': ('price_15m', 'return_15m', 'directional_return_15m'),
    '30m': ('price_30m', 'return_30m', 'directional_return_30m'),
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _json(value) -> str:
    return json.dumps(value, separators=(',', ':'), default=str)


def _decode(value, default):
    if value in (None, ''):
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class Store:
    """SQLite persistence for Threads signals, manual journal state and outcomes."""

    def __init__(self, path: str):
        self.path = path

    async def _connect(self):
        db = await aiosqlite.connect(self.path, timeout=15)
        db.row_factory = aiosqlite.Row
        await db.execute('PRAGMA journal_mode=WAL')
        await db.execute('PRAGMA synchronous=NORMAL')
        await db.execute('PRAGMA busy_timeout=15000')
        await db.execute('PRAGMA foreign_keys=ON')
        return db

    async def init(self) -> None:
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        db = await self._connect()
        try:
            await db.executescript('''
                CREATE TABLE IF NOT EXISTS posts (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    detected_at TEXT NOT NULL,
                    url TEXT,
                    media_type TEXT,
                    media_json TEXT NOT NULL DEFAULT '[]'
                );

                CREATE TABLE IF NOT EXISTS signal_analyses (
                    post_id TEXT PRIMARY KEY,
                    analysis_json TEXT NOT NULL,
                    image_evidence_json TEXT NOT NULL DEFAULT '[]',
                    accepted_as_signal INTEGER NOT NULL DEFAULT 0,
                    analyzed_at TEXT NOT NULL,
                    FOREIGN KEY(post_id) REFERENCES posts(id)
                );

                CREATE TABLE IF NOT EXISTS classified_signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    post_url TEXT,
                    post_created_at TEXT NOT NULL,
                    detected_at TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    signal_class TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    entry_kind TEXT NOT NULL,
                    entries_json TEXT NOT NULL DEFAULT '[]',
                    entry_low REAL,
                    entry_high REAL,
                    targets_json TEXT NOT NULL DEFAULT '[]',
                    stop_loss REAL,
                    confidence REAL NOT NULL DEFAULT 0,
                    requires_verification INTEGER NOT NULL DEFAULT 0,
                    analysis_json TEXT NOT NULL,
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    source_time_price REAL,
                    source_time_price_at TEXT,
                    source_time_price_method TEXT,
                    baseline_price REAL,
                    baseline_price_at TEXT,
                    review_status TEXT NOT NULL DEFAULT 'unreviewed',
                    status_updated_at TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(post_id, symbol),
                    FOREIGN KEY(post_id) REFERENCES posts(id)
                );

                CREATE TABLE IF NOT EXISTS manual_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_id INTEGER NOT NULL UNIQUE,
                    state TEXT NOT NULL DEFAULT 'open',
                    traded_at TEXT NOT NULL,
                    open_price REAL,
                    closed_at TEXT,
                    close_price REAL,
                    close_reason TEXT,
                    return_pct REAL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(signal_id) REFERENCES classified_signals(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS signal_outcomes_v2 (
                    signal_id INTEGER PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    baseline_price REAL NOT NULL,
                    baseline_at TEXT NOT NULL,
                    price_30s REAL,
                    return_30s REAL,
                    directional_return_30s REAL,
                    price_1m REAL,
                    return_1m REAL,
                    directional_return_1m REAL,
                    price_5m REAL,
                    return_5m REAL,
                    directional_return_5m REAL,
                    price_15m REAL,
                    return_15m REAL,
                    directional_return_15m REAL,
                    price_30m REAL,
                    return_30m REAL,
                    directional_return_30m REAL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(signal_id) REFERENCES classified_signals(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS runtime_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_classified_created ON classified_signals(post_created_at);
                CREATE INDEX IF NOT EXISTS idx_classified_class ON classified_signals(signal_class);
                CREATE INDEX IF NOT EXISTS idx_classified_source ON classified_signals(username);
                CREATE INDEX IF NOT EXISTS idx_classified_status ON classified_signals(review_status);
                CREATE INDEX IF NOT EXISTS idx_manual_state ON manual_trades(state);
            ''')
            await db.commit()
        finally:
            await db.close()

    async def save_post_if_new(self, post: SocialPost) -> bool:
        db = await self._connect()
        try:
            cur = await db.execute(
                '''INSERT OR IGNORE INTO posts
                   (id, username, text, created_at, detected_at, url, media_type, media_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    post.id,
                    post.username,
                    post.text,
                    post.created_at.isoformat(),
                    post.detected_at.isoformat(),
                    post.url,
                    post.media_type,
                    _json(post.media_urls),
                ),
            )
            await db.commit()
            return cur.rowcount == 1
        finally:
            await db.close()

    async def save_analysis(
        self,
        post_id: str,
        analysis: AIAnalysis,
        image_evidence: list,
        accepted_as_signal: bool,
    ) -> None:
        db = await self._connect()
        try:
            await db.execute(
                '''INSERT INTO signal_analyses
                   (post_id, analysis_json, image_evidence_json, accepted_as_signal, analyzed_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(post_id) DO UPDATE SET
                     analysis_json=excluded.analysis_json,
                     image_evidence_json=excluded.image_evidence_json,
                     accepted_as_signal=excluded.accepted_as_signal,
                     analyzed_at=excluded.analyzed_at''',
                (
                    post_id,
                    analysis.model_dump_json(),
                    _json([item.model_dump(mode='json') for item in image_evidence]),
                    int(accepted_as_signal),
                    _utcnow().isoformat(),
                ),
            )
            await db.commit()
        finally:
            await db.close()

    async def save_signal(
        self,
        *,
        post: SocialPost,
        symbol: str,
        side: str,
        signal_class: str,
        analysis: AIAnalysis,
        evidence: SignalEvidence,
        source_time_price: float | None,
        source_time_price_at: datetime | None,
        source_time_price_method: str | None,
        baseline_price: float | None,
        baseline_price_at: datetime | None,
    ) -> int:
        plan = analysis.trade_plan
        db = await self._connect()
        try:
            await db.execute(
                '''INSERT OR IGNORE INTO classified_signals (
                    post_id, username, post_url, post_created_at, detected_at,
                    symbol, side, signal_class, event_type, entry_kind,
                    entries_json, entry_low, entry_high, targets_json, stop_loss,
                    confidence, requires_verification, analysis_json, evidence_json,
                    source_time_price, source_time_price_at, source_time_price_method,
                    baseline_price, baseline_price_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    post.id,
                    post.username,
                    post.url,
                    post.created_at.isoformat(),
                    post.detected_at.isoformat(),
                    symbol,
                    side,
                    signal_class,
                    analysis.event_type,
                    plan.entry_kind,
                    _json(plan.entries),
                    plan.entry_low,
                    plan.entry_high,
                    _json(plan.targets),
                    plan.stop_loss,
                    analysis.confidence,
                    int(analysis.requires_verification),
                    analysis.model_dump_json(),
                    evidence.model_dump_json(),
                    source_time_price,
                    source_time_price_at.isoformat() if source_time_price_at else None,
                    source_time_price_method,
                    baseline_price,
                    baseline_price_at.isoformat() if baseline_price_at else None,
                    _utcnow().isoformat(),
                ),
            )
            row = await (await db.execute(
                'SELECT id FROM classified_signals WHERE post_id=? AND symbol=?',
                (post.id, symbol),
            )).fetchone()
            await db.commit()
            return int(row['id'])
        finally:
            await db.close()

    async def get_signal(self, signal_id: int) -> dict | None:
        db = await self._connect()
        try:
            row = await (await db.execute(
                'SELECT * FROM classified_signals WHERE id=?', (signal_id,)
            )).fetchone()
            return self._signal_row(row) if row else None
        finally:
            await db.close()

    async def list_signals(
        self,
        *,
        hours: int | None = 24,
        signal_class: str | None = None,
        source: str | None = None,
        status: str | None = None,
        side: str | None = None,
        limit: int = 1000,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list = []
        if hours is not None and hours > 0:
            clauses.append('s.post_created_at >= ?')
            params.append((_utcnow() - timedelta(hours=hours)).isoformat())
        if signal_class:
            clauses.append('s.signal_class = ?')
            params.append(signal_class.upper())
        if source:
            clauses.append('LOWER(s.username) = LOWER(?)')
            params.append(source.lstrip('@'))
        if status:
            clauses.append('s.review_status = ?')
            params.append(status)
        if side:
            clauses.append('s.side = ?')
            params.append(side.upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ''
        params.append(max(1, min(int(limit), 5000)))

        db = await self._connect()
        try:
            rows = await (await db.execute(
                f'''SELECT s.*, t.id AS trade_id, t.state AS trade_state,
                           t.traded_at, t.open_price, t.closed_at, t.close_price,
                           t.close_reason, t.return_pct
                    FROM classified_signals s
                    LEFT JOIN manual_trades t ON t.signal_id=s.id
                    {where}
                    ORDER BY s.post_created_at DESC, s.id DESC
                    LIMIT ?''',
                params,
            )).fetchall()
            return [self._signal_row(row) for row in rows]
        finally:
            await db.close()

    async def set_signal_status(self, signal_id: int, status: str) -> None:
        db = await self._connect()
        try:
            await db.execute(
                'UPDATE classified_signals SET review_status=?, status_updated_at=? WHERE id=?',
                (status, _utcnow().isoformat(), signal_id),
            )
            await db.commit()
        finally:
            await db.close()

    async def ensure_manual_trade(self, signal_id: int, open_price: float | None) -> dict:
        now = _utcnow().isoformat()
        db = await self._connect()
        try:
            await db.execute(
                '''INSERT OR IGNORE INTO manual_trades
                   (signal_id, state, traded_at, open_price, updated_at)
                   VALUES (?, 'open', ?, ?, ?)''',
                (signal_id, now, open_price, now),
            )
            row = await (await db.execute(
                'SELECT * FROM manual_trades WHERE signal_id=?', (signal_id,)
            )).fetchone()
            await db.commit()
            return dict(row)
        finally:
            await db.close()

    async def remove_open_manual_trade(self, signal_id: int) -> bool:
        db = await self._connect()
        try:
            row = await (await db.execute(
                'SELECT state FROM manual_trades WHERE signal_id=?', (signal_id,)
            )).fetchone()
            if row and row['state'] == 'closed':
                return False
            await db.execute('DELETE FROM manual_trades WHERE signal_id=?', (signal_id,))
            await db.commit()
            return True
        finally:
            await db.close()

    async def list_trades(
        self,
        *,
        hours: int | None = 720,
        state: str | None = None,
        source: str | None = None,
        limit: int = 2000,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list = []
        if hours is not None and hours > 0:
            clauses.append('t.traded_at >= ?')
            params.append((_utcnow() - timedelta(hours=hours)).isoformat())
        if state:
            clauses.append('t.state = ?')
            params.append(state)
        if source:
            clauses.append('LOWER(s.username) = LOWER(?)')
            params.append(source.lstrip('@'))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ''
        params.append(max(1, min(int(limit), 5000)))
        db = await self._connect()
        try:
            rows = await (await db.execute(
                f'''SELECT t.*, s.username, s.symbol, s.side, s.signal_class,
                           s.entry_kind, s.entries_json, s.entry_low, s.entry_high,
                           s.targets_json, s.stop_loss, s.post_url, s.post_created_at
                    FROM manual_trades t
                    JOIN classified_signals s ON s.id=t.signal_id
                    {where}
                    ORDER BY t.traded_at DESC
                    LIMIT ?''',
                params,
            )).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item['entries'] = _decode(item.pop('entries_json', None), [])
                item['targets'] = _decode(item.pop('targets_json', None), [])
                result.append(item)
            return result
        finally:
            await db.close()

    async def update_manual_trade(
        self,
        signal_id: int,
        *,
        state: str,
        close_reason: str | None,
        close_price: float | None,
    ) -> dict | None:
        db = await self._connect()
        try:
            row = await (await db.execute(
                '''SELECT t.*, s.side FROM manual_trades t
                   JOIN classified_signals s ON s.id=t.signal_id
                   WHERE t.signal_id=?''',
                (signal_id,),
            )).fetchone()
            if not row:
                return None

            now = _utcnow().isoformat()
            if state == 'open':
                await db.execute(
                    '''UPDATE manual_trades SET state='open', closed_at=NULL, close_price=NULL,
                       close_reason=NULL, return_pct=NULL, updated_at=? WHERE signal_id=?''',
                    (now, signal_id),
                )
            elif row['state'] == 'closed':
                # Editing a close reason must not rewrite the historical close
                # timestamp, Binance close price, or calculated return.
                await db.execute(
                    'UPDATE manual_trades SET close_reason=?, updated_at=? WHERE signal_id=?',
                    (close_reason, now, signal_id),
                )
            else:
                open_price = row['open_price']
                return_pct = None
                if open_price and close_price and float(open_price) > 0 and row['side'] in {'LONG', 'SHORT'}:
                    raw = ((float(close_price) / float(open_price)) - 1.0) * 100.0
                    return_pct = raw if row['side'] == 'LONG' else -raw
                await db.execute(
                    '''UPDATE manual_trades SET state='closed', closed_at=?, close_price=?,
                       close_reason=?, return_pct=?, updated_at=? WHERE signal_id=?''',
                    (now, close_price, close_reason, return_pct, now, signal_id),
                )

            updated = await (await db.execute(
                'SELECT * FROM manual_trades WHERE signal_id=?', (signal_id,)
            )).fetchone()
            await db.commit()
            return dict(updated)
        finally:
            await db.close()

    async def create_outcome(
        self,
        signal_id: int,
        symbol: str,
        direction: str,
        baseline_price: float,
        baseline_at: datetime,
    ) -> None:
        db = await self._connect()
        try:
            await db.execute(
                '''INSERT OR IGNORE INTO signal_outcomes_v2
                   (signal_id, symbol, direction, baseline_price, baseline_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)''',
                (signal_id, symbol, direction, baseline_price, baseline_at.isoformat(), _utcnow().isoformat()),
            )
            await db.commit()
        finally:
            await db.close()

    async def update_outcome(
        self,
        signal_id: int,
        horizon: str,
        price: float,
        raw_return: float,
        directional_return: float,
    ) -> None:
        columns = OUTCOME_COLUMNS.get(horizon)
        if not columns:
            raise ValueError(f'Unsupported outcome horizon: {horizon}')
        price_col, raw_col, directional_col = columns
        db = await self._connect()
        try:
            await db.execute(
                f'''UPDATE signal_outcomes_v2
                    SET {price_col}=?, {raw_col}=?, {directional_col}=?, updated_at=?
                    WHERE signal_id=?''',
                (price, raw_return, directional_return, _utcnow().isoformat(), signal_id),
            )
            await db.commit()
        finally:
            await db.close()

    async def pending_outcomes(self) -> list[dict]:
        db = await self._connect()
        try:
            rows = await (await db.execute('SELECT * FROM signal_outcomes_v2')).fetchall()
            return [dict(row) for row in rows]
        finally:
            await db.close()

    async def get_runtime_settings(self) -> dict:
        db = await self._connect()
        try:
            rows = await (await db.execute('SELECT key, value_json FROM runtime_settings')).fetchall()
            return {row['key']: _decode(row['value_json'], None) for row in rows}
        finally:
            await db.close()

    async def save_runtime_settings(self, values: dict) -> None:
        db = await self._connect()
        try:
            now = _utcnow().isoformat()
            for key, value in values.items():
                await db.execute(
                    '''INSERT INTO runtime_settings (key, value_json, updated_at)
                       VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET
                         value_json=excluded.value_json,
                         updated_at=excluded.updated_at''',
                    (key, _json(value), now),
                )
            await db.commit()
        finally:
            await db.close()

    async def statistics(self, hours: int | None = 720, source: str | None = None) -> dict:
        signal_clauses: list[str] = []
        signal_params: list = []
        if hours is not None and hours > 0:
            signal_clauses.append('s.post_created_at >= ?')
            signal_params.append((_utcnow() - timedelta(hours=hours)).isoformat())
        if source:
            signal_clauses.append('LOWER(s.username) = LOWER(?)')
            signal_params.append(source.lstrip('@'))
        signal_where = f"WHERE {' AND '.join(signal_clauses)}" if signal_clauses else ''

        trade_clauses: list[str] = []
        trade_params: list = []
        if hours is not None and hours > 0:
            trade_clauses.append('t.traded_at >= ?')
            trade_params.append((_utcnow() - timedelta(hours=hours)).isoformat())
        if source:
            trade_clauses.append('LOWER(s.username) = LOWER(?)')
            trade_params.append(source.lstrip('@'))
        trade_where = f"WHERE {' AND '.join(trade_clauses)}" if trade_clauses else ''

        db = await self._connect()
        try:
            class_rows = await (await db.execute(
                f'''SELECT s.signal_class, COUNT(*) AS total,
                           SUM(CASE WHEN s.review_status='traded' THEN 1 ELSE 0 END) AS traded,
                           SUM(CASE WHEN s.review_status='ignored' THEN 1 ELSE 0 END) AS ignored,
                           SUM(CASE WHEN s.review_status='unreviewed' THEN 1 ELSE 0 END) AS unreviewed
                    FROM classified_signals s
                    {signal_where}
                    GROUP BY s.signal_class
                    ORDER BY s.signal_class''',
                signal_params,
            )).fetchall()

            trade_row = await (await db.execute(
                f'''SELECT COUNT(*) AS total,
                           SUM(CASE WHEN t.state='open' THEN 1 ELSE 0 END) AS open,
                           SUM(CASE WHEN t.state='closed' THEN 1 ELSE 0 END) AS closed,
                           SUM(CASE WHEN t.state='closed' AND t.return_pct > 0 THEN 1 ELSE 0 END) AS wins,
                           AVG(CASE WHEN t.state='closed' THEN t.return_pct END) AS avg_return
                    FROM manual_trades t
                    JOIN classified_signals s ON s.id=t.signal_id
                    {trade_where}''',
                trade_params,
            )).fetchone()

            source_rows = await (await db.execute(
                f'''SELECT s.username, COUNT(*) AS signals,
                           SUM(CASE WHEN s.review_status='traded' THEN 1 ELSE 0 END) AS traded,
                           AVG(o.directional_return_5m) AS avg_5m,
                           AVG(o.directional_return_15m) AS avg_15m,
                           AVG(o.directional_return_30m) AS avg_30m
                    FROM classified_signals s
                    LEFT JOIN signal_outcomes_v2 o ON o.signal_id=s.id
                    {signal_where}
                    GROUP BY s.username
                    ORDER BY signals DESC''',
                signal_params,
            )).fetchall()

            horizon_rows = await (await db.execute(
                f'''SELECT s.signal_class,
                           AVG(o.directional_return_1m) AS avg_1m,
                           AVG(o.directional_return_5m) AS avg_5m,
                           AVG(o.directional_return_15m) AS avg_15m,
                           AVG(o.directional_return_30m) AS avg_30m
                    FROM classified_signals s
                    LEFT JOIN signal_outcomes_v2 o ON o.signal_id=s.id
                    {signal_where}
                    GROUP BY s.signal_class
                    ORDER BY s.signal_class''',
                signal_params,
            )).fetchall()

            reason_clauses = list(trade_clauses) + ["t.state='closed'"]
            reason_where = 'WHERE ' + ' AND '.join(reason_clauses)
            close_reason_rows = await (await db.execute(
                f'''SELECT t.close_reason, COUNT(*) AS total, AVG(t.return_pct) AS avg_return
                    FROM manual_trades t
                    JOIN classified_signals s ON s.id=t.signal_id
                    {reason_where}
                    GROUP BY t.close_reason
                    ORDER BY total DESC''',
                trade_params,
            )).fetchall()

            closed = int(trade_row['closed'] or 0)
            wins = int(trade_row['wins'] or 0)
            return {
                'classes': [dict(row) for row in class_rows],
                'trades': {
                    'total': int(trade_row['total'] or 0),
                    'open': int(trade_row['open'] or 0),
                    'closed': closed,
                    'wins': wins,
                    'win_rate': (wins / closed * 100.0) if closed else None,
                    'avg_return': trade_row['avg_return'],
                },
                'sources': [dict(row) for row in source_rows],
                'horizons_by_class': [dict(row) for row in horizon_rows],
                'close_reasons': [dict(row) for row in close_reason_rows],
            }
        finally:
            await db.close()

    @staticmethod
    def _signal_row(row) -> dict:
        item = dict(row)
        item['entries'] = _decode(item.pop('entries_json', None), [])
        item['targets'] = _decode(item.pop('targets_json', None), [])
        item['analysis'] = _decode(item.pop('analysis_json', None), {})
        item['evidence'] = _decode(item.pop('evidence_json', None), {})
        item['requires_verification'] = bool(item.get('requires_verification'))
        return item
