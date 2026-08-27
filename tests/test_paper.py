from app.models import AIAnalysis
from app.paper import FuturesPaperExecutor, SignalEngine


def test_low_score_does_not_trade():
    engine = SignalEngine(min_score=75)
    analysis = AIAnalysis(relevant=True, assets=['BTC'], direction='bullish', confidence=.2, impact=.2, urgency=.2, risk=.8)
    signals = engine.build('p1', 'source', analysis)
    assert len(signals) == 1
    assert signals[0].side == 'NONE'


def test_clear_call_can_score_high_without_entry_tp_or_sl():
    engine = SignalEngine(min_score=50)
    analysis = AIAnalysis(
        relevant=True,
        assets=['ARIA'],
        event_type='directional_call',
        direction='bullish',
        confidence=.95,
        impact=.85,
        urgency=.75,
        risk=.1,
    )

    signal = engine.build('p-no-plan', 'source', analysis)[0]

    assert signal.analysis.trade_plan.entry_low is None
    assert signal.analysis.trade_plan.targets == []
    assert signal.analysis.trade_plan.stop_loss is None
    assert signal.score >= 80
    assert signal.side == 'LONG'


def test_high_quality_bullish_signal_opens_long():
    engine = SignalEngine(min_score=70)
    analysis = AIAnalysis(relevant=True, assets=['BTC'], direction='bullish', confidence=.95, impact=.9, urgency=.9, risk=.1)
    signal = engine.build('p2', 'source', analysis)[0]
    assert signal.side == 'LONG'

    paper = FuturesPaperExecutor(starting_cash=100000, max_position_pct=.03, max_asset_exposure_pct=.10)
    trade = paper.simulate(signal, market_price=100000, all_prices={'BTCUSDT': 100000})

    assert trade is not None
    assert trade.side == 'LONG'
    assert trade.notional_usdt <= 3000.01
    assert paper.portfolio.positions['BTCUSDT'] > 0
    assert paper.portfolio.avg_costs['BTCUSDT'] == trade.fill_price
    assert len(paper.portfolio.open_lots['BTCUSDT']) == 1
    assert paper.portfolio.open_lots['BTCUSDT'][0]['post_id'] == 'p2'
    assert paper.portfolio.cash_usdt == 100000 - trade.fee_usdt


def test_same_direction_signal_fills_aggregate_but_keep_two_open_lots():
    engine = SignalEngine(min_score=0)
    analysis = AIAnalysis(relevant=True, assets=['BICO'], direction='bullish', confidence=1, impact=1, urgency=1, risk=0)
    first = engine.build('bico-1', 'source_a', analysis)[0]
    second = engine.build('bico-2', 'source_b', analysis)[0]
    paper = FuturesPaperExecutor(starting_cash=100000, max_position_pct=.03, max_asset_exposure_pct=.10, fee_rate=0, slippage_rate=0)

    t1 = paper.simulate(first, market_price=0.027, all_prices={'BICOUSDT': 0.027})
    t2 = paper.simulate(second, market_price=0.028, all_prices={'BICOUSDT': 0.028})

    assert t1 is not None and t2 is not None
    assert len(paper.portfolio.positions) == 1
    assert len(paper.portfolio.open_lots['BICOUSDT']) == 2
    assert {lot['username'] for lot in paper.portfolio.open_lots['BICOUSDT']} == {'source_a', 'source_b'}
    assert sum(lot['quantity'] for lot in paper.portfolio.open_lots['BICOUSDT']) == paper.portfolio.positions['BICOUSDT']


def test_bearish_signal_can_open_short_from_flat():
    engine = SignalEngine(min_score=70)
    analysis = AIAnalysis(relevant=True, assets=['ETH'], direction='bearish', confidence=.95, impact=.9, urgency=.9, risk=.1)
    signal = engine.build('p3', 'source', analysis)[0]
    assert signal.side == 'SHORT'

    paper = FuturesPaperExecutor(starting_cash=100000, max_position_pct=.03, max_asset_exposure_pct=.10)
    trade = paper.simulate(signal, market_price=3000, all_prices={'ETHUSDT': 3000})

    assert trade is not None
    assert trade.side == 'SHORT'
    assert paper.portfolio.positions['ETHUSDT'] < 0


def test_opposite_signal_reduces_existing_one_way_position_and_open_lots():
    engine = SignalEngine(min_score=0)
    bullish = AIAnalysis(relevant=True, assets=['BTC'], direction='bullish', confidence=1, impact=1, urgency=1, risk=0)
    bearish = AIAnalysis(relevant=True, assets=['BTC'], direction='bearish', confidence=1, impact=1, urgency=1, risk=0)
    long_signal = engine.build('p-long', 'source', bullish)[0]
    short_signal = engine.build('p-short', 'source', bearish)[0]
    paper = FuturesPaperExecutor(starting_cash=10000, max_position_pct=.10, max_asset_exposure_pct=.50, fee_rate=0, slippage_rate=0)

    opened = paper.simulate(long_signal, market_price=100, all_prices={'BTCUSDT': 100})
    assert opened is not None
    qty_before = paper.portfolio.positions['BTCUSDT']
    lot_qty_before = sum(lot['quantity'] for lot in paper.portfolio.open_lots['BTCUSDT'])

    closed = paper.simulate(short_signal, market_price=110, all_prices={'BTCUSDT': 110})
    assert closed is not None
    assert paper.portfolio.positions.get('BTCUSDT', 0) <= qty_before
    assert paper.portfolio.realized_pnl_usdt > 0
    lot_qty_after = sum(lot['quantity'] for lot in paper.portfolio.open_lots.get('BTCUSDT', []))
    assert lot_qty_after < lot_qty_before


def test_asset_labels_are_normalized_and_deduplicated():
    engine = SignalEngine(min_score=70)
    analysis = AIAnalysis(
        relevant=True,
        assets=['$BMT', 'BMT/USDT', 'BMTUSDT', '#KAITO'],
        direction='bullish',
        confidence=.95,
        impact=.9,
        urgency=.9,
        risk=.1,
    )

    signals = engine.build('p4', 'source', analysis)

    assert [signal.symbol for signal in signals] == ['BMTUSDT', 'KAITOUSDT']
    assert all(signal.side == 'LONG' for signal in signals)


def test_futures_fee_slippage_and_leverage_are_configurable():
    engine = SignalEngine(min_score=0)
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        direction='bullish',
        confidence=1,
        impact=1,
        urgency=1,
        risk=0,
    )
    signal = engine.build('p5', 'source', analysis)[0]
    paper = FuturesPaperExecutor(
        starting_cash=10000,
        max_position_pct=.10,
        max_asset_exposure_pct=.50,
        fee_rate=.002,
        slippage_rate=.001,
        leverage=3,
    )

    trade = paper.simulate(signal, market_price=100, all_prices={'BTCUSDT': 100})

    assert trade is not None
    assert trade.fill_price == 100.1
    assert 2999 <= trade.notional_usdt <= 3001
    assert 5.99 <= trade.fee_usdt <= 6.01
    assert paper.portfolio.leverage == 3
    assert 999 <= paper.portfolio.used_margin({'BTCUSDT': 100}) <= 1001
