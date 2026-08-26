import json
import os
import aiosqlite
from .models import SocialPost, Signal, PaperTrade


class Store:
    def __init__(self, path: str):
        self.path = path

    async def init(self) -> None:
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        async with aiosqlite.connect(self.path) as db:
            await db.executescript('''
                CREATE TABLE IF NOT EXISTS posts (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    detected_at TEXT NOT NULL,
                    url TEXT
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
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trades (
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
            ''')
            await db.commit()

    async def save_post_if_new(self, post: SocialPost) -> bool:
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                'INSERT OR IGNORE INTO posts VALUES (?, ?, ?, ?, ?, ?)',
                (post.id, post.username, post.text, post.created_at.isoformat(), post.detected_at.isoformat(), post.url),
            )
            await db.commit()
            return cur.rowcount == 1

    async def save_signal(self, signal: Signal) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                '''INSERT INTO signals (post_id, username, symbol, side, score, reason, analysis_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (signal.post_id, signal.username, signal.symbol, signal.side, signal.score, signal.reason,
                 json.dumps(signal.analysis.model_dump(mode='json')), signal.created_at.isoformat()),
            )
            await db.commit()

    async def save_trade(self, trade: PaperTrade) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                'INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (trade.id, trade.signal_post_id, trade.symbol, trade.side, trade.quantity, trade.signal_price,
                 trade.fill_price, trade.fee_usdt, trade.notional_usdt, trade.created_at.isoformat()),
            )
            await db.commit()

    async def recent_activity(self, limit: int = 50) -> dict:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            posts = [dict(r) for r in await (await db.execute(
                'SELECT * FROM posts ORDER BY detected_at DESC LIMIT ?', (limit,))).fetchall()]
            signals = [dict(r) for r in await (await db.execute(
                'SELECT * FROM signals ORDER BY created_at DESC LIMIT ?', (limit,))).fetchall()]
            trades = [dict(r) for r in await (await db.execute(
                'SELECT * FROM trades ORDER BY created_at DESC LIMIT ?', (limit,))).fetchall()]
        return {'posts': posts, 'signals': signals, 'trades': trades}
