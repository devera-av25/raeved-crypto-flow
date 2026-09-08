import asyncio
import tempfile
from datetime import datetime, timezone
from pathlib import Path
import pytest

from app.models import MarketSnapshot, SocialPost
from app.paper_trader import PaperTradingEngine
from app.store import Store


class MockPriceFeed:
    def __init__(self, prices: dict[str, float] | None = None):
        self.prices = prices or {}

    def get(self, symbol: str):
        price = self.prices.get(symbol)
        if price is None:
            return None
        return MarketSnapshot(symbol=symbol, price=price, event_time=datetime.now(timezone.utc))

    async def ensure_price(self, symbol: str):
        return self.get(symbol)


@pytest.fixture
def temp_store(tmp_path: Path):
    db_file = tmp_path / 'test_paper.db'
    return Store(str(db_file))


async def _insert_test_signal(
    store: Store,
    post_id: str,
    symbol: str,
    side: str,
    signal_class: str,
    source_price: float,
    entries: list[float] | None = None,
    entry_low: float | None = None,
    entry_high: float | None = None,
    targets: list[float] | None = None,
    stop_loss: float | None = None,
    username: str = 'testtrader',
) -> dict:
    from app.models import AIAnalysis, SignalEvidence, TradePlanExtraction
    now = datetime.now(timezone.utc)
    post = SocialPost(
        id=post_id,
        username=username,
        text=f'Signal {symbol} {side}',
        created_at=now,
        detected_at=now,
    )
    await store.save_post_if_new(post)
    analysis = AIAnalysis(
        relevant=True,
        assets=[symbol.replace('USDT', '')],
        direction='bullish' if side == 'LONG' else 'bearish',
        confidence=0.9,
        trade_plan=TradePlanExtraction(
            entries=entries or [],
            entry_low=entry_low,
            entry_high=entry_high,
            entry_kind='explicit_entry' if entries else 'entry_zone' if (entry_low and entry_high) else 'none',
            targets=targets or [],
            stop_loss=stop_loss,
        ),
    )
    sig_id = await store.save_signal(
        post=post,
        symbol=symbol,
        side=side,
        signal_class=signal_class,
        analysis=analysis,
        evidence=SignalEvidence(),
        source_time_price=source_price,
        source_time_price_at=now,
        source_time_price_method='test',
        baseline_price=source_price,
        baseline_price_at=now,
    )
    return await store.get_signal(sig_id)


@pytest.mark.asyncio
async def test_paper_trading_bankroll_and_exposure_cap(temp_store: Store):
    await temp_store.init()
    market = MockPriceFeed({'BTCUSDT': 60000.0, 'ETHUSDT': 3000.0, 'SOLUSDT': 150.0})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 20.0,
        'paper_margin_pct': 5.0,  # $1.00 margin
        'paper_max_exposure_pct': 50.0,  # $10.00 max margin exposure
        'paper_leverage': 5,
        'paper_max_open': 10,
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    summary = await temp_store.get_paper_account_summary(
        initial_balance=engine.initial_balance,
        margin_pct=engine.margin_pct,
        max_exposure_pct=engine.max_exposure_pct,
    )
    assert summary['initial_balance'] == 20.0
    assert summary['current_balance'] == 20.0
    assert summary['max_exposure_amount'] == 10.0
    assert summary['available_margin'] == 10.0
    assert summary['next_trade_margin'] == 1.0  # 5% of $20.00


