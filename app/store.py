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


def _normalize_iso_bound(dt_str: str | None, is_end: bool = False) -> str | None:
    if not dt_str:
        return None
    s = str(dt_str).strip()
    if not s:
        return None
    if len(s) == 10 and s[4] == '-' and s[7] == '-':
        return f'{s}T23:59:59.999999+00:00' if is_end else f'{s}T00:00:00+00:00'
    return s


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

                CREATE TABLE IF NOT EXISTS paper_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    signal_class TEXT NOT NULL,
                    leverage INTEGER NOT NULL,
                    margin_usdt REAL NOT NULL,
                    notional_usdt REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    tp_price REAL,
                    sl_price REAL,
                    target_label TEXT,
                    state TEXT NOT NULL,
                    current_price REAL,
                    close_price REAL,
                    close_reason TEXT,
                    return_pct REAL,
                    pnl_usdt REAL,
                    opened_at TEXT NOT NULL,
                    closed_at TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(signal_id) REFERENCES classified_signals(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_classified_created ON classified_signals(post_created_at);
                CREATE INDEX IF NOT EXISTS idx_classified_class ON classified_signals(signal_class);
                CREATE INDEX IF NOT EXISTS idx_classified_source ON classified_signals(username);
                CREATE INDEX IF NOT EXISTS idx_classified_status ON classified_signals(review_status);
                CREATE INDEX IF NOT EXISTS idx_manual_state ON manual_trades(state);
                CREATE INDEX IF NOT EXISTS idx_paper_state ON paper_trades(state);
                CREATE INDEX IF NOT EXISTS idx_paper_signal ON paper_trades(signal_id);
                CREATE INDEX IF NOT EXISTS idx_paper_symbol ON paper_trades(symbol);
            ''')
            try:
                await db.execute('ALTER TABLE paper_trades ADD COLUMN target_label TEXT')
            except Exception:
                pass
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
                '''SELECT s.*, p.text AS post_text, p.media_json,
                          t.id AS trade_id, t.state AS trade_state,
                          t.traded_at, t.open_price, t.closed_at, t.close_price,
                          t.close_reason, t.return_pct
                   FROM classified_signals s
                   LEFT JOIN posts p ON p.id=s.post_id
                   LEFT JOIN manual_trades t ON t.signal_id=s.id
                   WHERE s.id=?''',
                (signal_id,),
            )).fetchone()
            return self._signal_row(row) if row else None
        finally:
            await db.close()

    async def list_signals(
        self,
        *,
        hours: int | None = 24,
        start_date: str | None = None,
        end_date: str | None = None,
        signal_class: str | None = None,
        source: str | None = None,
        status: str | None = None,
        side: str | None = None,
        limit: int = 1000,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list = []
        if start_date or end_date:
            if start_date:
                clauses.append('s.post_created_at >= ?')
                params.append(_normalize_iso_bound(start_date, is_end=False))
            if end_date:
                clauses.append('s.post_created_at <= ?')
                params.append(_normalize_iso_bound(end_date, is_end=True))
        elif hours is not None and hours > 0:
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
                f'''SELECT s.*, p.text AS post_text, p.media_json,
                           t.id AS trade_id, t.state AS trade_state,
                           t.traded_at, t.open_price, t.closed_at, t.close_price,
                           t.close_reason, t.return_pct
                    FROM classified_signals s
                    LEFT JOIN posts p ON p.id=s.post_id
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
        start_date: str | None = None,
        end_date: str | None = None,
        state: str | None = None,
        source: str | None = None,
        limit: int = 2000,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list = []
        if start_date or end_date:
            if start_date:
                clauses.append('t.traded_at >= ?')
                params.append(_normalize_iso_bound(start_date, is_end=False))
            if end_date:
                clauses.append('t.traded_at <= ?')
                params.append(_normalize_iso_bound(end_date, is_end=True))
        elif hours is not None and hours > 0:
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
                           s.targets_json, s.stop_loss, s.post_url, s.post_created_at,
                           p.text AS post_text, p.media_json
                    FROM manual_trades t
                    JOIN classified_signals s ON s.id=t.signal_id
                    LEFT JOIN posts p ON p.id=s.post_id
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
                item['media'] = _decode(item.pop('media_json', None), [])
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

    async def statistics(
        self,
        hours: int | None = 720,
        source: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict:
        signal_clauses: list[str] = []
        signal_params: list = []
        if start_date or end_date:
            if start_date:
                signal_clauses.append('s.post_created_at >= ?')
                signal_params.append(_normalize_iso_bound(start_date, is_end=False))
            if end_date:
                signal_clauses.append('s.post_created_at <= ?')
                signal_params.append(_normalize_iso_bound(end_date, is_end=True))
        elif hours is not None and hours > 0:
            signal_clauses.append('s.post_created_at >= ?')
            signal_params.append((_utcnow() - timedelta(hours=hours)).isoformat())
        if source:
            signal_clauses.append('LOWER(s.username) = LOWER(?)')
            signal_params.append(source.lstrip('@'))
        signal_where = f"WHERE {' AND '.join(signal_clauses)}" if signal_clauses else ''

        trade_clauses: list[str] = []
        trade_params: list = []
        if start_date or end_date:
            if start_date:
                trade_clauses.append('t.traded_at >= ?')
                trade_params.append(_normalize_iso_bound(start_date, is_end=False))
            if end_date:
                trade_clauses.append('t.traded_at <= ?')
                trade_params.append(_normalize_iso_bound(end_date, is_end=True))
        elif hours is not None and hours > 0:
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
        item['media'] = _decode(item.pop('media_json', None), [])
        item['requires_verification'] = bool(item.get('requires_verification'))
        return item

    async def create_paper_trade(
        self,
        *,
        signal_id: int,
        symbol: str,
        side: str,
        signal_class: str,
        leverage: int,
        margin_usdt: float,
        notional_usdt: float,
        entry_price: float,
        tp_price: float | None = None,
        sl_price: float | None = None,
        target_label: str | None = None,
    ) -> int:
        db = await self._connect()
        try:
            now = _utcnow().isoformat()
            cur = await db.execute(
                '''INSERT INTO paper_trades
                   (signal_id, symbol, side, signal_class, leverage, margin_usdt,
                    notional_usdt, entry_price, tp_price, sl_price, target_label, state,
                    current_price, opened_at, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)''',
                (
                    signal_id,
                    symbol.upper(),
                    side.upper(),
                    signal_class.upper(),
                    int(leverage),
                    float(margin_usdt),
                    float(notional_usdt),
                    float(entry_price),
                    float(tp_price) if tp_price is not None else None,
                    float(sl_price) if sl_price is not None else None,
                    str(target_label) if target_label else None,
                    float(entry_price),
                    now,
                    now,
                ),
            )
            await db.commit()
            return int(cur.lastrowid)
        finally:
            await db.close()

    async def get_paper_trade_by_signal_id(self, signal_id: int) -> dict | None:
        db = await self._connect()
        try:
            row = await (await db.execute('SELECT * FROM paper_trades WHERE signal_id = ? ORDER BY id ASC LIMIT 1', (signal_id,))).fetchone()
            return dict(row) if row else None
        finally:
            await db.close()

    async def get_paper_trades_by_signal_id(self, signal_id: int) -> list[dict]:
        db = await self._connect()
        try:
            rows = await (await db.execute('SELECT * FROM paper_trades WHERE signal_id = ? ORDER BY id ASC', (signal_id,))).fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    async def get_open_paper_trades(self) -> list[dict]:
        db = await self._connect()
        try:
            rows = await (await db.execute(
                'SELECT * FROM paper_trades WHERE state = "open" ORDER BY opened_at DESC'
            )).fetchall()
            return [dict(r) for r in rows]
        finally:
            await db.close()

    async def list_paper_trades(
        self,
        state: str | None = None,
        limit: int = 200,
        hours: int | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        source: str | None = None,
    ) -> list[dict]:
        db = await self._connect()
        try:
            clauses = []
            params = []
            if state:
                clauses.append('p.state = ?')
                params.append(state)
            if start_date or end_date:
                if start_date:
                    clauses.append('p.opened_at >= ?')
                    params.append(_normalize_iso_bound(start_date, is_end=False))
                if end_date:
                    clauses.append('p.opened_at <= ?')
                    params.append(_normalize_iso_bound(end_date, is_end=True))
            elif hours is not None and hours > 0:
                clauses.append('p.opened_at >= ?')
                params.append((_utcnow() - timedelta(hours=hours)).isoformat())
            if source:
                clauses.append('LOWER(s.username) = LOWER(?)')
                params.append(source.lstrip('@'))
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ''
            params.append(max(1, min(int(limit), 5000)))
            rows = await (await db.execute(
                f'''SELECT p.*, s.username, s.post_url, s.post_created_at,
                           s.entry_kind, s.entries_json, s.entry_low, s.entry_high,
                           s.targets_json, s.stop_loss,
                           post.text AS post_text, post.media_json
                    FROM paper_trades p
                    LEFT JOIN classified_signals s ON s.id = p.signal_id
                    LEFT JOIN posts post ON post.id = s.post_id
                    {where}
                    ORDER BY p.id DESC
                    LIMIT ?''',
                params,
            )).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item['entries'] = _decode(item.pop('entries_json', None), [])
                item['targets'] = _decode(item.pop('targets_json', None), [])
                item['media'] = _decode(item.pop('media_json', None), [])
                result.append(item)
            return result
        finally:
            await db.close()

    async def close_paper_trade(
        self,
        trade_id: int,
        *,
        close_price: float,
        close_reason: str,
        return_pct: float,
        pnl_usdt: float,
    ) -> bool:
        db = await self._connect()
        try:
            now = _utcnow().isoformat()
            cur = await db.execute(
                '''UPDATE paper_trades
                   SET state = 'closed',
                       close_price = ?,
                       close_reason = ?,
                       return_pct = ?,
                       pnl_usdt = ?,
                       closed_at = ?
                   WHERE id = ? AND state = 'open' ''',
                (
                    float(close_price),
                    str(close_reason),
                    float(return_pct),
                    float(pnl_usdt),
                    now,
                    int(trade_id),
                ),
            )
            await db.commit()
            return cur.rowcount > 0
        finally:
            await db.close()

    async def get_paper_account_summary(
        self,
        initial_balance: float = 20.0,
        margin_pct: float = 5.0,
        max_exposure_pct: float = 50.0,
    ) -> dict:
        db = await self._connect()
        try:
            closed_stats = await (await db.execute(
                '''SELECT COUNT(*) as total_closed,
                          COALESCE(SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END), 0) as wins,
                          COALESCE(SUM(pnl_usdt), 0.0) as realized_pnl,
                          COALESCE(AVG(return_pct), 0.0) as avg_return
                   FROM paper_trades
                   WHERE state = 'closed' '''
            )).fetchone()

            open_stats = await (await db.execute(
                '''SELECT COUNT(*) as total_open,
                          COALESCE(SUM(margin_usdt), 0.0) as locked_margin
                   FROM paper_trades
                   WHERE state = 'open' '''
            )).fetchone()

            total_closed = int(closed_stats['total_closed'] or 0)
            wins = int(closed_stats['wins'] or 0)
            realized_pnl = round(float(closed_stats['realized_pnl'] or 0.0), 4)
            avg_return = round(float(closed_stats['avg_return'] or 0.0), 2)
            win_rate = round((wins / total_closed * 100.0), 1) if total_closed else None

            total_open = int(open_stats['total_open'] or 0)
            locked_margin = round(float(open_stats['locked_margin'] or 0.0), 2)

            current_balance = max(0.0, round(initial_balance + realized_pnl, 4))
            max_exposure_amount = round(current_balance * (max_exposure_pct / 100.0), 2)
            available_margin = max(0.0, round(max_exposure_amount - locked_margin, 2))
            next_trade_margin = max(0.1, min(available_margin, round(current_balance * (margin_pct / 100.0), 2))) if available_margin >= 0.1 else 0.0

            return {
                'initial_balance': initial_balance,
                'current_balance': current_balance,
                'realized_pnl': realized_pnl,
                'locked_margin': locked_margin,
                'max_exposure_amount': max_exposure_amount,
                'available_margin': available_margin,
                'next_trade_margin': next_trade_margin,
                'total_open': total_open,
                'total_closed': total_closed,
                'wins': wins,
                'win_rate': win_rate,
                'avg_return': avg_return,
            }
        finally:
            await db.close()

    async def get_paper_source_analytics(
        self,
        hours: int | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        source: str | None = None,
    ) -> list[dict]:
        """Aggregate paper trade profitability and win rates grouped by signal provider (author)."""
        clauses = []
        params = []
        if start_date or end_date:
            if start_date:
                clauses.append('p.opened_at >= ?')
                params.append(_normalize_iso_bound(start_date, is_end=False))
            if end_date:
                clauses.append('p.opened_at <= ?')
                params.append(_normalize_iso_bound(end_date, is_end=True))
        elif hours is not None and hours > 0:
            clauses.append('p.opened_at >= ?')
            params.append((_utcnow() - timedelta(hours=hours)).isoformat())
        if source:
            clauses.append('LOWER(s.username) = LOWER(?)')
            params.append(source.lstrip('@'))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ''
        db = await self._connect()
        try:
            rows = await (await db.execute(
                f'''SELECT s.username,
                          COUNT(*) as total_trades,
                          SUM(CASE WHEN p.state = 'open' THEN 1 ELSE 0 END) as open_trades,
                          SUM(CASE WHEN p.state = 'closed' THEN 1 ELSE 0 END) as closed_trades,
                          SUM(CASE WHEN p.state = 'closed' AND p.pnl_usdt > 0 THEN 1 ELSE 0 END) as wins,
                          SUM(CASE WHEN p.state = 'closed' AND p.pnl_usdt <= 0 THEN 1 ELSE 0 END) as losses,
                          COALESCE(SUM(CASE WHEN p.state = 'closed' THEN p.pnl_usdt ELSE 0 END), 0.0) as realized_pnl,
                          COALESCE(AVG(CASE WHEN p.state = 'closed' THEN p.return_pct ELSE NULL END), 0.0) as avg_return
                   FROM paper_trades p
                   JOIN classified_signals s ON s.id = p.signal_id
                   {where}
                   GROUP BY s.username
                   ORDER BY realized_pnl DESC, total_trades DESC''',
                params,
            )).fetchall()

            result = []
            for r in rows:
                item = dict(r)
                closed = int(item['closed_trades'] or 0)
                wins = int(item['wins'] or 0)
                item['win_rate'] = round((wins / closed * 100.0), 1) if closed > 0 else None
                item['realized_pnl'] = round(float(item['realized_pnl'] or 0.0), 4)
                item['avg_return'] = round(float(item['avg_return'] or 0.0), 2)
                result.append(item)
            return result
        finally:
            await db.close()

