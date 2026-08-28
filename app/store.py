import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median

import aiosqlite

from .models import PaperExit, PaperFunding, PaperTrade, Signal, SocialPost


HORIZON_COLUMNS = {
    '30s': ('price_30s', 'return_30s', 'directional_return_30s'),
    '1m': ('price_1m', 'return_1m', 'directional_return_1m'),
    '5m': ('price_5m', 'return_5m', 'directional_return_5m'),
    '15m': ('price_15m', 'return_15m', 'directional_return_15m'),
    '30m': ('price_30m', 'return_30m', 'directional_return_30m'),
}


class Store:
    def __init__(self, path: str):
        self.path = path

    async def init(self) -> None:
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('PRAGMA journal_mode=WAL')
            await db.execute('PRAGMA synchronous=NORMAL')
            await db.execute('PRAGMA busy_timeout=15000')

            # Raeved historically used the generic table name `trades` for its
            # paper fills. Freqtrade also owns a completely different `trades`
            # table, so a shared SQLite file is only safe after moving Raeved's
            # legacy table out of Freqtrade's namespace. Detect the legacy table
            # by schema rather than by name alone so a real Freqtrade table is
            # never renamed on subsequent starts.
            existing_tables = {
                row[0]
                for row in await (await db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )).fetchall()
            }
            if 'trades' in existing_tables:
                trade_columns = {
                    row[1]
                    for row in await (await db.execute('PRAGMA table_info(trades)')).fetchall()
                }
                legacy_raeved_columns = {
                    'id', 'signal_post_id', 'symbol', 'side', 'quantity',
                    'signal_price', 'fill_price', 'fee_usdt', 'notional_usdt', 'created_at',
                }
                if legacy_raeved_columns.issubset(trade_columns):
                    if 'paper_trades' in existing_tables:
                        raise RuntimeError(
                            'Both legacy Raeved trades and paper_trades exist; refusing an ambiguous migration.'
                        )
                    await db.execute('ALTER TABLE trades RENAME TO paper_trades')
                    await db.execute('DROP INDEX IF EXISTS idx_trades_created_at')
                    existing_tables.discard('trades')
                    existing_tables.add('paper_trades')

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
                CREATE TABLE IF NOT EXISTS signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    score REAL NOT NULL,
                    reason TEXT NOT NULL,
                    analysis_json TEXT NOT NULL,
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS signal_decisions (
                    signal_id INTEGER PRIMARY KEY,
                    decision_version TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    market_features_json TEXT NOT NULL,
                    gate_results_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shadow_plan_lifecycles (
                    signal_id INTEGER PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    targets_json TEXT NOT NULL,
                    stop_loss REAL NOT NULL,
                    weighted_target_rr REAL,
                    activated_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    targets_hit INTEGER NOT NULL DEFAULT 0,
                    first_tp_at TEXT,
                    completed_tp_at TEXT,
                    stop_at TEXT,
                    resolved_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_trades (
                    id TEXT PRIMARY KEY,
                    signal_post_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    signal_price REAL NOT NULL,
                    fill_price REAL NOT NULL,
                    fee_usdt REAL NOT NULL,
                    notional_usdt REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_exit_events (
                    id TEXT PRIMARY KEY,
                    parent_trade_id TEXT NOT NULL,
                    signal_post_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    position_side TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    trigger_type TEXT NOT NULL,
                    trigger_index INTEGER,
                    trigger_price REAL NOT NULL,
                    fill_price REAL NOT NULL,
                    fee_usdt REAL NOT NULL,
                    realized_pnl_usdt REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_funding_events (
                    id TEXT PRIMARY KEY,
                    parent_trade_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    position_side TEXT NOT NULL,
                    funding_rate REAL NOT NULL,
                    mark_price REAL NOT NULL,
                    payment_usdt REAL NOT NULL,
                    funding_time TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS signal_outcomes (
                    signal_id INTEGER PRIMARY KEY,
                    post_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    side TEXT NOT NULL,
                    score REAL NOT NULL,
                    market_supported INTEGER NOT NULL DEFAULT 0,
                    baseline_price REAL,
                    baseline_at TEXT,
                    source_time_price REAL,
                    source_time_price_at TEXT,
                    source_time_price_method TEXT,
                    source_to_detection_return_pct REAL,
                    source_to_detection_directional_return_pct REAL,
                    post_created_at TEXT NOT NULL,
                    detected_at TEXT NOT NULL,
                    ai_started_at TEXT NOT NULL,
                    ai_completed_at TEXT NOT NULL,
                    price_ready_at TEXT,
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
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS equity_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    cash_usdt REAL NOT NULL,
                    equity_usdt REAL NOT NULL,
                    positions_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runtime_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_account_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_posts_detected_at ON posts(detected_at);
                CREATE INDEX IF NOT EXISTS idx_signals_created_at ON signals(created_at);
                CREATE INDEX IF NOT EXISTS idx_signals_username ON signals(username);
                CREATE INDEX IF NOT EXISTS idx_paper_trades_created_at ON paper_trades(created_at);
                CREATE INDEX IF NOT EXISTS idx_exit_events_created_at ON paper_exit_events(created_at);
                CREATE INDEX IF NOT EXISTS idx_exit_events_parent_trade ON paper_exit_events(parent_trade_id);
                CREATE INDEX IF NOT EXISTS idx_funding_events_time ON paper_funding_events(funding_time);
                CREATE INDEX IF NOT EXISTS idx_outcomes_username ON signal_outcomes(username);
                CREATE INDEX IF NOT EXISTS idx_outcomes_baseline_at ON signal_outcomes(baseline_at);
                CREATE INDEX IF NOT EXISTS idx_equity_timestamp ON equity_snapshots(timestamp);
            ''')

            columns = {
                row[1]
                for row in await (await db.execute('PRAGMA table_info(signal_outcomes)')).fetchall()
            }
            migrations = {
                'source_time_price': 'REAL',
                'source_time_price_at': 'TEXT',
                'source_time_price_method': 'TEXT',
                'source_to_detection_return_pct': 'REAL',
                'source_to_detection_directional_return_pct': 'REAL',
                'price_30m': 'REAL',
                'return_30m': 'REAL',
                'directional_return_30m': 'REAL',
            }
            for name, ddl in migrations.items():
                if name not in columns:
                    await db.execute(f'ALTER TABLE signal_outcomes ADD COLUMN {name} {ddl}')
            signal_columns = {
                row[1] for row in await (await db.execute('PRAGMA table_info(signals)')).fetchall()
            }
            if 'evidence_json' not in signal_columns:
                await db.execute("ALTER TABLE signals ADD COLUMN evidence_json TEXT NOT NULL DEFAULT '{}'")
            post_columns = {row[1] for row in await (await db.execute('PRAGMA table_info(posts)')).fetchall()}
            if 'media_type' not in post_columns:
                await db.execute('ALTER TABLE posts ADD COLUMN media_type TEXT')
            if 'media_json' not in post_columns:
                await db.execute("ALTER TABLE posts ADD COLUMN media_json TEXT NOT NULL DEFAULT '[]'")
            await db.commit()

    async def save_post_if_new(self, post: SocialPost) -> bool:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            cur = await db.execute(
                '''INSERT OR IGNORE INTO posts (
                   id, username, text, created_at, detected_at, url, media_type, media_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    post.id, post.username, post.text, post.created_at.isoformat(), post.detected_at.isoformat(),
                    post.url, post.media_type, json.dumps(post.media_urls),
                ),
            )
            await db.commit()
            return cur.rowcount == 1

    async def save_signal(self, signal: Signal) -> int:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            cur = await db.execute(
                '''INSERT INTO signals (post_id, username, symbol, side, score, reason, analysis_json, evidence_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    signal.post_id,
                    signal.username,
                    signal.symbol,
                    signal.side,
                    signal.score,
                    signal.reason,
                    json.dumps(signal.analysis.model_dump(mode='json')),
                    json.dumps(signal.evidence.model_dump(mode='json')),
                    signal.created_at.isoformat(),
                ),
            )
            await db.commit()
            return int(cur.lastrowid)

    async def save_signal_decision(
        self,
        signal_id: int,
        evidence: dict,
        market_features: dict,
        gate_results: dict,
        decision_version: str = 'research-v1',
    ) -> None:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                '''INSERT INTO signal_decisions (
                       signal_id, decision_version, evidence_json, market_features_json,
                       gate_results_json, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(signal_id) DO UPDATE SET
                       market_features_json = excluded.market_features_json,
                       gate_results_json = excluded.gate_results_json,
                       updated_at = excluded.updated_at''',
                (
                    signal_id, decision_version, json.dumps(evidence), json.dumps(market_features),
                    json.dumps(gate_results), datetime.now(timezone.utc).isoformat(),
                ),
            )
            await db.commit()

    async def create_shadow_plan(self, signal_id: int, symbol: str, side: str, plan: dict) -> None:
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''INSERT OR IGNORE INTO shadow_plan_lifecycles (
                signal_id, symbol, side, entry_price, targets_json, stop_loss,
                weighted_target_rr, activated_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''', (
                signal_id, symbol, side, float(plan['entry_price']), json.dumps(plan['targets']),
                float(plan['stop_loss']), plan.get('weighted_target_rr'), now, now,
            ))
            await db.commit()

    async def advance_shadow_plans(self, prices: dict[str, float]) -> None:
        """Mark first/all TP or SL from fresh mark prices for frozen shadow plans."""
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM shadow_plan_lifecycles WHERE status = 'open'"
            )).fetchall()
            for row in rows:
                price = prices.get(str(row['symbol']).upper())
                if price is None or float(price) <= 0:
                    continue
                side = str(row['side']).upper()
                targets = [float(value) for value in json.loads(row['targets_json'])]
                hit = int(row['targets_hit'])
                stop_hit = (side == 'LONG' and price <= row['stop_loss']) or (side == 'SHORT' and price >= row['stop_loss'])
                if stop_hit:
                    await db.execute("UPDATE shadow_plan_lifecycles SET status='sl_hit', stop_at=?, resolved_at=?, updated_at=? WHERE signal_id=?", (now, now, now, row['signal_id']))
                    continue
                while hit < len(targets) and ((side == 'LONG' and price >= targets[hit]) or (side == 'SHORT' and price <= targets[hit])):
                    hit += 1
                if hit == int(row['targets_hit']):
                    continue
                status = 'all_targets_hit' if hit == len(targets) else 'open'
                await db.execute('''UPDATE shadow_plan_lifecycles SET targets_hit=?, first_tp_at=COALESCE(first_tp_at, ?),
                    completed_tp_at=CASE WHEN ?='all_targets_hit' THEN ? ELSE completed_tp_at END,
                    resolved_at=CASE WHEN ?='all_targets_hit' THEN ? ELSE resolved_at END, status=?, updated_at=? WHERE signal_id=?''',
                    (hit, now, status, now, status, now, status, now, row['signal_id']))
            await db.commit()

    async def shadow_plan_analytics(self, window_hours: int) -> dict:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=window_hours)).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = [dict(row) for row in await (await db.execute(
                'SELECT * FROM shadow_plan_lifecycles WHERE activated_at >= ? ORDER BY activated_at DESC', (cutoff,)
            )).fetchall()]
        resolved = [row for row in rows if row.get('resolved_at')]
        tp1 = [row for row in rows if row.get('first_tp_at')]
        full = [row for row in rows if row.get('status') == 'all_targets_hit']
        stopped = [row for row in rows if row.get('status') == 'sl_hit']
        def durations(items, field):
            values=[]
            for row in items:
                try: values.append((datetime.fromisoformat(row[field])-datetime.fromisoformat(row['activated_at'])).total_seconds())
                except (KeyError, TypeError, ValueError): pass
            return round(sum(values)/len(values), 2) if values else None
        return {
            'activated': len(rows), 'open': sum(row.get('status') == 'open' for row in rows),
            'resolved': len(resolved), 'tp1_hit': len(tp1), 'all_targets_hit': len(full), 'sl_hit': len(stopped),
            'tp1_before_resolution_pct': round((len(tp1)/len(resolved))*100, 3) if resolved else None,
            'all_targets_before_sl_pct': round((len(full)/len(resolved))*100, 3) if resolved else None,
            'avg_seconds_to_tp1': durations(tp1, 'first_tp_at'),
            'avg_seconds_to_all_targets': durations(full, 'completed_tp_at'),
            'avg_seconds_to_sl': durations(stopped, 'stop_at'),
            'avg_planned_weighted_rr': _avg([row.get('weighted_target_rr') for row in rows]),
        }

    async def save_trade(self, trade: PaperTrade) -> None:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                'INSERT INTO paper_trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    trade.id,
                    trade.signal_post_id,
                    trade.symbol,
                    trade.side,
                    trade.quantity,
                    trade.signal_price,
                    trade.fill_price,
                    trade.fee_usdt,
                    trade.notional_usdt,
                    trade.created_at.isoformat(),
                ),
            )
            await db.commit()

    async def save_trade_and_account_state(self, trade: PaperTrade, state: dict) -> None:
        """Persist a fill and its resulting account state in one transaction."""
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('BEGIN IMMEDIATE')
            try:
                await db.execute(
                    'INSERT INTO paper_trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (
                        trade.id, trade.signal_post_id, trade.symbol, trade.side,
                        trade.quantity, trade.signal_price, trade.fill_price,
                        trade.fee_usdt, trade.notional_usdt, trade.created_at.isoformat(),
                    ),
                )
                await db.execute(
                    '''INSERT INTO paper_account_state (id, state_json, updated_at)
                       VALUES (1, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at''',
                    (json.dumps(state), now),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    async def save_exit(self, exit_event: PaperExit) -> None:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                '''INSERT INTO paper_exit_events (
                       id, parent_trade_id, signal_post_id, username, symbol,
                       position_side, quantity, trigger_type, trigger_index,
                       trigger_price, fill_price, fee_usdt, realized_pnl_usdt, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    exit_event.id,
                    exit_event.parent_trade_id,
                    exit_event.signal_post_id,
                    exit_event.username,
                    exit_event.symbol,
                    exit_event.position_side,
                    exit_event.quantity,
                    exit_event.trigger_type,
                    exit_event.trigger_index,
                    exit_event.trigger_price,
                    exit_event.fill_price,
                    exit_event.fee_usdt,
                    exit_event.realized_pnl_usdt,
                    exit_event.created_at.isoformat(),
                ),
            )
            await db.commit()

    async def save_exits_and_account_state(self, exits: list[PaperExit], state: dict) -> None:
        """Persist a batch of exits and the final account state atomically."""
        if not exits:
            return
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('BEGIN IMMEDIATE')
            try:
                await db.executemany(
                    '''INSERT INTO paper_exit_events (
                       id, parent_trade_id, signal_post_id, username, symbol,
                       position_side, quantity, trigger_type, trigger_index,
                       trigger_price, fill_price, fee_usdt, realized_pnl_usdt, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    [
                        (
                            event.id, event.parent_trade_id, event.signal_post_id, event.username,
                            event.symbol, event.position_side, event.quantity, event.trigger_type,
                            event.trigger_index, event.trigger_price, event.fill_price,
                            event.fee_usdt, event.realized_pnl_usdt, event.created_at.isoformat(),
                        )
                        for event in exits
                    ],
                )
                await db.execute(
                    '''INSERT INTO paper_account_state (id, state_json, updated_at)
                       VALUES (1, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at''',
                    (json.dumps(state), now),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    async def save_funding_and_account_state(self, events: list[PaperFunding], state: dict) -> None:
        if not events:
            return
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('BEGIN IMMEDIATE')
            try:
                await db.executemany(
                    '''INSERT OR IGNORE INTO paper_funding_events (
                       id, parent_trade_id, symbol, position_side, funding_rate,
                       mark_price, payment_usdt, funding_time, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    [
                        (event.id, event.parent_trade_id, event.symbol, event.position_side,
                         event.funding_rate, event.mark_price, event.payment_usdt,
                         event.funding_time.isoformat(), event.created_at.isoformat())
                        for event in events
                    ],
                )
                await db.execute(
                    '''INSERT INTO paper_account_state (id, state_json, updated_at)
                       VALUES (1, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at''',
                    (json.dumps(state), now),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    async def get_paper_account_state(self) -> dict | None:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            row = await (await db.execute(
                'SELECT state_json FROM paper_account_state WHERE id = 1'
            )).fetchone()
        if not row:
            return None
        try:
            value = json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return None
        return value if isinstance(value, dict) else None

    async def daily_loss_limit_reached(
        self,
        current_equity: float,
        starting_cash: float,
        max_loss_pct: float,
        now: datetime | None = None,
    ) -> bool:
        """Check drawdown from the first recorded equity of the current UTC day."""
        if max_loss_pct <= 0:
            return False
        now = now or datetime.now(timezone.utc)
        day_start = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        async with aiosqlite.connect(self.path, timeout=15) as db:
            row = await (await db.execute(
                '''SELECT equity_usdt FROM equity_snapshots
                   WHERE timestamp >= ? ORDER BY timestamp ASC LIMIT 1''',
                (day_start.isoformat(),),
            )).fetchone()
        baseline = float(row[0]) if row else float(starting_cash)
        return baseline > 0 and float(current_equity) <= baseline * (1 - float(max_loss_pct))

    async def create_signal_outcome(
        self,
        signal_id: int,
        signal: Signal,
        post: SocialPost,
        ai_started_at: datetime,
        ai_completed_at: datetime,
        baseline_price: float | None,
        baseline_at: datetime | None,
        price_ready_at: datetime | None,
        market_supported: bool,
        source_time_price: float | None = None,
        source_time_price_at: datetime | None = None,
        source_time_price_method: str | None = None,
        source_to_detection_return_pct: float | None = None,
        source_to_detection_directional_return_pct: float | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                '''INSERT OR REPLACE INTO signal_outcomes (
                       signal_id, post_id, username, symbol, direction, side, score,
                       market_supported, baseline_price, baseline_at,
                       source_time_price, source_time_price_at, source_time_price_method,
                       source_to_detection_return_pct, source_to_detection_directional_return_pct,
                       post_created_at, detected_at, ai_started_at, ai_completed_at,
                       price_ready_at, updated_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    signal_id,
                    signal.post_id,
                    signal.username,
                    signal.symbol,
                    signal.analysis.direction,
                    signal.side,
                    signal.score,
                    int(market_supported),
                    baseline_price,
                    baseline_at.isoformat() if baseline_at else None,
                    source_time_price,
                    source_time_price_at.isoformat() if source_time_price_at else None,
                    source_time_price_method,
                    source_to_detection_return_pct,
                    source_to_detection_directional_return_pct,
                    post.created_at.isoformat(),
                    post.detected_at.isoformat(),
                    ai_started_at.isoformat(),
                    ai_completed_at.isoformat(),
                    price_ready_at.isoformat() if price_ready_at else None,
                    now,
                ),
            )
            await db.commit()

    async def update_signal_outcome_sample(
        self,
        signal_id: int,
        horizon: str,
        price: float,
        raw_return_pct: float,
        directional_return_pct: float,
    ) -> None:
        columns = HORIZON_COLUMNS.get(horizon)
        if not columns:
            raise ValueError(f'Unsupported outcome horizon: {horizon}')
        price_col, return_col, directional_col = columns
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                f'''UPDATE signal_outcomes
                    SET {price_col} = ?, {return_col} = ?, {directional_col} = ?, updated_at = ?
                    WHERE signal_id = ?''',
                (price, raw_return_pct, directional_return_pct, now, signal_id),
            )
            await db.commit()

    async def pending_outcome_samples(self) -> list[dict]:
        """Return market-backed outcomes with at least one missing horizon."""
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                '''SELECT signal_id, symbol, direction, baseline_price, baseline_at,
                          price_30s, price_1m, price_5m, price_15m, price_30m
                   FROM signal_outcomes
                   WHERE market_supported = 1 AND baseline_price > 0 AND baseline_at IS NOT NULL
                     AND (price_30s IS NULL OR price_1m IS NULL OR price_5m IS NULL OR price_15m IS NULL OR price_30m IS NULL)'''
            )).fetchall()
        return [dict(row) for row in rows]

    async def save_equity_snapshot(
        self,
        cash_usdt: float,
        equity_usdt: float,
        positions: dict[str, float],
    ) -> None:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                '''INSERT INTO equity_snapshots (timestamp, cash_usdt, equity_usdt, positions_json)
                   VALUES (?, ?, ?, ?)''',
                (
                    datetime.now(timezone.utc).isoformat(),
                    cash_usdt,
                    equity_usdt,
                    json.dumps(positions),
                ),
            )
            await db.commit()

    async def get_runtime_settings(self) -> dict:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute('SELECT key, value_json FROM runtime_settings')).fetchall()
        result = {}
        for row in rows:
            try:
                result[row['key']] = json.loads(row['value_json'])
            except json.JSONDecodeError:
                continue
        return result

    async def set_runtime_settings(self, values: dict) -> None:
        if not values:
            return
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            for key, value in values.items():
                await db.execute(
                    '''INSERT INTO runtime_settings (key, value_json, updated_at)
                       VALUES (?, ?, ?)
                       ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at''',
                    (key, json.dumps(value), now),
                )
            await db.commit()

    async def clear_runtime_settings(self) -> None:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('DELETE FROM runtime_settings')
            await db.commit()

    async def recent_activity(self, limit: int = 50) -> dict:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            posts = [dict(r) for r in await (await db.execute(
                'SELECT * FROM posts ORDER BY detected_at DESC LIMIT ?', (limit,))).fetchall()]
            signals = [dict(r) for r in await (await db.execute(
                'SELECT * FROM signals ORDER BY created_at DESC LIMIT ?', (limit,))).fetchall()]
            trades = [dict(r) for r in await (await db.execute(
                'SELECT * FROM paper_trades ORDER BY created_at DESC LIMIT ?', (limit,))).fetchall()]
            exits = [dict(r) for r in await (await db.execute(
                'SELECT * FROM paper_exit_events ORDER BY created_at DESC LIMIT ?', (limit,))).fetchall()]
        return {'posts': posts, 'signals': signals, 'trades': trades, 'exits': exits}

    async def analytics(
        self,
        window_hours: int = 24,
        source: str | None = None,
        min_score: float = 0,
    ) -> dict:
        window_hours = max(1, min(int(window_hours), 24 * 90))
        cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)
        cutoff_iso = cutoff.isoformat()
        clauses = ['s.created_at >= ?', 's.score >= ?']
        params: list = [cutoff_iso, float(min_score)]
        if source:
            clauses.append('s.username = ?')
            params.append(source)
        where = ' AND '.join(clauses)

        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            rows = [dict(r) for r in await (await db.execute(
                f'''SELECT
                        s.id AS signal_id,
                        s.post_id,
                        s.username,
                        s.symbol,
                        s.side,
                        s.score,
                        s.reason,
                        s.analysis_json,
                        s.created_at AS signal_created_at,
                        d.market_features_json AS decision_market_features_json,
                        p.text AS post_text,
                        p.url AS post_url,
                        p.created_at AS post_created_at_db,
                        p.detected_at AS detected_at_db,
                        o.direction,
                        o.market_supported,
                        o.baseline_price,
                        o.baseline_at,
                        o.source_time_price,
                        o.source_time_price_at,
                        o.source_time_price_method,
                        o.source_to_detection_return_pct,
                        o.source_to_detection_directional_return_pct,
                        o.post_created_at,
                        o.detected_at,
                        o.ai_started_at,
                        o.ai_completed_at,
                        o.price_ready_at,
                        o.price_30s,
                        o.return_30s,
                        o.directional_return_30s,
                        o.price_1m,
                        o.return_1m,
                        o.directional_return_1m,
                        o.price_5m,
                        o.return_5m,
                        o.directional_return_5m,
                        o.price_15m,
                        o.return_15m,
                        o.directional_return_15m,
                        o.price_30m,
                        o.return_30m,
                        o.directional_return_30m
                    FROM signals s
                    LEFT JOIN posts p ON p.id = s.post_id
                    LEFT JOIN signal_outcomes o ON o.signal_id = s.id
                    LEFT JOIN signal_decisions d ON d.signal_id = s.id
                    WHERE {where}
                    ORDER BY s.created_at DESC''',
                params,
            )).fetchall()]

            trades = [dict(r) for r in await (await db.execute(
                'SELECT * FROM paper_trades WHERE created_at >= ? ORDER BY created_at DESC',
                (cutoff_iso,),
            )).fetchall()]
            exits = [dict(r) for r in await (await db.execute(
                'SELECT * FROM paper_exit_events WHERE created_at >= ? ORDER BY created_at DESC',
                (cutoff_iso,),
            )).fetchall()]

            equity_rows = [dict(r) for r in await (await db.execute(
                '''SELECT timestamp, cash_usdt, equity_usdt
                   FROM equity_snapshots WHERE timestamp >= ? ORDER BY timestamp ASC''',
                (cutoff_iso,),
            )).fetchall()]

            post_count = int((await (await db.execute(
                'SELECT COUNT(*) FROM posts WHERE detected_at >= ?', (cutoff_iso,))).fetchone())[0])

        trade_keys = defaultdict(int)
        for trade in trades:
            trade_keys[(trade['signal_post_id'], trade['symbol'])] += 1

        horizon_map = {
            '30s': 'directional_return_30s',
            '1m': 'directional_return_1m',
            '5m': 'directional_return_5m',
            '15m': 'directional_return_15m',
            '30m': 'directional_return_30m',
        }
        horizons = {
            label: _return_stats([row.get(column) for row in rows])
            for label, column in horizon_map.items()
        }

        detection_latencies = []
        ai_latencies = []
        decision_latencies = []
        total_latencies = []
        for row in rows:
            post_created = _parse_dt(row.get('post_created_at') or row.get('post_created_at_db'))
            detected = _parse_dt(row.get('detected_at') or row.get('detected_at_db'))
            ai_started = _parse_dt(row.get('ai_started_at'))
            ai_completed = _parse_dt(row.get('ai_completed_at'))
            price_ready = _parse_dt(row.get('price_ready_at'))
            if post_created and detected:
                detection_latencies.append((detected - post_created).total_seconds())
            if ai_started and ai_completed:
                ai_latencies.append((ai_completed - ai_started).total_seconds())
            if detected and price_ready:
                decision_latencies.append((price_ready - detected).total_seconds())
            if post_created and price_ready:
                total_latencies.append((price_ready - post_created).total_seconds())

        source_groups: dict[str, list[dict]] = defaultdict(list)
        event_groups: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            source_groups[row['username']].append(row)
            analysis = _analysis_payload(row.get('analysis_json'))
            event_type = analysis.get('event_type', 'other')
            event_groups[event_type].append(row)

        sources = []
        for username, group in source_groups.items():
            sources.append(_group_stats(username, group, trade_keys))
        sources.sort(key=lambda item: (item['avg_5m_pct'] is not None, item['avg_5m_pct'] or -999, item['signals']), reverse=True)

        event_types = []
        for event_type, group in event_groups.items():
            item = _group_stats(event_type, group, trade_keys)
            item['event_type'] = item.pop('name')
            event_types.append(item)
        event_types.sort(key=lambda item: item['signals'], reverse=True)

        score_bands = []
        for label, low, high in [
            ('0–39', 0, 40),
            ('40–59', 40, 60),
            ('60–74', 60, 75),
            ('75–84', 75, 85),
            ('85+', 85, 101),
        ]:
            group = [row for row in rows if low <= float(row['score']) < high]
            stats = _group_stats(label, group, trade_keys)
            stats['band'] = stats.pop('name')
            score_bands.append(stats)

        volume_buckets: dict[str, int] = defaultdict(int)
        for row in rows:
            dt = _parse_dt(row.get('signal_created_at'))
            if not dt:
                continue
            volume_buckets[_bucket_time(dt, window_hours)] += 1
        signal_volume = [
            {'time': key, 'signals': volume_buckets[key]}
            for key in sorted(volume_buckets)
        ]

        score_vs_5m = [
            {
                'score': float(row['score']),
                'return_pct': float(row['directional_return_5m']),
                'source': row['username'],
                'symbol': row['symbol'],
            }
            for row in rows
            if row.get('directional_return_5m') is not None
        ]

        # This is an acceptance report for paper/shadow research, not a claim
        # that the strategy is fit for live trading. Score is source quality, so
        # it is deliberately not presented as a calibrated win probability.
        completed_5m = [
            row for row in rows
            if row['side'] != 'NONE' and row.get('directional_return_5m') is not None
        ]
        completed_15m = [
            row for row in rows
            if row['side'] != 'NONE' and row.get('directional_return_15m') is not None
        ]
        completed_30m = [
            row for row in rows
            if row['side'] != 'NONE' and row.get('directional_return_30m') is not None
        ]
        returns_5m = [float(row['directional_return_5m']) for row in completed_5m]
        returns_15m = [float(row['directional_return_15m']) for row in completed_15m]
        returns_30m = [float(row['directional_return_30m']) for row in completed_30m]
        win_rate_15m = (
            (sum(value > 0 for value in returns_15m) / len(returns_15m)) * 100
            if returns_15m else None
        )
        avg_return_15m = _avg(returns_15m)
        win_rate_30m = (
            (sum(value > 0 for value in returns_30m) / len(returns_30m)) * 100
            if returns_30m else None
        )
        avg_return_5m = _avg(returns_5m)
        avg_return_30m = _avg(returns_30m)
        validation = {
            'mode': 'research-only',
            'completed_actionable_5m': len(completed_5m),
            'completed_actionable_15m': len(completed_15m),
            'completed_actionable_30m': len(completed_30m),
            'win_rate_15m_pct': round(win_rate_15m, 3) if win_rate_15m is not None else None,
            'win_rate_30m_pct': round(win_rate_30m, 3) if win_rate_30m is not None else None,
            'avg_directional_return_5m_pct': avg_return_5m,
            'avg_directional_return_15m_pct': avg_return_15m,
            'avg_directional_return_30m_pct': avg_return_30m,
            'minimum_sample_size': 200,
            'minimum_win_rate_pct': 52.0,
            'minimum_avg_return_pct': 0.10,
            'sample_size_pass': len(completed_30m) >= 200,
            'win_rate_pass': win_rate_30m is not None and win_rate_30m >= 52.0,
            'five_minute_return_pass': avg_return_5m is not None and avg_return_5m >= 0.0,
            'fifteen_minute_return_pass': avg_return_15m is not None and avg_return_15m >= 0.10,
            'return_pass': avg_return_30m is not None and avg_return_30m >= 0.10,
            'live_execution_supported': False,
        }
        validation['paper_acceptance_pass'] = bool(
            validation['sample_size_pass'] and validation['win_rate_pass']
            and validation['five_minute_return_pass'] and validation['fifteen_minute_return_pass']
            and validation['return_pass']
        )

        max_drawdown_pct = 0.0
        peak = None
        for item in equity_rows:
            equity = float(item['equity_usdt'])
            peak = equity if peak is None else max(peak, equity)
            if peak > 0:
                max_drawdown_pct = min(max_drawdown_pct, ((equity / peak) - 1) * 100)

        recent_outcomes = []
        for row in rows[:75]:
            analysis = _analysis_payload(row.get('analysis_json'))
            decision_features = _analysis_payload(row.get('decision_market_features_json'))
            trade_plan = analysis.get('trade_plan') if isinstance(analysis.get('trade_plan'), dict) else {}
            direction = row.get('direction') or analysis.get('direction') or 'neutral'
            call_side = 'LONG' if direction == 'bullish' else 'SHORT' if direction == 'bearish' else 'NONE'
            trade_count = trade_keys[(row['post_id'], row['symbol'])]
            post_created = _parse_dt(row.get('post_created_at') or row.get('post_created_at_db'))
            detected = _parse_dt(row.get('detected_at') or row.get('detected_at_db'))
            detection_delay_s = (
                round((detected - post_created).total_seconds(), 3)
                if post_created and detected
                else None
            )
            recent_outcomes.append({
                'signal_id': row['signal_id'],
                'post_id': row['post_id'],
                'username': row['username'],
                'symbol': row['symbol'],
                'call_side': call_side,
                'side': row['side'],
                'actionable': row['side'] != 'NONE',
                'score': row['score'],
                'reason': row['reason'],
                'direction': direction,
                'market_supported': bool(row.get('market_supported')),
                'baseline_price': row.get('baseline_price'),
                'baseline_at': row.get('baseline_at'),
                'source_time_price': row.get('source_time_price'),
                'source_time_price_at': row.get('source_time_price_at'),
                'source_time_price_method': row.get('source_time_price_method'),
                'source_to_detection_return_pct': row.get('source_to_detection_return_pct'),
                'source_to_detection_directional_return_pct': row.get('source_to_detection_directional_return_pct'),
                'post_created_at': row.get('post_created_at') or row.get('post_created_at_db'),
                'detected_at': row.get('detected_at') or row.get('detected_at_db'),
                'detection_delay_s': detection_delay_s,
                'entry_low': trade_plan.get('entry_low'),
                'entry_high': trade_plan.get('entry_high'),
                'entry_kind': trade_plan.get('entry_kind') or 'none',
                'targets': trade_plan.get('targets') if isinstance(trade_plan.get('targets'), list) else [],
                'stop_loss': trade_plan.get('stop_loss'),
                'source_leverage_min': trade_plan.get('source_leverage_min'),
                'source_leverage_max': trade_plan.get('source_leverage_max'),
                'margin_mode': trade_plan.get('margin_mode') or 'unspecified',
                # Immutable-at-decision research context. The dashboard's
                # current viability may be refreshed later; do not confuse it
                # with the indicator state that existed at the recorded decision.
                'decision_indicators': decision_features.get('indicators'),
                'return_30s': row.get('directional_return_30s'),
                'return_1m': row.get('directional_return_1m'),
                'return_5m': row.get('directional_return_5m'),
                'return_15m': row.get('directional_return_15m'),
                'return_30m': row.get('directional_return_30m'),
                'created_at': row['signal_created_at'],
                'post_text': row.get('post_text') or '',
                'post_url': row.get('post_url'),
                'trades': trade_count,
                'execution_status': (
                    'executed' if trade_count
                    else 'unsupported_market' if not row.get('market_supported')
                    else 'eligible' if row['side'] != 'NONE'
                    else 'research'
                ),
            })

        return {
            'window_hours': window_hours,
            'summary': {
                'posts': post_count,
                'signals': len(rows),
                'actionable_signals': sum(1 for row in rows if row['side'] != 'NONE'),
                'trades': len(trades),
                'exits': len(exits),
                'tp_exits': sum(1 for item in exits if item.get('trigger_type') == 'TP'),
                'sl_exits': sum(1 for item in exits if item.get('trigger_type') == 'SL'),
                'market_observed': sum(1 for row in rows if row.get('market_supported')),
                'unsupported_markets': sum(1 for row in rows if row.get('market_supported') == 0),
                'avg_score': _avg([float(row['score']) for row in rows]),
                'max_drawdown_pct': round(max_drawdown_pct, 4),
            },
            'horizons': horizons,
            'latency': {
                'detection_avg_s': _avg(detection_latencies),
                'ai_avg_s': _avg(ai_latencies),
                'decision_avg_s': _avg(decision_latencies),
                'total_avg_s': _avg(total_latencies),
                'detection_p50_s': _median(detection_latencies),
                'total_p50_s': _median(total_latencies),
            },
            'sources': sources,
            'event_types': event_types,
            'score_bands': score_bands,
            'signal_volume': signal_volume,
            'score_vs_5m': score_vs_5m,
            'validation': validation,
            'equity_curve': [
                {
                    'time': row['timestamp'],
                    'equity_usdt': float(row['equity_usdt']),
                    'cash_usdt': float(row['cash_usdt']),
                }
                for row in equity_rows
            ],
            'recent_outcomes': recent_outcomes,
            'recent_exits': exits[:75],
        }


