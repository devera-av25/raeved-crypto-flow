import json
import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import aiosqlite

from ..store import Store


log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _path(store_or_path: Store | str) -> str:
    return str(store_or_path.path if isinstance(store_or_path, Store) else store_or_path)


async def _ensure(path: str) -> None:
    async with aiosqlite.connect(path, timeout=15) as db:
        await db.execute('PRAGMA busy_timeout=15000')
        await db.executescript('''
            CREATE TABLE IF NOT EXISTS signal_execution_diagnostics (
                signal_id INTEGER PRIMARY KEY,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                reason TEXT NOT NULL,
                terminal INTEGER NOT NULL DEFAULT 0,
                details_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS signal_execution_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                signal_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                stage TEXT NOT NULL,
                reason TEXT NOT NULL,
                terminal INTEGER NOT NULL DEFAULT 0,
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_signal_execution_events_signal
                ON signal_execution_events(signal_id, id DESC);
        ''')
        await db.commit()


async def record_execution_diagnostic(
    store_or_path: Store | str,
    signal_id: int | None,
    *,
    status: str,
    stage: str,
    reason: str,
    terminal: bool = False,
    details: dict[str, Any] | None = None,
) -> None:
    """Persist latest execution state plus an append-only event trail.

    Diagnostics are fail-soft by design: observability must never become a new
    execution gate. A persistence problem is logged, while the trading decision
    continues unchanged.
    """
    if signal_id is None:
        return
    try:
        path = _path(store_or_path)
        await _ensure(path)
        now = _now()
        payload = json.dumps(details or {}, default=str)
        normalized_status = str(status or 'blocked').strip().lower()
        normalized_stage = str(stage or 'execution').strip().lower()
        normalized_reason = str(reason or 'execution state changed').strip()
        async with aiosqlite.connect(path, timeout=15) as db:
            await db.execute('PRAGMA busy_timeout=15000')
            await db.execute(
                '''INSERT INTO signal_execution_events
                       (signal_id,status,stage,reason,terminal,details_json,created_at)
                   VALUES (?,?,?,?,?,?,?)''',
                (
                    int(signal_id), normalized_status, normalized_stage,
                    normalized_reason, int(bool(terminal)), payload, now,
                ),
            )
            await db.execute(
                '''INSERT INTO signal_execution_diagnostics
                       (signal_id,status,stage,reason,terminal,details_json,updated_at)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(signal_id) DO UPDATE SET
                       status=excluded.status,
                       stage=excluded.stage,
                       reason=excluded.reason,
                       terminal=excluded.terminal,
                       details_json=excluded.details_json,
                       updated_at=excluded.updated_at''',
                (
                    int(signal_id), normalized_status, normalized_stage,
                    normalized_reason, int(bool(terminal)), payload, now,
                ),
            )
            await db.commit()
    except Exception:
        log.exception(
            'Execution diagnostic persistence failed for signal %s status=%s stage=%s',
            signal_id,
            status,
            stage,
        )


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def _read_execution_context(path: str, signal_ids: list[int]) -> tuple[dict[int, dict], dict[int, list[dict]], dict[int, dict]]:
    if not signal_ids:
        return {}, {}, {}
    await _ensure(path)
    ids = sorted({int(value) for value in signal_ids})
    placeholders = ','.join('?' for _ in ids)
    async with aiosqlite.connect(path, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        current_rows = await (await db.execute(
            f'''SELECT * FROM signal_execution_diagnostics
                WHERE signal_id IN ({placeholders})''',
            ids,
        )).fetchall()
        event_rows = await (await db.execute(
            f'''SELECT * FROM signal_execution_events
                WHERE signal_id IN ({placeholders}) ORDER BY id DESC''',
            ids,
        )).fetchall()
        decision_rows = await (await db.execute(
            f'''SELECT d.signal_id, d.gate_results_json, d.market_features_json,
                       s.evidence_json
                FROM signal_decisions d
                LEFT JOIN signals s ON s.id = d.signal_id
                WHERE d.signal_id IN ({placeholders})''',
            ids,
        )).fetchall()

    current: dict[int, dict] = {}
    for row in current_rows:
        item = dict(row)
        item['terminal'] = bool(item.get('terminal'))
        item['details'] = _json_dict(item.pop('details_json', None))
        current[int(item['signal_id'])] = item

    history: dict[int, list[dict]] = defaultdict(list)
    for row in event_rows:
        signal_id = int(row['signal_id'])
        if len(history[signal_id]) >= 8:
            continue
        item = dict(row)
        item['terminal'] = bool(item.get('terminal'))
        item['details'] = _json_dict(item.pop('details_json', None))
        history[signal_id].append(item)

    decisions: dict[int, dict] = {}
    for row in decision_rows:
        decisions[int(row['signal_id'])] = {
            'gates': _json_dict(row['gate_results_json']),
            'market': _json_dict(row['market_features_json']),
            'evidence': _json_dict(row['evidence_json']),
        }
    return current, dict(history), decisions


def _freqtrade_conflict(decision: dict[str, Any]) -> dict[str, Any] | None:
    """Recover a conflict-gate blocker even if older code did not persist it."""
    try:
        from ..config import get_settings
        if not get_settings().freqtrade_conflict_gate_enabled:
            return None
    except Exception:
        return None

    gates = decision.get('gates') if isinstance(decision, dict) else {}
    market = decision.get('market') if isinstance(decision, dict) else {}
    assessment = None
    if isinstance(gates, dict):
        assessment = gates.get('freqtrade_assessment')
    if not isinstance(assessment, dict) and isinstance(market, dict):
        assessment = market.get('freqtrade_assessment')
    if not isinstance(assessment, dict) or assessment.get('alignment') != 'conflict':
        return None
    return {
        'status': 'conflicted',
        'stage': 'freqtrade_conflict_gate',
        'reason': str(assessment.get('reason') or 'Freqtrade conflict gate blocked this Raeved entry.'),
        'terminal': False,
        'details': {'freqtrade_assessment': assessment},
        'updated_at': None,
    }


def _legacy_image_block(decision: dict[str, Any]) -> dict[str, Any] | None:
    """Recover pre-ledger image blocks from already persisted evidence/gates."""
    try:
        from ..config import get_settings
        if get_settings().image_execution_enabled:
            return None
    except Exception:
        return None

    gates = decision.get('gates') if isinstance(decision, dict) else {}
    evidence = decision.get('evidence') if isinstance(decision, dict) else {}
    if not isinstance(gates, dict) or gates.get('execution_ok') is not True:
        return None
    images = evidence.get('image') if isinstance(evidence, dict) else None
    if not isinstance(images, list) or not images:
        return None
    return {
        'status': 'research_only',
        'stage': 'execution_policy',
        'reason': 'image-derived execution remains disabled; research decision retained only',
        'terminal': True,
        'details': {
            'has_image_evidence': True,
            'image_execution_enabled': False,
            'recovered_from_legacy_decision': True,
        },
        'updated_at': None,
    }


def install_store_analytics_patch() -> None:
    """Overlay durable execution diagnostics onto Store.analytics responses."""
    original = Store.analytics
    if getattr(original, '_raeved_execution_diagnostics', False):
        return

    async def analytics_with_execution_diagnostics(self: Store, *args, **kwargs):
        data = await original(self, *args, **kwargs)
        rows = list(data.get('recent_outcomes') or [])
        signal_ids = [int(row['signal_id']) for row in rows if row.get('signal_id') is not None]
        try:
            current, history, decisions = await _read_execution_context(self.path, signal_ids)
        except Exception as exc:
            log.exception('Execution diagnostics analytics overlay failed')
            data['execution_diagnostics_error'] = str(exc)
            return data

        for row in rows:
            signal_id = row.get('signal_id')
            if signal_id is None:
                continue
            signal_id = int(signal_id)
            decision = decisions.get(signal_id, {})
            diagnostic = current.get(signal_id)
            if diagnostic is None:
                diagnostic = _freqtrade_conflict(decision)
            if diagnostic is None:
                diagnostic = _legacy_image_block(decision)
            # An actual paper trade is authoritative if a stale non-executed
            # diagnostic somehow survives from an older build.
            if row.get('trades'):
                if diagnostic is None or diagnostic.get('status') not in {'executed', 'shadowed'}:
                    diagnostic = {
                        'status': 'executed',
                        'stage': 'paper_adapter',
                        'reason': 'paper trade opened',
                        'terminal': True,
                        'details': {},
                        'updated_at': None,
                    }
            if diagnostic is None:
                continue
            row['execution_status'] = diagnostic.get('status') or row.get('execution_status')
            row['execution_stage'] = diagnostic.get('stage')
            row['execution_reason'] = diagnostic.get('reason')
            row['execution_terminal'] = bool(diagnostic.get('terminal'))
            row['execution_details'] = diagnostic.get('details') or {}
            row['execution_diagnostic_at'] = diagnostic.get('updated_at')
            row['execution_history'] = history.get(signal_id, [])
        data['recent_outcomes'] = rows
        return data

    analytics_with_execution_diagnostics._raeved_execution_diagnostics = True  # type: ignore[attr-defined]
    analytics_with_execution_diagnostics._raeved_execution_diagnostics_original = original  # type: ignore[attr-defined]
    Store.analytics = analytics_with_execution_diagnostics  # type: ignore[assignment]


install_store_analytics_patch()
