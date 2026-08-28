#!/usr/bin/env python3
"""Prepare and migrate Raeved/Freqtrade into one physical SQLite database.

Run this only while both Raeved and Freqtrade are stopped when migrating an
existing Freqtrade database. The utility keeps backups and never deletes the
source database.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


LEGACY_RAEVED_TRADE_COLUMNS = {
    'id',
    'signal_post_id',
    'symbol',
    'side',
    'quantity',
    'signal_price',
    'fill_price',
    'fee_usdt',
    'notional_usdt',
    'created_at',
}
FREQTRADE_TRADE_COLUMNS = {'id', 'pair', 'is_open', 'open_rate'}


def _quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _tables(db: sqlite3.Connection, schema: str = 'main') -> set[str]:
    rows = db.execute(
        f"SELECT name FROM {_quote(schema)}.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _columns(db: sqlite3.Connection, table: str, schema: str = 'main') -> set[str]:
    rows = db.execute(f'PRAGMA {_quote(schema)}.table_info({_quote(table)})').fetchall()
    return {str(row[1]) for row in rows}


def _legacy_raeved_trades(db: sqlite3.Connection) -> bool:
    return 'trades' in _tables(db) and LEGACY_RAEVED_TRADE_COLUMNS.issubset(_columns(db, 'trades'))


def _freqtrade_trades(db: sqlite3.Connection, schema: str = 'main') -> bool:
    return 'trades' in _tables(db, schema) and FREQTRADE_TRADE_COLUMNS.issubset(
        _columns(db, 'trades', schema)
    )


def resolve_raeved_database(raeved_root: Path) -> Path:
    root = raeved_root.expanduser().resolve()
    raw = os.environ.get('DATABASE_PATH', '').strip()
    env_file = root / '.env'
    if not raw and env_file.exists():
        for line in env_file.read_text(encoding='utf-8').splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith('#') or '=' not in stripped:
                continue
            key, value = stripped.split('=', 1)
            if key.strip() == 'DATABASE_PATH':
                raw = value.strip().strip('"').strip("'")
                break
    path = Path(os.path.expandvars(os.path.expanduser(raw or './data/raeved-futures.db')))
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def prepare_target_database(target: Path) -> bool:
    """Move only the legacy Raeved `trades` table into `paper_trades`.

    Returns True when a migration occurred. A Freqtrade-shaped `trades` table is
    intentionally left untouched.
    """
    target = target.expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target, timeout=15) as db:
        db.execute('PRAGMA busy_timeout=15000')
        tables = _tables(db)
        if 'trades' not in tables or not _legacy_raeved_trades(db):
            return False
        if 'paper_trades' in tables:
            raise RuntimeError(
                'Both legacy Raeved trades and paper_trades exist; refusing an ambiguous migration.'
            )
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('ALTER TABLE trades RENAME TO paper_trades')
            db.execute('DROP INDEX IF EXISTS idx_trades_created_at')
            db.execute(
                'CREATE INDEX IF NOT EXISTS idx_paper_trades_created_at ON paper_trades(created_at)'
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    return True


def _backup(path: Path, label: str) -> Path | None:
    if not path.exists():
        return None
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = path.with_name(f'{path.name}.pre-unify-{label}-{stamp}.bak')
    with sqlite3.connect(path, timeout=15) as source, sqlite3.connect(backup) as destination:
        source.backup(destination)
    return backup


def migrate_database(source: Path, target: Path) -> dict[str, object]:
    """Copy a standalone Freqtrade DB into Raeved's database without deleting either file."""
    source = source.expanduser().resolve()
    target = target.expanduser().resolve()
    if source == target:
        raise ValueError('Source and target database paths are already the same.')
    if not source.exists():
        raise FileNotFoundError(f'Freqtrade source database does not exist: {source}')
    target.parent.mkdir(parents=True, exist_ok=True)

    source_backup = _backup(source, 'freqtrade-source')
    target_backup = _backup(target, 'raeved-target')

    with sqlite3.connect(source, timeout=15) as source_db:
        if not _freqtrade_trades(source_db):
            raise RuntimeError(
                'Source does not contain a recognizable Freqtrade trades table; refusing to merge it.'
            )
        source_trade_count = int(source_db.execute('SELECT COUNT(*) FROM trades').fetchone()[0])

    with sqlite3.connect(target, timeout=15) as db:
        db.execute('PRAGMA busy_timeout=15000')
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('ATTACH DATABASE ? AS freqtrade_source', (str(source),))
        try:
            source_tables = _tables(db, 'freqtrade_source')
            if not _freqtrade_trades(db, 'freqtrade_source'):
                raise RuntimeError('Attached source no longer looks like a Freqtrade database.')

            target_tables = _tables(db)
            legacy = 'trades' in target_tables and _legacy_raeved_trades(db)
            if legacy and 'paper_trades' in target_tables:
                raise RuntimeError(
                    'Target has both legacy trades and paper_trades; refusing an ambiguous merge.'
                )
            effective_target = set(target_tables)
            if legacy:
                effective_target.remove('trades')
                effective_target.add('paper_trades')
            collisions = sorted(source_tables & effective_target)
            if collisions:
                raise RuntimeError(
                    'Target already contains Freqtrade table(s): '
                    + ', '.join(collisions)
                    + '. Refusing to overwrite or duplicate them.'
                )

            table_rows = db.execute(
                """SELECT name, sql FROM freqtrade_source.sqlite_master
                   WHERE type='table' AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL
                   ORDER BY name"""
            ).fetchall()
            secondary_rows = db.execute(
                """SELECT type, name, sql FROM freqtrade_source.sqlite_master
                   WHERE type IN ('index','trigger') AND sql IS NOT NULL
                   ORDER BY type, name"""
            ).fetchall()

            db.execute('BEGIN IMMEDIATE')
            try:
                if legacy:
                    db.execute('ALTER TABLE trades RENAME TO paper_trades')
                    db.execute('DROP INDEX IF EXISTS idx_trades_created_at')
                    db.execute(
                        'CREATE INDEX IF NOT EXISTS idx_paper_trades_created_at ON paper_trades(created_at)'
                    )

                for table_name, create_sql in table_rows:
                    db.execute(str(create_sql))
                    quoted = _quote(str(table_name))
                    db.execute(
                        f'INSERT INTO main.{quoted} SELECT * FROM freqtrade_source.{quoted}'
                    )

                for _object_type, _name, create_sql in secondary_rows:
                    db.execute(str(create_sql))

                db.commit()
            except Exception:
                db.rollback()
                raise

            target_trade_count = int(db.execute('SELECT COUNT(*) FROM main.trades').fetchone()[0])
        finally:
            db.execute('DETACH DATABASE freqtrade_source')

    if target_trade_count != source_trade_count:
        raise RuntimeError(
            f'Freqtrade trade-count verification failed: source={source_trade_count}, target={target_trade_count}'
        )

    return {
        'source': source,
        'target': target,
        'source_backup': source_backup,
        'target_backup': target_backup,
        'freqtrade_trades_copied': target_trade_count,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--raeved-root',
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help='Raeved repository root (normally auto-detected).',
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--print-target', action='store_true', help='Print the resolved Raeved DB path.')
    mode.add_argument('--prepare', action='store_true', help='Rename only the legacy Raeved trades table if needed.')
    mode.add_argument(
        '--migrate-source',
        type=Path,
        help='Merge this existing standalone Freqtrade SQLite DB into Raeved.',
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    target = resolve_raeved_database(args.raeved_root)
    if args.print_target:
        print(target)
        return 0
    if args.prepare:
        changed = prepare_target_database(target)
        print(f'Shared database ready: {target}' + (' (legacy paper trades migrated)' if changed else ''))
        return 0

    result = migrate_database(args.migrate_source, target)
    print(f"Unified database: {result['target']}")
    print(f"Freqtrade trades copied: {result['freqtrade_trades_copied']}")
    if result['source_backup']:
        print(f"Source backup: {result['source_backup']}")
    if result['target_backup']:
        print(f"Target backup: {result['target_backup']}")
    print('The original Freqtrade database was not deleted. Keep it as a backup until the shared DB is verified.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