@pytest.mark.asyncio
async def test_paper_trading_class_rules_and_momentum_confirmation(temp_store: Store):
    await temp_store.init()
    market = MockPriceFeed({'BTCUSDT': 60100.0, 'DOGEUSDT': 0.15})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 20.0,
        'paper_margin_pct': 5.0,
        'paper_max_exposure_pct': 50.0,
        'paper_leverage': 5,
        'paper_max_open': 10,
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    # 1. Negative momentum should be REJECTED (directional_since_signal_pct <= 0)
    sig_neg = await _insert_test_signal(
        temp_store, 'post-1', 'BTCUSDT', 'LONG', 'A',
        source_price=60500.0,  # Current 60100 < 60500 => -0.66%
        entries=[60000.0], targets=[63000.0], stop_loss=59000.0,
    )
    trade_id = await engine.evaluate_signal(sig_neg)
    assert trade_id is None, 'Should reject trades when directional momentum is <= 0'

    # 2. Class D and Class E must strictly be manual (never auto-traded)
    sig_d = await _insert_test_signal(
        temp_store, 'post-2', 'BTCUSDT', 'LONG', 'D',
        source_price=60000.0,  # Current 60100 > 60000 => +0.16%
        entries=[60000.0],
    )
    assert await engine.evaluate_signal(sig_d) is None, 'Class D must never be auto-traded'

    sig_e = await _insert_test_signal(
        temp_store, 'post-3', 'BTCUSDT', 'LONG', 'E',
        source_price=60000.0,
    )
    assert await engine.evaluate_signal(sig_e) is None, 'Class E must never be auto-traded'

    # 3. Class A with positive momentum (+0.16%) should enter successfully
    sig_a = await _insert_test_signal(
        temp_store, 'post-4', 'BTCUSDT', 'LONG', 'A',
        source_price=60000.0,
        entries=[60000.0], targets=[62000.0], stop_loss=59000.0,
    )
    trade_id_a = await engine.evaluate_signal(sig_a)
    assert trade_id_a is not None
    trade = await temp_store.get_paper_trade_by_signal_id(sig_a['id'])
    assert trade is not None
    assert trade['state'] == 'open'
    assert trade['margin_usdt'] == 1.0
    assert trade['leverage'] == 5
    assert trade['notional_usdt'] == 5.0
    assert trade['tp_price'] == 62000.0
    assert trade['sl_price'] == 59000.0

    # 4. Slow-moving crypto: price moved +2.5% past authored entry, but TP (65000) not hit yet
    market.prices['DOGEUSDT'] = 0.155  # +3.3% from source 0.150
    sig_slow = await _insert_test_signal(
        temp_store, 'post-slow', 'DOGEUSDT', 'LONG', 'A',
        source_price=0.150,
        entries=[0.150], targets=[0.180], stop_loss=0.140,
    )
    trade_id_slow = await engine.evaluate_signal(sig_slow)
    assert trade_id_slow is not None, 'Slow-moving coin should enter since momentum is positive and TP/SL not hit'


@pytest.mark.asyncio
async def test_paper_trading_class_c_synthetic_tp_sl(temp_store: Store):
    await temp_store.init()
    market = MockPriceFeed({'SOLUSDT': 102.0})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 20.0,
        'paper_margin_pct': 5.0,
        'paper_max_exposure_pct': 50.0,
        'paper_leverage': 5,
        'paper_max_open': 10,
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    # Class C missing TP and SL:
    # Synthetic TP should be +5% from entry, synthetic SL should be -10% from entry
    sig_c = await _insert_test_signal(
        temp_store, 'post-5', 'SOLUSDT', 'LONG', 'C',
        source_price=100.0,  # Current 102.0 > 100.0 => +2.0% positive momentum
        entries=[101.0], targets=[], stop_loss=None,
    )
    trade_id_c = await engine.evaluate_signal(sig_c)
    assert trade_id_c is not None
    trade = await temp_store.get_paper_trade_by_signal_id(sig_c['id'])
    assert trade is not None
    assert trade['tp_price'] == round(101.0 * 1.05, 6)
    assert trade['sl_price'] == round(101.0 * 0.90, 6)


