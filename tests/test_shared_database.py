import sqlite3

import pytest

from app.store import Store
from freqtrade_companion.unify_database import migrate_database


LEGACY_RAEVED_TRADES_DDL = '''
CREATE TABLE trades (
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
)
'''


def _table_names(path):
    with sqlite3.connect(path) as db:
        return {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}


@pytest.mark.asyncio
async def test_store_migrates_legacy_paper_trades_out_of_freqtrade_namespace(tmp_path):
    path = tmp_path / 'shared.db'
    with sqlite3.connect(path) as db:
        db.execute(LEGACY_RAEVED_TRADES_DDL)
        db.execute('CREATE INDEX idx_trades_created_at ON trades(created_at)')
        db.execute(
            'INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?)',
            ('paper-1', 'post-1', 'BTCUSDT', 'LONG', 1, 100, 100, 0, 100, '2026-08-28T00:00:00+00:00'),
        )
        db.commit()

    store = Store(str(path))
    await store.init()

    tables = _table_names(path)
    assert 'paper_trades' in tables
    assert 'trades' not in tables
    activity = await store.recent_activity()
    assert activity['trades'][0]['id'] == 'paper-1'

    with sqlite3.connect(path) as db:
        index_names = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()}
    assert 'idx_paper_trades_created_at' in index_names
    assert 'idx_trades_created_at' not in index_names


@pytest.mark.asyncio
async def test_store_leaves_freqtrade_trades_table_untouched(tmp_path):
    path = tmp_path / 'shared.db'
    store = Store(str(path))
    await store.init()

    with sqlite3.connect(path) as db:
        db.execute('''CREATE TABLE trades (
            id INTEGER PRIMARY KEY,
            pair TEXT NOT NULL,
            is_open INTEGER NOT NULL,
            open_rate REAL,
            enter_tag TEXT
        )''')
        db.execute(
            'INSERT INTO trades (id,pair,is_open,open_rate,enter_tag) VALUES (1,?,?,?,?)',
            ('BTC/USDT:USDT', 1, 79000, 'raeved-intent:test'),
        )
        db.commit()

    await Store(str(path)).init()

    tables = _table_names(path)
    assert {'paper_trades', 'trades'} <= tables
    with sqlite3.connect(path) as db:
        ft = db.execute('SELECT pair, enter_tag FROM trades WHERE id=1').fetchone()
    assert ft == ('BTC/USDT:USDT', 'raeved-intent:test')


@pytest.mark.asyncio
async def test_existing_freqtrade_database_merges_into_raeved_database(tmp_path):
    source = tmp_path / 'tradesv3.dryrun.sqlite'
    target = tmp_path / 'raeved-futures.db'

    with sqlite3.connect(source) as db:
        db.execute('''CREATE TABLE trades (
            id INTEGER PRIMARY KEY,
            pair TEXT NOT NULL,
            is_open INTEGER NOT NULL,
            open_rate REAL,
            enter_tag TEXT
        )''')
        db.execute('CREATE TABLE orders (id INTEGER PRIMARY KEY, ft_trade_id INTEGER)')
        db.execute('CREATE INDEX idx_ft_trades_pair ON trades(pair)')
        db.executemany(
            'INSERT INTO trades (id,pair,is_open,open_rate,enter_tag) VALUES (?,?,?,?,?)',
            [
                (1, 'XRP/USDT:USDT', 1, 1.4174, 'raeved-intent:xrp'),
                (2, 'BTC/USDT:USDT', 1, 79411.9, 'raeved-intent:btc'),
                (3, 'BNB/USDT:USDT', 1, 705.26, 'raeved-intent:bnb'),
            ],
        )
        db.execute('INSERT INTO orders VALUES (1,1)')
        db.commit()

    with sqlite3.connect(target) as db:
        db.execute(LEGACY_RAEVED_TRADES_DDL)
        db.execute(
            'INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?)',
            ('paper-1', 'post-1', 'BTCUSDT', 'LONG', 1, 100, 100, 0, 100, '2026-08-28T00:00:00+00:00'),
        )
        db.commit()

    result = migrate_database(source, target)

    assert result['freqtrade_trades_copied'] == 3
    assert result['source_backup'].exists()
    assert result['target_backup'].exists()
    with sqlite3.connect(target) as db:
        assert db.execute('SELECT COUNT(*) FROM paper_trades').fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM trades').fetchone()[0] == 3
        assert db.execute('SELECT COUNT(*) FROM orders').fetchone()[0] == 1
        tags = [row[0] for row in db.execute('SELECT enter_tag FROM trades ORDER BY id').fetchall()]
    assert tags == ['raeved-intent:xrp', 'raeved-intent:btc', 'raeved-intent:bnb']
