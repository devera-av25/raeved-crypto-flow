from datetime import datetime, timezone

import pytest

from app.models import AIAnalysis, SignalEvidence, SocialPost, TradePlanExtraction
from app.store import Store


async def _signal(store: Store, *, side: str = 'LONG', username: str = 'source') -> int:
    now = datetime.now(timezone.utc)
    post = SocialPost(
        id=f'post-{side.lower()}-{username}',
        username=username,
        text='LONG BTC entry 100 TP 110 SL 95',
        created_at=now,
        detected_at=now,
        url='https://www.threads.com/@source/post/test',
    )
    assert await store.save_post_if_new(post)
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='bullish' if side == 'LONG' else 'bearish',
        confidence=0.9,
        trade_plan=TradePlanExtraction(
            entry_low=100,
            entry_high=100,
            entry_kind='explicit_entry',
            targets=[110],
            stop_loss=95,
        ),
    )
    return await store.save_signal(
        post=post,
        symbol='BTCUSDT',
        side=side,
        signal_class='A',
        analysis=analysis,
        evidence=SignalEvidence(),
        source_time_price=99,
        source_time_price_at=now,
        source_time_price_method='test',
        baseline_price=100,
        baseline_price_at=now,
    )


@pytest.mark.asyncio
async def test_manual_long_trade_close_and_reason_edit_preserve_close_snapshot(tmp_path):
    store = Store(str(tmp_path / 'signals.db'))
    await store.init()
    signal_id = await _signal(store)

    await store.set_signal_status(signal_id, 'traded')
    await store.ensure_manual_trade(signal_id, 100)
    closed = await store.update_manual_trade(
        signal_id,
        state='closed',
        close_reason='TP',
        close_price=110,
    )

    assert closed['state'] == 'closed'
    assert closed['close_reason'] == 'TP'
    assert closed['return_pct'] == pytest.approx(10.0)
    original_closed_at = closed['closed_at']
    original_close_price = closed['close_price']

    edited = await store.update_manual_trade(
        signal_id,
        state='closed',
        close_reason='manual_time',
        close_price=999,
    )

    assert edited['close_reason'] == 'manual_time'
    assert edited['closed_at'] == original_closed_at
    assert edited['close_price'] == original_close_price
    assert edited['return_pct'] == pytest.approx(10.0)


@pytest.mark.asyncio
async def test_short_trade_return_is_direction_adjusted(tmp_path):
    store = Store(str(tmp_path / 'signals.db'))
    await store.init()
    signal_id = await _signal(store, side='SHORT', username='short_source')
    await store.ensure_manual_trade(signal_id, 100)

    closed = await store.update_manual_trade(
        signal_id,
        state='closed',
        close_reason='TP',
        close_price=90,
    )

    assert closed['return_pct'] == pytest.approx(10.0)


@pytest.mark.asyncio
async def test_closed_trade_cannot_be_removed_by_ignored_status_transition(tmp_path):
    store = Store(str(tmp_path / 'signals.db'))
    await store.init()
    signal_id = await _signal(store)
    await store.ensure_manual_trade(signal_id, 100)
    await store.update_manual_trade(signal_id, state='closed', close_reason='SL', close_price=95)

    assert await store.remove_open_manual_trade(signal_id) is False


@pytest.mark.asyncio
async def test_statistics_separate_signal_counts_from_manual_trades(tmp_path):
    store = Store(str(tmp_path / 'signals.db'))
    await store.init()
    signal_id = await _signal(store, username='alpha')
    await store.set_signal_status(signal_id, 'traded')
    await store.ensure_manual_trade(signal_id, 100)
    await store.update_manual_trade(signal_id, state='closed', close_reason='TP', close_price=110)

    stats = await store.statistics(hours=None)

    assert stats['classes'][0]['signal_class'] == 'A'
    assert stats['classes'][0]['total'] == 1
    assert stats['classes'][0]['traded'] == 1
    assert stats['trades']['total'] == 1
    assert stats['trades']['closed'] == 1
    assert stats['trades']['wins'] == 1
    assert stats['trades']['win_rate'] == pytest.approx(100.0)


@pytest.mark.asyncio
async def test_store_date_range_filtering_and_paper_trades(tmp_path):
    store = Store(str(tmp_path / 'signals.db'))
    await store.init()
    signal_id = await _signal(store, username='trader1')

    # Test list_signals with date bounds
    all_sigs = await store.list_signals(hours=0)
    assert len(all_sigs) == 1

    matched_sigs = await store.list_signals(start_date='2020-01-01', end_date='2030-12-31')
    assert len(matched_sigs) == 1

    unmatched_sigs = await store.list_signals(start_date='2010-01-01', end_date='2015-01-01')
    assert len(unmatched_sigs) == 0

    # Test create and list paper trades with post info joined
    trade_id = await store.create_paper_trade(
        signal_id=signal_id,
        symbol='BTCUSDT',
        side='LONG',
        signal_class='A',
        leverage=5,
        margin_usdt=10.0,
        notional_usdt=50.0,
        entry_price=100.0,
        tp_price=110.0,
        sl_price=95.0,
        target_label='TP1',
    )
    assert trade_id > 0

    open_paper = await store.list_paper_trades(state='open')
    assert len(open_paper) == 1
    assert open_paper[0]['username'] == 'trader1'
    assert open_paper[0]['target_label'] == 'TP1'
    assert open_paper[0]['post_text'] == 'LONG BTC entry 100 TP 110 SL 95'

    # Test get_signal returns enriched post info and paper trades
    sig = await store.get_signal(signal_id)
    assert sig is not None
    assert sig['post_text'] == 'LONG BTC entry 100 TP 110 SL 95'
    pts = await store.get_paper_trades_by_signal_id(signal_id)
    assert len(pts) == 1
    assert pts[0]['id'] == trade_id

