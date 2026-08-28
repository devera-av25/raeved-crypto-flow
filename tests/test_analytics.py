import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import app.analytics as analytics_module
from app.analytics import OutcomeTracker
from app.models import AIAnalysis, MarketSnapshot, Signal, SocialPost, TradePlanExtraction
from app.paper import FuturesPaperExecutor, SignalEngine
from app.store import Store


@pytest.mark.asyncio
async def test_signal_outcome_analytics_tracks_returns_latency_and_trade_plan(tmp_path):
    store = Store(str(tmp_path / 'analytics.db'))
    await store.init()

    now = datetime.now(timezone.utc)
    post = SocialPost(
        id='post-1',
        username='source_a',
        text='$BTC LONG\nEntry: 100\nTP1: 110\nTP2: 120\nSL: 95\nCross 10x-20x',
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
        trade_plan=TradePlanExtraction(
            entry_low=100,
            entry_high=100,
            entry_kind='explicit_entry',
            targets=[110, 120],
            stop_loss=95,
            source_leverage_min=10,
            source_leverage_max=20,
            margin_mode='cross',
        ),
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
        source_time_price=99.0,
        source_time_price_at=post.created_at,
        source_time_price_method='agg_trade_at_or_before_post',
        source_to_detection_return_pct=1.010101,
        source_to_detection_directional_return_pct=1.010101,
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
    assert data['validation']['completed_actionable_30m'] == 0
    assert data['validation']['live_execution_supported'] is False

    recent = data['recent_outcomes'][0]
    assert recent['call_side'] == 'LONG'
    assert recent['entry_low'] == 100
    assert recent['entry_high'] == 100
    assert recent['targets'] == [110, 120]
    assert recent['stop_loss'] == 95
    assert recent['source_leverage_min'] == 10
    assert recent['source_leverage_max'] == 20
    assert recent['margin_mode'] == 'cross'
    assert recent['execution_status'] == 'eligible'
    assert recent['source_time_price'] == 99.0
    assert recent['baseline_price'] == 100.0
    assert recent['source_time_price_method'] == 'agg_trade_at_or_before_post'
    assert recent['source_to_detection_return_pct'] == 1.010101
    assert recent['detection_delay_s'] == 5.0


@pytest.mark.asyncio
async def test_paper_trade_and_account_state_are_restorable_atomically(tmp_path):
    store = Store(str(tmp_path / 'paper-state.db'))
    await store.init()
    engine = SignalEngine(min_score=0)
    analysis = AIAnalysis(relevant=True, assets=['BTC'], direction='bullish', confidence=1, impact=1, urgency=1, risk=0)
    signal = engine.build('paper-post', 'source', analysis)[0]
    executor = FuturesPaperExecutor(10000, .10, .50, fee_rate=0, slippage_rate=0)
    trade = executor.simulate(signal, 100, {'BTCUSDT': 100})

    assert trade is not None
    await store.save_trade_and_account_state(trade, executor.state_dump())
    state = await store.get_paper_account_state()
    restored = FuturesPaperExecutor(1, .10, .50)
    restored.restore_state(state)

    assert restored.portfolio.cash_usdt == executor.portfolio.cash_usdt
    assert restored.portfolio.open_lots == executor.portfolio.open_lots
    assert restored.portfolio.positions == executor.portfolio.positions


@pytest.mark.asyncio
async def test_daily_loss_limit_uses_first_equity_snapshot_of_utc_day(tmp_path):
    store = Store(str(tmp_path / 'daily-loss.db'))
    await store.init()
    await store.save_equity_snapshot(1000, 1000, {})

    assert await store.daily_loss_limit_reached(979, 1000, .02) is True
    assert await store.daily_loss_limit_reached(980, 1000, .02) is True
    assert await store.daily_loss_limit_reached(981, 1000, .02) is False


@pytest.mark.asyncio
async def test_signal_decision_snapshot_persists_evidence_features_and_gates(tmp_path):
    store = Store(str(tmp_path / 'decision.db'))
    await store.init()

    await store.save_signal_decision(
        7,
        {'direction': [{'text': 'LONG'}]},
        {'mark_price': 100.0, 'symbol': 'BTCUSDT'},
        {'execution_ok': True, 'viability_score': 82.0},
    )

    import aiosqlite
    async with aiosqlite.connect(store.path) as db:
        row = await (await db.execute(
            'SELECT evidence_json, market_features_json, gate_results_json FROM signal_decisions WHERE signal_id = 7'
        )).fetchone()
    assert row is not None
    assert 'LONG' in row[0]
    assert 'BTCUSDT' in row[1]
    assert '82.0' in row[2]


@pytest.mark.asyncio
async def test_low_score_signal_still_exposes_source_call_before_execution(tmp_path):
    store = Store(str(tmp_path / 'research-plan.db'))
    await store.init()
    now = datetime.now(timezone.utc)
    post = SocialPost(
        id='post-research',
        username='source_b',
        text='SHORT ETH: 2500\nTP: 2400\nSL: 2600',
        created_at=now,
        detected_at=now,
    )
    await store.save_post_if_new(post)
    analysis = AIAnalysis(
        relevant=True,
        assets=['ETH'],
        direction='bearish',
        trade_plan=TradePlanExtraction(
            entry_low=2500,
            entry_high=2500,
            entry_kind='side_price_shorthand',
            targets=[2400],
            stop_loss=2600,
        ),
    )
    signal = Signal(
        post_id=post.id,
        username=post.username,
        symbol='ETHUSDT',
        side='NONE',
        score=60,
        reason='trade_signal: bearish',
        analysis=analysis,
        created_at=now,
    )
    signal_id = await store.save_signal(signal)
    await store.create_signal_outcome(
        signal_id=signal_id,
        signal=signal,
        post=post,
        ai_started_at=now,
        ai_completed_at=now,
        baseline_price=2500,
        baseline_at=now,
        price_ready_at=now,
        market_supported=True,
    )

    data = await store.analytics(window_hours=24)
    recent = data['recent_outcomes'][0]

    assert recent['side'] == 'NONE'
    assert recent['call_side'] == 'SHORT'
    assert recent['execution_status'] == 'research'
    assert recent['entry_low'] == 2500
    assert recent['targets'] == [2400]
    assert recent['stop_loss'] == 2600


@pytest.mark.asyncio
async def test_outcome_tracker_tracks_source_time_and_refreshes_detection_horizons(tmp_path, monkeypatch):
    store = Store(str(tmp_path / 'fresh-outcomes.db'))
    await store.init()
    now = datetime.now(timezone.utc)
    post = SocialPost(
        id='post-refresh',
        username='source_a',
        text='$BTC LONG NOW!',
        created_at=now - timedelta(seconds=20),
        detected_at=now,
    )
    await store.save_post_if_new(post)
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        direction='bullish',
        trade_plan=TradePlanExtraction(entry_kind='market_now'),
    )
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
            self.historical_calls = 0

        async def historical_price(self, symbol, at):
            self.historical_calls += 1
            return (
                MarketSnapshot(symbol=symbol, price=98.0, event_time=at - timedelta(milliseconds=100)),
                'agg_trade_at_or_before_post',
            )

        async def refresh_price(self, symbol):
            self.calls += 1
            return MarketSnapshot(symbol=symbol, price=101.0 + self.calls, event_time=datetime.now(timezone.utc))

    market = FakeMarket()
    tracker = OutcomeTracker(store, market)
    monkeypatch.setattr(analytics_module, 'OUTCOME_WINDOWS', ((0, '30s'), (0, '1m'), (0, '5m'), (0, '15m'), (0, '30m')))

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
    recent = data['recent_outcomes'][0]

    assert market.historical_calls == 1
    assert market.calls == 5
    assert recent['entry_kind'] == 'market_now'
    assert recent['source_time_price'] == 98.0
    assert recent['baseline_price'] == 100.0
    assert recent['source_time_price_method'] == 'agg_trade_at_or_before_post'
    assert recent['source_to_detection_return_pct'] == pytest.approx(2.040816, abs=1e-6)
    assert recent['source_to_detection_directional_return_pct'] == pytest.approx(2.040816, abs=1e-6)
    assert recent['detection_delay_s'] == pytest.approx(20.0, abs=0.01)
    assert data['horizons']['30s']['avg_pct'] == 2.0
    assert data['horizons']['1m']['avg_pct'] == 3.0
    assert data['horizons']['5m']['avg_pct'] == 4.0
    assert data['horizons']['15m']['avg_pct'] == 5.0
    assert data['horizons']['30m']['avg_pct'] == 6.0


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


@pytest.mark.asyncio
async def test_analytics_preserves_recorded_indicator_context_at_decision_time(tmp_path):
    store = Store(str(tmp_path / 'indicators.db'))
    await store.init()
    signal = Signal(
        post_id='indicator-post', username='source_a', symbol='BTCUSDT', side='LONG',
        score=80, reason='trade_signal: bullish', analysis=AIAnalysis(relevant=True, direction='bullish'),
    )
    signal_id = await store.save_signal(signal)
    indicators = {'timeframe': '15m', 'rsi_14': 57.2, 'macd_state': 'bullish'}
    await store.save_signal_decision(signal_id, {}, {'indicators': indicators}, {})

    data = await store.analytics(window_hours=24)

    assert data['recent_outcomes'][0]['decision_indicators'] == indicators