@pytest.mark.asyncio
async def test_paper_trading_tp_and_sl_auto_exit_and_compounding(temp_store: Store):
    await temp_store.init()
    market = MockPriceFeed({'BTCUSDT': 60100.0})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 20.0,
        'paper_margin_pct': 5.0,
        'paper_max_exposure_pct': 50.0,
        'paper_leverage': 5,
        'paper_max_open': 10,
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    sig = await _insert_test_signal(
        temp_store, 'post-6', 'BTCUSDT', 'LONG', 'A',
        source_price=60000.0,
        entries=[60000.0], targets=[63000.0], stop_loss=59000.0,
    )
    trade_id = await engine.evaluate_signal(sig)
    assert trade_id is not None

    # Simulate price moving to TP target (63,500 >= 63,000)
    market.prices['BTCUSDT'] = 63500.0
    closed_count = await engine.check_open_trades()
    assert closed_count == 1

    closed_trade = await temp_store.get_paper_trade_by_signal_id(sig['id'])
    assert closed_trade['state'] == 'closed'
    assert closed_trade['close_reason'] == 'TP'
    assert closed_trade['close_price'] == 63000.0
    # Filled at current market 60100 -> exit 63000 = (63000/60100 - 1) * 100 = 4.8253%
    # Gross PnL: $1.00 * 5 * 0.048253 = $0.2413
    # Total round-trip fees (0.05% entry + 0.05% exit on ~$5 notional) ≈ $0.0051
    # Net PnL is ~$0.2361, net return on $1 margin is ~23.6%
    assert closed_trade['pnl_usdt'] == 0.2361
    assert round(closed_trade['return_pct'], 1) == 23.6

    # Check compounding: bankroll increased with net PnL
    summary = await temp_store.get_paper_account_summary(
        initial_balance=engine.initial_balance,
        margin_pct=engine.margin_pct,
        max_exposure_pct=engine.max_exposure_pct,
    )
    assert summary['current_balance'] == 20.2361
    assert summary['wins'] == 1
    assert summary['total_closed'] == 1
    assert summary['win_rate'] == 100.0
    # Compounding next trade margin
    assert summary['next_trade_margin'] == round(summary['current_balance'] * 0.05, 2)


@pytest.mark.asyncio
async def test_paper_trading_allows_multiple_trades_same_currency(temp_store: Store):
    """Verify that multiple concurrent paper trades on the same currency (e.g. BTC from different traders) are allowed."""
    await temp_store.init()
    market = MockPriceFeed({'BTCUSDT': 60100.0})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 20.0,
        'paper_margin_pct': 5.0,
        'paper_max_exposure_pct': 50.0,
        'paper_leverage': 5,
        'paper_max_open': 10,
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    # Signal 1: BTC call from trader A
    sig_1 = await _insert_test_signal(
        temp_store, 'post-trader-a', 'BTCUSDT', 'LONG', 'A',
        source_price=60000.0,
        entries=[60000.0], targets=[63000.0], stop_loss=59000.0,
    )
    # Signal 2: Another BTC call from trader B
    sig_2 = await _insert_test_signal(
        temp_store, 'post-trader-b', 'BTCUSDT', 'LONG', 'A',
        source_price=60000.0,
        entries=[60000.0], targets=[64000.0], stop_loss=58500.0,
    )

    trade_1 = await engine.evaluate_signal(sig_1)
    trade_2 = await engine.evaluate_signal(sig_2)

    assert trade_1 is not None
    assert trade_2 is not None
    assert trade_1 != trade_2

    open_trades = await temp_store.get_open_paper_trades()
    btc_trades = [t for t in open_trades if t['symbol'] == 'BTCUSDT']
    assert len(btc_trades) == 2, 'Both trades on BTCUSDT should be concurrently open and tracking'