def _analysis_payload(value: str | None) -> dict:
    if not value:
        return {}
    try:
        payload = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _avg(values: list[float]) -> float | None:
    values = [float(value) for value in values if value is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def _median(values: list[float]) -> float | None:
    values = [float(value) for value in values if value is not None]
    if not values:
        return None
    return round(float(median(values)), 4)


def _return_stats(values: list[float | None]) -> dict:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return {
            'count': 0,
            'avg_pct': None,
            'median_pct': None,
            'win_rate_pct': None,
            'best_pct': None,
            'worst_pct': None,
        }
    wins = sum(1 for value in clean if value > 0)
    return {
        'count': len(clean),
        'avg_pct': round(sum(clean) / len(clean), 4),
        'median_pct': round(float(median(clean)), 4),
        'win_rate_pct': round((wins / len(clean)) * 100, 2),
        'best_pct': round(max(clean), 4),
        'worst_pct': round(min(clean), 4),
    }


def _group_stats(name: str, rows: list[dict], trade_keys: dict) -> dict:
    values_1m = [row.get('directional_return_1m') for row in rows]
    values_5m = [row.get('directional_return_5m') for row in rows]
    values_15m = [row.get('directional_return_15m') for row in rows]
    values_30m = [row.get('directional_return_30m') for row in rows]
    stats_1m = _return_stats(values_1m)
    stats_5m = _return_stats(values_5m)
    stats_15m = _return_stats(values_15m)
    stats_30m = _return_stats(values_30m)
    return {
        'name': name,
        'signals': len(rows),
        'actionable': sum(1 for row in rows if row['side'] != 'NONE'),
        'trades': sum(trade_keys[(row['post_id'], row['symbol'])] for row in rows),
        'avg_score': _avg([float(row['score']) for row in rows]),
        'avg_1m_pct': stats_1m['avg_pct'],
        'avg_5m_pct': stats_5m['avg_pct'],
        'avg_15m_pct': stats_15m['avg_pct'],
        'avg_30m_pct': stats_30m['avg_pct'],
        'win_1m_pct': stats_1m['win_rate_pct'],
        'win_5m_pct': stats_5m['win_rate_pct'],
        'win_15m_pct': stats_15m['win_rate_pct'],
        'win_30m_pct': stats_30m['win_rate_pct'],
        'samples_5m': stats_5m['count'],
    }


def _bucket_time(dt: datetime, window_hours: int) -> str:
    dt = dt.astimezone(timezone.utc)
    if window_hours <= 6:
        minute = (dt.minute // 15) * 15
        return dt.replace(minute=minute, second=0, microsecond=0).isoformat()
    if window_hours <= 72:
        return dt.replace(minute=0, second=0, microsecond=0).isoformat()
    return dt.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()