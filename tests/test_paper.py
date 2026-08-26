from app.models import AIAnalysis
from app.paper import PaperExecutor, SignalEngine


def test_low_score_does_not_trade():
    engine = SignalEngine(min_score=75)
    analysis = AIAnalysis(relevant=True, assets=['BTC'], direction='bullish', confidence=.2, impact=.2, urgency=.2, risk=.8)
    signals = engine.build('p1', 'source', analysis)
    assert len(signals) == 1
    assert signals[0].side == 'NONE'


def test_high_quality_signal_creates_paper_buy():
    engine = SignalEngine(min_score=70)
    analysis = AIAnalysis(relevant=True, assets=['BTC'], direction='bullish', confidence=.95, impact=.9, urgency=.9, risk=.1)
    signal = engine.build('p2', 'source', analysis)[0]
    assert signal.side == 'BUY'

    paper = PaperExecutor(starting_cash=100000, max_position_pct=.03, max_asset_exposure_pct=.10)
    trade = paper.simulate(signal, market_price=100000, all_prices={'BTCUSDT': 100000})
    assert trade is not None
    assert trade.notional_usdt <= 3000.01
    assert paper.portfolio.cash_usdt < 100000
    assert paper.portfolio.positions['BTCUSDT'] > 0
    assert paper.portfolio.avg_costs['BTCUSDT'] > trade.fill_price


def test_sell_never_opens_short_position():
    engine = SignalEngine(min_score=70)
    analysis = AIAnalysis(relevant=True, assets=['ETH'], direction='bearish', confidence=.95, impact=.9, urgency=.9, risk=.1)
    signal = engine.build('p3', 'source', analysis)[0]
    paper = PaperExecutor(starting_cash=100000, max_position_pct=.03, max_asset_exposure_pct=.10)
    assert paper.simulate(signal, market_price=3000, all_prices={'ETHUSDT': 3000}) is None
    assert paper.portfolio.positions.get('ETHUSDT', 0) == 0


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


def test_paper_fee_and_slippage_are_configurable():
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
    paper = PaperExecutor(
        starting_cash=10000,
        max_position_pct=.10,
        max_asset_exposure_pct=.50,
        fee_rate=.002,
        slippage_rate=.001,
    )

    trade = paper.simulate(signal, market_price=100, all_prices={'BTCUSDT': 100})

    assert trade is not None
    assert trade.fill_price == 100.1
    assert trade.fee_usdt == 2.0
    assert paper.portfolio.avg_costs['BTCUSDT'] > trade.fill_price
