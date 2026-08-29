from __future__ import annotations

from typing import Any

import aiosqlite

from .journal import _decode_intent_row


TRUSTED_ENTER_TAG_PREFIX = 'raeved-intent:'


def _value(item: Any, key: str):
    if isinstance(item, dict):
        return item.get(key)
    return getattr(item, key, None)


def _merge_execution(intent: dict[str, Any], execution: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(intent)
    if execution:
        merged.update({f'execution_{key}': value for key, value in execution.items() if key != 'intent_id'})
    return merged


async def _intent_by_id(path: str, intent_id: str) -> dict[str, Any] | None:
    async with aiosqlite.connect(path, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        row = await (
            await db.execute(
                'SELECT * FROM external_execution_intents WHERE id = ?',
                (str(intent_id),),
            )
        ).fetchone()
    return _decode_intent_row(dict(row)) if row is not None else None


async def _intent_id_by_trade_id(path: str, trade_id: Any) -> str | None:
    if trade_id is None or str(trade_id).strip() == '':
        return None
    async with aiosqlite.connect(path, timeout=15) as db:
        row = await (
            await db.execute(
                '''
                SELECT intent_id
                FROM freqtrade_dryrun_executions
                WHERE trade_id = ?
                ORDER BY updated_at DESC
                LIMIT 1
                ''',
                (str(trade_id),),
            )
        ).fetchone()
    return str(row[0]) if row and row[0] else None


async def resolve_open_trade_intents(
    *,
    journal,
    store,
    open_trades: list[Any],
    recent_intents: list[dict[str, Any]],
    recent_executions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Resolve every managed open Freqtrade trade against durable Raeved state.

    The dashboard history intentionally remains capped to recent intents. Open
    positions are different: their identity must not expire merely because the
    associated intent is old. Resolve trusted enter tags directly by intent UUID,
    then fall back to the durable Freqtrade trade-id mapping.
    """
    recent_by_id = {str(row.get('id')): row for row in recent_intents if row.get('id')}
    execution_by_intent = {
        str(row.get('intent_id')): row for row in recent_executions if row.get('intent_id')
    }
    recent_by_tag = {
        str(row.get('execution_enter_tag')): row
        for row in recent_intents
        if row.get('execution_enter_tag')
    }
    recent_by_trade = {
        str(row.get('execution_trade_id')): row
        for row in recent_intents
        if row.get('execution_trade_id') is not None
    }

    resolved: list[dict[str, Any]] = []
    seen_intent_ids: set[str] = set()

    for trade in open_trades:
        enter_tag = str(_value(trade, 'enter_tag') or '').strip()
        trade_id_value = _value(trade, 'trade_id')
        trade_id = str(trade_id_value) if trade_id_value is not None else ''

        intent: dict[str, Any] | None = None
        intent_id: str | None = None

        if enter_tag and enter_tag in recent_by_tag:
            intent = dict(recent_by_tag[enter_tag])
            intent_id = str(intent.get('id') or '') or None
        elif trade_id and trade_id in recent_by_trade:
            intent = dict(recent_by_trade[trade_id])
            intent_id = str(intent.get('id') or '') or None

        if intent is None and enter_tag.startswith(TRUSTED_ENTER_TAG_PREFIX):
            candidate_id = enter_tag[len(TRUSTED_ENTER_TAG_PREFIX):].strip()
            if candidate_id:
                intent = recent_by_id.get(candidate_id)
                if intent is None:
                    intent = await _intent_by_id(journal.path, candidate_id)
                if intent is not None:
                    intent = dict(intent)
                    intent_id = candidate_id

        execution: dict[str, Any] | None = None
        if intent_id:
            execution = execution_by_intent.get(intent_id)
            if execution is None:
                execution = await store.get(intent_id)

        if intent is None and trade_id:
            mapped_intent_id = await _intent_id_by_trade_id(store.path, trade_id)
            if mapped_intent_id:
                intent = recent_by_id.get(mapped_intent_id)
                if intent is None:
                    intent = await _intent_by_id(journal.path, mapped_intent_id)
                if intent is not None:
                    intent = dict(intent)
                    intent_id = mapped_intent_id
                    execution = execution_by_intent.get(mapped_intent_id)
                    if execution is None:
                        execution = await store.get(mapped_intent_id)

        if intent is None or not intent_id or intent_id in seen_intent_ids:
            continue

        resolved.append(_merge_execution(intent, execution))
        seen_intent_ids.add(intent_id)

    return resolved