@pytest.mark.asyncio
async def test_paper_source_analytics_grouping(temp_store: Store):
    """Verify get_paper_source_analytics aggregates metrics per signal provider."""
    await temp_store.init()
    market = MockPriceFeed({'BTCUSDT': 60100.0, 'ETHUSDT': 3050.0})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 100.0,
        'paper_margin_pct': 5.0,
        'paper_max_exposure_pct': 50.0,
        'paper_leverage': 5,
        'paper_max_open': 10,
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    # Trader Alpha gives a winning signal that hits TP
    sig_alpha = await _insert_test_signal(
        temp_store, 'post-alpha', 'BTCUSDT', 'LONG', 'A',
        source_price=60000.0, entries=[60000.0], targets=[61000.0], stop_loss=58000.0,
        username='alpha_trader',
    )
    t_alpha = await engine.evaluate_signal(sig_alpha)
    assert t_alpha is not None

    # Hit TP on Alpha
    market.prices['BTCUSDT'] = 61100.0
    await engine.check_open_trades()

    # Trader Beta gives a trade that stays open
    sig_beta = await _insert_test_signal(
        temp_store, 'post-beta', 'ETHUSDT', 'LONG', 'A',
        source_price=3000.0, entries=[3000.0], targets=[3500.0], stop_loss=2800.0,
        username='beta_trader',
    )
    t_beta = await engine.evaluate_signal(sig_beta)
    assert t_beta is not None

    sources = await temp_store.get_paper_source_analytics()
    assert len(sources) == 2

    alpha_stat = next(s for s in sources if s['username'] == 'alpha_trader')
    assert alpha_stat['total_trades'] == 1
    assert alpha_stat['open_trades'] == 0
    assert alpha_stat['closed_trades'] == 1
    assert alpha_stat['wins'] == 1
    assert alpha_stat['win_rate'] == 100.0
    assert alpha_stat['realized_pnl'] > 0

    beta_stat = next(s for s in sources if s['username'] == 'beta_trader')
    assert beta_stat['total_trades'] == 1
    assert beta_stat['open_trades'] == 1
    assert beta_stat['closed_trades'] == 0
    assert beta_stat['win_rate'] is None


@pytest.mark.asyncio
async def test_paper_trading_unlimited_open_positions(temp_store: Store):
    """Verify that paper_max_open=0 allows positions as long as exposure headroom permits."""
    await temp_store.init()
    prices = {f'SYM{i}USDT': 10.0 for i in range(15)}
    market = MockPriceFeed(prices)
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 1000.0,
        'paper_margin_pct': 2.0,  # 2% per trade = $20
        'paper_max_exposure_pct': 50.0,  # $500 max exposure => can take up to 25 trades
        'paper_leverage': 5,
        'paper_max_open': 0,  # UNLIMITED (constrained only by exposure)
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    opened = []
    for i in range(12):
        sig = await _insert_test_signal(
            temp_store, f'post-unl-{i}', f'SYM{i}USDT', 'LONG', 'A',
            source_price=9.5, entries=[9.8], targets=[12.0], stop_loss=8.0,
        )
        tid = await engine.evaluate_signal(sig)
        assert tid is not None, f"Trade {i} should open under unlimited setting"
        opened.append(tid)

    assert len(opened) == 12
    open_trades = await temp_store.get_open_paper_trades()
    assert len(open_trades) == 12


@pytest.mark.asyncio
async def test_paper_trading_force_tp_override_roe(temp_store: Store):
    """Verify Force TP override triggers at specified return % (ROE) and closes immediately."""
    await temp_store.init()
    market = MockPriceFeed({'BTCUSDT': 60100.0})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 20.0,
        'paper_margin_pct': 5.0,
        'paper_max_exposure_pct': 50.0,
        'paper_leverage': 5,
        'paper_max_open': 10,
        'paper_force_tp_enabled': True,
        'paper_force_tp_pct': 10.0,  # Force TP at 10% ROE
        'paper_force_tp_mode': 'roe',
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    # Signal has a high TP target of 70,000 (which is +16.6% price move)
    sig = await _insert_test_signal(
        temp_store, 'post-force-tp', 'BTCUSDT', 'LONG', 'A',
        source_price=60000.0,
        entries=[60000.0], targets=[70000.0], stop_loss=58000.0,
    )
    trade_id = await engine.evaluate_signal(sig)
    assert trade_id is not None

    # Move price up slightly: entry 60,100 -> 61,400 is +2.16% price move.
    # At 5x leverage, gross return is 2.16% * 5 = +10.8% return.
    # Net of fees (~0.1%), return is ~10.7% >= 10.0% Force TP target.
    market.prices['BTCUSDT'] = 61400.0
    closed_count = await engine.check_open_trades()
    assert closed_count == 1

    closed = await temp_store.get_paper_trade_by_signal_id(sig['id'])
    assert closed is not None
    assert closed['state'] == 'closed'
    assert closed['close_reason'] == 'Force TP'
    assert closed['close_price'] == 61400.0
    assert closed['return_pct'] >= 10.0
    assert closed['pnl_usdt'] > 0


