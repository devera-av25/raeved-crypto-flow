import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import app.analytics as analytics_module
from app.analytics import OutcomeTracker
from app.models import AIAnalysis, MarketSnapshot, Signal, SocialPost
from app.store import Store


@pytest.mark.asyncio
async def test_signal_outcome_analytics_tracks_returns_and_latency(tmp_path):
    store = Store(str(tmp_path / 'analytics.db'))
    await store.init()

    now = datetime.now(timezone.utc)
    post = SocialPost(
        id='post-1',
        username='source_a',
        text='$BTC looks bullish',
        created_at=now - timedelta(seconds=8),
        detected_at=now - timedelta(seconds=3),
        url='https://www.threads.com/@source_a/post/1',
    )
    assert await store.save_post_if_new(post) is True

    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='technical_analysis',
        direction='bullish',
        impact=.8,
        confidence=.9,
        urgency=.7,
        risk=.2,
    )
    signal = Signal(
        post_id=post.id,
        username=post.username,
        symbol='BTCUSDT',
        side='LONG',
        score=88.0,
        reason='technical_analysis: bullish',
        analysis=analysis,
        created_at=now,
    )
    signal_id = await store.save_signal(signal)
    assert signal_id > 0

    ai_started = now - timedelta(seconds=2.5)
    ai_completed = now - timedelta(seconds=1.5)
    price_ready = now - timedelta(seconds=1)
    await store.create_signal_outcome(
        signal_id=signal_id,
        signal=signal,
        post=post,
        ai_started_at=ai_started,
        ai_completed_at=ai_completed,
        baseline_price=100.0,
        baseline_at=price_ready,
        price_ready_at=price_ready,
        market_supported=True,
    )
    await store.update_signal_outcome_sample(signal_id, '1m', 102.0, 2.0, 2.0)
    await store.update_signal_outcome_sample(signal_id, '5m', 103.0, 3.0, 3.0)
    await store.save_equity_snapshot(90000.0, 100500.0, {'BTCUSDT': 0.1})

    data = await store.analytics(window_hours=24)

    assert data['summary']['signals'] == 1
    assert data['summary']['actionable_signals'] == 1
    assert data['summary']['market_observed'] == 1
    assert data['horizons']['1m']['avg_pct'] == 2.0
    assert data['horizons']['1m']['win_rate_pct'] == 100.0
    assert data['horizons']['5m']['avg_pct'] == 3.0
    assert data['sources'][0]['name'] == 'source_a'
    assert data['sources'][0]['avg_5m_pct'] == 3.0
    assert data['latency']['detection_avg_s'] == 5.0
    assert data['latency']['ai_avg_s'] == 1.0
    assert data['equity_curve'][-1]['equity_usdt'] == 100500.0


@pytest.mark.asyncio
async def test_outcome_tracker_refreshes_mark_price_instead_of_reusing_baseline(tmp_path, monkeypatch):
    store = Store(str(tmp_path / 'fresh-outcomes.db'))
    await store.init()
    now = datetime.now(timezone.utc)
    post = SocialPost(
        id='post-refresh',
        username='source_a',
        text='$BTC LONG',
        created_at=now,
        detected_at=now,
    )
    await store.save_post_if_new(post)
    analysis = AIAnalysis(relevant=True, assets=['BTC'], direction='bullish')
    signal = Signal(
        post_id=post.id,
        username=post.username,
        symbol='BTCUSDT',
        side='LONG',
        score=90,
        reason='trade_signal: bullish',
        analysis=analysis,
        created_at=now,
    )
    signal_id = await store.save_signal(signal)

    class FakeMarket:
        def __init__(self):
            self.calls = 0

        async def refresh_price(self, symbol):
            self.calls += 1
            return MarketSnapshot(symbol=symbol, price=101.0 + self.calls, event_time=datetime.now(timezone.utc))

    market = FakeMarket()
    tracker = OutcomeTracker(store, market)
    monkeypatch.setattr(analytics_module, 'OUTCOME_WINDOWS', ((0, '30s'), (0, '1m'), (0, '5m'), (0, '15m')))

    await tracker.register(
        signal_id=signal_id,
        signal=signal,
        post=post,
        ai_started_at=now,
        ai_completed_at=now,
        snapshot=MarketSnapshot(symbol='BTCUSDT', price=100.0, event_time=now),
        price_ready_at=now,
    )
    await asyncio.sleep(0.02)
    await tracker.close()

    data = await store.analytics(window_hours=24)
    assert market.calls == 4
    assert data['horizons']['30s']['avg_pct'] == 2.0
    assert data['horizons']['1m']['avg_pct'] == 3.0
    assert data['horizons']['5m']['avg_pct'] == 4.0
    assert data['horizons']['15m']['avg_pct'] == 5.0


@pytest.mark.asyncio
async def test_runtime_settings_persist_and_reset(tmp_path):
    store = Store(str(tmp_path / 'settings.db'))
    await store.init()

    await store.set_runtime_settings({
        'min_signal_score': 72.0,
        'threads_watchlist': ['alpha', 'beta'],
        'threads_poll_seconds': 30,
        'paper_leverage': 2.0,
    })
    values = await store.get_runtime_settings()

    assert values['min_signal_score'] == 72.0
    assert values['threads_watchlist'] == ['alpha', 'beta']
    assert values['threads_poll_seconds'] == 30
    assert values['paper_leverage'] == 2.0

    await store.clear_runtime_settings()
    assert await store.get_runtime_settings() == {}
