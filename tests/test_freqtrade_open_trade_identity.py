import pytest

from app.execution.freqtrade.dryrun_store import FreqtradeDryRunStore
from app.execution.freqtrade.journal import FreqtradeJournal
from app.execution.freqtrade.open_trade_identity import resolve_open_trade_intents


async def _native_execution(store, intent, *, trade_id: str, tag: str, stop: float, targets: list[float]):
    await store.prepare(
        intent_id=intent['id'],
        pair=intent['pair'],
        side=intent['side'],
        enter_tag=tag,
        stake_usdt=100.0,
        leverage=1.0,
    )
    await store.filled(
        intent['id'],
        trade_id=trade_id,
        fill_price=float(intent['reference_entry']),
        stop_loss=stop,
        targets=targets,
    )


@pytest.mark.asyncio
async def test_old_open_trade_resolves_by_trusted_intent_tag_beyond_recent_100(tmp_path):
    path = str(tmp_path / 'raeved.db')
    journal = FreqtradeJournal(path)
    store = FreqtradeDryRunStore(path)

    old = await journal.create_intent(
        idempotency_key='old-ft',
        origin='freqtrade',
        symbol='SNDKUSDT',
        pair='SNDK/USDT:USDT',
        side='LONG',
        reference_entry=1488.25,
        stop_loss=1475.0,
        targets=[1514.75],
        state='authorized',
    )
    tag = f"raeved-intent:{old['id']}"
    await _native_execution(store, old, trade_id='24', tag=tag, stop=1476.0, targets=[1512.75])

    for index in range(101):
        await journal.create_intent(
            idempotency_key=f'newer-{index}',
            origin='freqtrade',
            symbol=f'N{index}USDT',
            pair=f'N{index}/USDT:USDT',
            side='SHORT',
            reference_entry=1.0,
            state='observed',
        )

    recent = await journal.list_intents(limit=100)
    assert old['id'] not in {row['id'] for row in recent}

    resolved = await resolve_open_trade_intents(
        journal=journal,
        store=store,
        open_trades=[{'trade_id': '24', 'enter_tag': tag}],
        recent_intents=recent,
        recent_executions=[],
    )

    assert len(resolved) == 1
    row = resolved[0]
    assert row['id'] == old['id']
    assert row['origin'] == 'freqtrade'
    assert row['execution_trade_id'] == '24'
    assert row['execution_stop_loss'] == pytest.approx(1476.0)
    assert row['execution_targets'] == [1512.75]


@pytest.mark.asyncio
async def test_open_trade_can_fall_back_to_durable_trade_id_mapping(tmp_path):
    path = str(tmp_path / 'raeved.db')
    journal = FreqtradeJournal(path)
    store = FreqtradeDryRunStore(path)

    intent = await journal.create_intent(
        idempotency_key='social-old',
        origin='raeved',
        symbol='XRPUSDT',
        pair='XRP/USDT:USDT',
        side='SHORT',
        reference_entry=1.3787,
        stop_loss=1.389,
        targets=[1.368, 1.358],
        state='authorized',
    )
    await _native_execution(
        store,
        intent,
        trade_id='74',
        tag=f"raeved-intent:{intent['id']}",
        stop=1.389040896,
        targets=[1.368359104, 1.358018208],
    )

    resolved = await resolve_open_trade_intents(
        journal=journal,
        store=store,
        open_trades=[{'trade_id': 74, 'enter_tag': None}],
        recent_intents=[],
        recent_executions=[],
    )

    assert len(resolved) == 1
    assert resolved[0]['origin'] == 'raeved'
    assert resolved[0]['execution_trade_id'] == '74'
    assert resolved[0]['execution_targets'] == [1.368359104, 1.358018208]


@pytest.mark.asyncio
async def test_genuinely_unmanaged_open_trade_is_not_falsely_resolved(tmp_path):
    path = str(tmp_path / 'raeved.db')
    journal = FreqtradeJournal(path)
    store = FreqtradeDryRunStore(path)
    await journal.init()
    await store.init()

    resolved = await resolve_open_trade_intents(
        journal=journal,
        store=store,
        open_trades=[{'trade_id': '999', 'enter_tag': 'manual-entry'}],
        recent_intents=[],
        recent_executions=[],
    )

    assert resolved == []