@pytest.mark.asyncio
async def test_paper_trading_force_tp_override_price(temp_store: Store):
    """Verify Force TP override triggers at specified price gain %."""
    await temp_store.init()
    market = MockPriceFeed({'ETHUSDT': 3010.0})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 20.0,
        'paper_margin_pct': 5.0,
        'paper_max_exposure_pct': 50.0,
        'paper_leverage': 5,
        'paper_max_open': 10,
        'paper_force_tp_enabled': True,
        'paper_force_tp_pct': 10.0,  # Force TP at 10% price gain
        'paper_force_tp_mode': 'price',
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    sig = await _insert_test_signal(
        temp_store, 'post-force-price', 'ETHUSDT', 'LONG', 'A',
        source_price=3000.0,
        entries=[3000.0], targets=[4000.0], stop_loss=2500.0,
    )
    trade_id = await engine.evaluate_signal(sig)
    assert trade_id is not None

    # Price moves +5% (3,160): should NOT trigger because price target is 10%
    market.prices['ETHUSDT'] = 3160.0
    closed_count = await engine.check_open_trades()
    assert closed_count == 0

    # Price moves +10.5% (3,326 >= 3,010 * 1.105): triggers Force TP
    market.prices['ETHUSDT'] = 3326.0
    closed_count = await engine.check_open_trades()
    assert closed_count == 1

    closed = await temp_store.get_paper_trade_by_signal_id(sig['id'])
    assert closed['state'] == 'closed'
    assert closed['close_reason'] == 'Force TP'
    assert closed['close_price'] == 3326.0


@pytest.mark.asyncio
async def test_paper_trading_separate_trade_per_tp(temp_store: Store):
    """Verify that multiple targets create separate paper trades with same SL and same trade margin."""
    await temp_store.init()
    market = MockPriceFeed({'BTCUSDT': 60100.0})
    runtime_values = {
        'paper_trading_enabled': True,
        'paper_initial_balance': 1000.0,
        'paper_margin_pct': 5.0,  # $50 margin per trade
        'paper_max_exposure_pct': 50.0,
        'paper_leverage': 5,
        'paper_max_open': 10,
    }
    engine = PaperTradingEngine(temp_store, market, runtime_values)

    sig = await _insert_test_signal(
        temp_store, 'post-multi-tp', 'BTCUSDT', 'LONG', 'A',
        source_price=60000.0,
        entries=[60000.0],
        targets=[61000.0, 62000.0, 63000.0],
        stop_loss=59000.0,
    )
    trade_ids = await engine.evaluate_signal(sig)
    assert isinstance(trade_ids, list)
    assert len(trade_ids) == 3

    trades = await temp_store.get_paper_trades_by_signal_id(sig['id'])
    assert len(trades) == 3

    labels = [t['target_label'] for t in trades]
    assert labels == ['TP1', 'TP2', 'TP3']

    # All trades share the exact same SL and exact same trade margin (no splitting)
    assert all(t['sl_price'] == 59000.0 for t in trades)
    assert all(t['margin_usdt'] == trades[0]['margin_usdt'] for t in trades)
    assert [t['tp_price'] for t in trades] == [61000.0, 62000.0, 63000.0]

    # Price moves to 61,500: hits TP1 (61,000), but not TP2 (62,000) or TP3 (63,000)
    market.prices['BTCUSDT'] = 61500.0
    closed_count = await engine.check_open_trades()
    assert closed_count == 1

    trades_after = await temp_store.get_paper_trades_by_signal_id(sig['id'])
    closed_trades = [t for t in trades_after if t['state'] == 'closed']
    open_trades = [t for t in trades_after if t['state'] == 'open']

    assert len(closed_trades) == 1
    assert closed_trades[0]['target_label'] == 'TP1'
    assert closed_trades[0]['close_reason'] == 'TP'
    assert closed_trades[0]['close_price'] == 61000.0

    assert len(open_trades) == 2
    assert [t['target_label'] for t in open_trades] == ['TP2', 'TP3']


