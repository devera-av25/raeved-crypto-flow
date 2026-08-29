from datetime import datetime, timedelta, timezone

import aiosqlite
import pytest

from app.execution.freqtrade.dryrun_store import FreqtradeDryRunStore
from app.execution.freqtrade.shadow_research import FreqtradeResearchSummary


async def prepared_store(path: str) -> tuple[FreqtradeDryRunStore, str]:
    store = FreqtradeDryRunStore(path)
    intent_id = 'intent-1'
    await store.prepare(
        intent_id=intent_id,
        pair='BTC/USDT:USDT',
        side='LONG',
        enter_tag='raeved-intent:intent-1',
        stake_usdt=100.0,
        leverage=1.0,
        signal_class='breakout',
        technical_snapshot={
            'signal_class': 'breakout',
            'technical_strength': 95,
            'indicators': {'atr': 2.0},
        },
    )
    await store.filled(
        intent_id,
        trade_id='77',
        fill_price=100.0,
        stop_loss=98.0,
        targets=[104.0],
    )
    return store, intent_id


@pytest.mark.asyncio
async def test_native_close_preserves_research_trigger_separate_from_venue_reason(tmp_path):
    path = str(tmp_path / 'raeved.db')
    store, intent_id = await prepared_store(path)
    await store.exit_pending(intent_id, 'TP')

    # Simulate Freqtrade reporting its generic force-exit reason after Raeved's TP
    # trigger caused the mutation.
    await store.closed(
        intent_id,
        close_price=104.1,
        reason='force_exit',
        pnl_abs=4.1,
        pnl_ratio=.041,
        closed_at=datetime.now(timezone.utc) + timedelta(seconds=30),
    )

    row = await store.get(intent_id)
    assert row['exit_reason'] == 'TP'
    assert row['research_exit_trigger'] == 'TP'
    assert row['venue_exit_reason'] == 'force_exit'
    assert row['research_scored'] == 1
    assert row['research_exclusion_reason'] is None


@pytest.mark.asyncio
async def test_immediate_native_close_that_does_not_confirm_trigger_is_excluded(tmp_path):
    path = str(tmp_path / 'raeved.db')
    store, intent_id = await prepared_store(path)
    await store.exit_pending(intent_id, 'TP')

    # Force a deterministic sub-5-second holding period while the actual fill is
    # nowhere near the TP which supposedly caused the exit.
    now = datetime.now(timezone.utc)
    async with aiosqlite.connect(path) as db:
        await db.execute(
            'UPDATE freqtrade_dryrun_executions SET filled_at=? WHERE intent_id=?',
            ((now - timedelta(seconds=.5)).isoformat(), intent_id),
        )
        await db.commit()

    await store.closed(
        intent_id,
        close_price=100.1,
        reason='force_exit',
        pnl_abs=.1,
        pnl_ratio=.001,
        closed_at=now,
    )
    row = await store.get(intent_id)
    assert row['research_exit_trigger'] == 'TP'
    assert row['venue_exit_reason'] == 'force_exit'
    assert row['research_scored'] == 0
    assert row['research_exclusion_reason'] == 'native-immediate-exit-fill-did-not-confirm-trigger'
    assert row['realized_r'] == pytest.approx(.05)


@pytest.mark.asyncio
async def test_legacy_immediate_force_exit_is_migrated_to_unscored(tmp_path):
    path = str(tmp_path / 'raeved.db')
    store, intent_id = await prepared_store(path)
    await store.init()

    # Recreate the shape of a pre-provenance row: force_exit, very short hold,
    # realized R present, but no durable Raeved trigger.
    async with aiosqlite.connect(path) as db:
        await db.execute('''
            UPDATE freqtrade_dryrun_executions
            SET status='closed',exit_reason='force_exit',holding_seconds=.42,
                close_price=100.1,realized_r=-.05,research_exit_trigger=NULL,
                venue_exit_reason=NULL,research_scored=1,research_exclusion_reason=NULL
            WHERE intent_id=?
        ''', (intent_id,))
        await db.commit()

    fresh_store = FreqtradeDryRunStore(path)
    await fresh_store.init()
    row = await fresh_store.get(intent_id)
    assert row['research_scored'] == 0
    assert row['research_exclusion_reason'] == 'legacy-immediate-force-exit-without-trigger-provenance'
    assert row['venue_exit_reason'] == 'force_exit'


@pytest.mark.asyncio
async def test_unified_summary_does_not_count_integrity_excluded_native_r(tmp_path):
    path = str(tmp_path / 'raeved.db')
    store, intent_id = await prepared_store(path)
    await store.exit_pending(intent_id, 'TP')
    now = datetime.now(timezone.utc)
    async with aiosqlite.connect(path) as db:
        await db.execute(
            'UPDATE freqtrade_dryrun_executions SET filled_at=? WHERE intent_id=?',
            ((now - timedelta(seconds=.5)).isoformat(), intent_id),
        )
        # Summary joins the intent table; a minimal compatible row is enough.
        await db.execute('''
            CREATE TABLE IF NOT EXISTS external_execution_intents (
                id TEXT PRIMARY KEY,
                origin TEXT,
                technical_assessment_json TEXT
            )
        ''')
        await db.execute(
            'INSERT OR REPLACE INTO external_execution_intents(id,origin,technical_assessment_json) VALUES (?,?,?)',
            (intent_id, 'freqtrade', '{}'),
        )
        await db.commit()
    await store.closed(intent_id, close_price=100.1, reason='force_exit', closed_at=now)

    summary = await FreqtradeResearchSummary(path).summarize()
    assert summary['freqtrade']['closed'] == 1
    assert summary['freqtrade']['scored'] == 0
    assert summary['freqtrade']['excluded'] == 1
    assert summary['freqtrade_native']['excluded'] == 1
