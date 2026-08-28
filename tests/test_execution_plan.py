from datetime import datetime, timezone

from app.derived_plan import derive_raeved_plan
from app.execution_plan import build_execution_plan
from app.models import AIAnalysis
from app.paper import FuturesPaperExecutor, SignalEngine


def _derived(side='LONG'):
    return derive_raeved_plan(
        side=side,
        baseline_price=100,
        baseline_at=datetime(2026, 8, 27, tzinfo=timezone.utc),
        bars=[],
        entry_low=None,
        entry_high=None,
        entry_kind='none',
        targets=[],
        stop_loss=None,
        minimum_stop_pct=0.02,
    )


def test_fully_derived_plan_reanchors_tp_and_sl_to_actual_fill():
    reference = _derived('LONG')
    assert reference is not None
    assert reference.entry_price == 100
    assert reference.risk_distance == 2

    plan = build_execution_plan(reference, side='LONG', fill_price=101, minimum_rr=1)

    assert plan is not None and plan.valid is True
    assert plan.entry_price == 101
    assert plan.stop_loss == 99
    assert plan.targets == [103, 105, 107]
    assert plan.stop_origin == 'derived_reanchored_to_fill'
    assert plan.targets_origin == 'adaptive_reanchored_to_fill'
    assert plan.first_target_rr == 1
    assert plan.weighted_target_rr == 2


def test_source_tp_and_sl_remain_absolute_for_legacy_source_plan():
    reference = derive_raeved_plan(
        side='LONG',
        baseline_price=75_000,
        baseline_at=datetime(2026, 8, 27, tzinfo=timezone.utc),
        bars=[],
        entry_low=75_000,
        entry_high=75_000,
        entry_kind='explicit_entry',
        targets=[78_000],
        stop_loss=73_000,
    )
    plan = build_execution_plan(reference, side='LONG', fill_price=74_500, minimum_rr=1)

    assert plan is not None and plan.valid is True
    assert plan.stop_loss == 73_000
    assert plan.targets == [78_000]
    assert plan.stop_origin == 'source'
    assert plan.targets_origin == 'source'
    assert round(plan.first_target_rr, 4) == round(3500 / 1500, 4)
    assert plan.weighted_target_rr == plan.first_target_rr


def test_source_stop_plus_missing_targets_derives_targets_from_actual_fill_risk():
    reference = derive_raeved_plan(
        side='LONG',
        baseline_price=75_000,
        baseline_at=datetime(2026, 8, 27, tzinfo=timezone.utc),
        bars=[],
        entry_low=75_000,
        entry_high=75_000,
        entry_kind='explicit_entry',
        targets=[],
        stop_loss=73_000,
    )
    plan = build_execution_plan(reference, side='LONG', fill_price=74_500, minimum_rr=1)

    assert plan is not None and plan.valid is True
    assert plan.stop_loss == 73_000
    assert plan.targets == [76_000, 77_500, 79_000]
    assert plan.targets_origin == 'adaptive_reanchored_to_fill'
    assert plan.weighted_target_rr == 2


def test_worse_fill_blocks_single_target_source_plan_when_rr_is_too_low():
    reference = derive_raeved_plan(
        side='LONG',
        baseline_price=75_000,
        baseline_at=datetime(2026, 8, 27, tzinfo=timezone.utc),
        bars=[],
        entry_low=75_000,
        entry_high=75_000,
        entry_kind='explicit_entry',
        targets=[78_000],
        stop_loss=73_000,
    )
    plan = build_execution_plan(reference, side='LONG', fill_price=76_500, minimum_rr=1)

    assert plan is not None
    assert plan.valid is False
    assert plan.weighted_target_rr < 1


def test_multi_target_plan_can_pass_weighted_rr_even_when_tp1_is_below_one_r():
    reference = derive_raeved_plan(
        side='SHORT',
        baseline_price=19.475,
        baseline_at=datetime(2026, 8, 27, tzinfo=timezone.utc),
        bars=[],
        entry_low=19.45,
        entry_high=19.50,
        entry_kind='entry_zone',
        targets=[19.30, 19.22, 19.10],
        stop_loss=19.68,
    )
    plan = build_execution_plan(reference, side='SHORT', fill_price=19.46, minimum_rr=1)

    assert plan is not None
    assert plan.first_target_rr < 1
    assert plan.weighted_target_rr > 1
    assert plan.valid is True


def test_fill_at_or_beyond_first_source_target_is_invalid():
    reference = derive_raeved_plan(
        side='LONG',
        baseline_price=100,
        baseline_at=datetime(2026, 8, 27, tzinfo=timezone.utc),
        bars=[],
        entry_low=100,
        entry_high=100,
        entry_kind='explicit_entry',
        targets=[105, 110],
        stop_loss=95,
    )
    plan = build_execution_plan(reference, side='LONG', fill_price=105.1, minimum_rr=0)

    assert plan is not None
    assert plan.valid is False
    assert 'first source-authored target' in plan.reason


def test_open_lot_scales_out_at_targets_then_stop_closes_remainder():
    engine = SignalEngine(min_score=0)
    signal = engine.build(
        'post-1',
        'source_a',
        AIAnalysis(
            relevant=True,
            assets=['BTC'],
            event_type='directional_call',
            direction='bullish',
            confidence=1,
            impact=1,
            urgency=1,
            risk=0,
        ),
    )[0]
    paper = FuturesPaperExecutor(
        starting_cash=10_000,
        max_position_pct=.30,
        max_asset_exposure_pct=.50,
        fee_rate=0,
        slippage_rate=0,
    )
    reference = _derived('LONG')
    plan = build_execution_plan(reference, side='LONG', fill_price=100, minimum_rr=1)

    trade = paper.simulate(signal, 100, {'BTCUSDT': 100}, execution_plan=plan)
    assert trade is not None
    original_qty = trade.quantity

    first = paper.manage_exit_triggers({'BTCUSDT': 102.1})
    assert len(first) == 1
    assert first[0].trigger_type == 'TP'
    assert first[0].trigger_index == 1
    assert round(first[0].quantity, 10) == round(original_qty / 3, 10)
    assert round(abs(paper.portfolio.positions['BTCUSDT']), 10) == round(original_qty * 2 / 3, 10)
    assert paper.portfolio.open_lots['BTCUSDT'][0]['targets_hit'] == 1

    stopped = paper.manage_exit_triggers({'BTCUSDT': 97.5})
    assert len(stopped) == 1
    assert stopped[0].trigger_type == 'SL'
    assert 'BTCUSDT' not in paper.portfolio.positions
    assert 'BTCUSDT' not in paper.portfolio.open_lots


def test_long_and_short_same_symbol_keep_independent_tp_sl_lifecycles():
    engine = SignalEngine(min_score=0)
    long_signal = engine.build(
        'aria-long',
        'long_source',
        AIAnalysis(relevant=True, assets=['ARIA'], direction='bullish', confidence=1, impact=1, urgency=1, risk=0),
    )[0]
    short_signal = engine.build(
        'aria-short',
        'short_source',
        AIAnalysis(relevant=True, assets=['ARIA'], direction='bearish', confidence=1, impact=1, urgency=1, risk=0),
    )[0]
    paper = FuturesPaperExecutor(
        starting_cash=10_000,
        max_position_pct=.20,
        max_asset_exposure_pct=.80,
        fee_rate=0,
        slippage_rate=0,
    )

    long_plan = build_execution_plan(_derived('LONG'), side='LONG', fill_price=100, minimum_rr=1)
    short_plan = build_execution_plan(_derived('SHORT'), side='SHORT', fill_price=100, minimum_rr=1)
    long_trade = paper.simulate(long_signal, 100, {'ARIAUSDT': 100}, execution_plan=long_plan)
    short_trade = paper.simulate(short_signal, 100, {'ARIAUSDT': 100}, execution_plan=short_plan)

    assert long_trade is not None and short_trade is not None
    assert len(paper.portfolio.open_lots['ARIAUSDT']) == 2
    assert {lot['side'] for lot in paper.portfolio.open_lots['ARIAUSDT']} == {'LONG', 'SHORT'}

    exits = paper.manage_exit_triggers({'ARIAUSDT': 102.1})
    by_trade = {event.parent_trade_id: event for event in exits}
    assert by_trade[long_trade.id].trigger_type == 'TP'
    assert by_trade[long_trade.id].trigger_index == 1
    assert by_trade[short_trade.id].trigger_type == 'SL'

    remaining = paper.portfolio.open_lots['ARIAUSDT']
    assert len(remaining) == 1
    assert remaining[0]['trade_id'] == long_trade.id
    assert remaining[0]['side'] == 'LONG'
    assert remaining[0]['targets_hit'] == 1


def test_leveraged_lot_is_closed_when_simplified_liquidation_level_is_crossed():
    engine = SignalEngine(min_score=0)
    signal = engine.build(
        'liq-long', 'source',
        AIAnalysis(relevant=True, assets=['BTC'], direction='bullish', confidence=1, impact=1, urgency=1, risk=0),
    )[0]
    paper = FuturesPaperExecutor(
        starting_cash=10_000,
        max_position_pct=.10,
        max_asset_exposure_pct=.50,
        fee_rate=0,
        slippage_rate=0,
        leverage=10,
        maintenance_margin_rate=.005,
    )
    plan = build_execution_plan(_derived('LONG'), side='LONG', fill_price=100, minimum_rr=1)
    trade = paper.simulate(signal, 100, {'BTCUSDT': 100}, execution_plan=plan)

    assert trade is not None
    assert paper.portfolio.open_lots['BTCUSDT'][0]['liquidation_price'] == 90.5
    exits = paper.manage_exit_triggers({'BTCUSDT': 90.4})

    assert len(exits) == 1
    assert exits[0].trigger_type == 'LIQ'
    assert 'BTCUSDT' not in paper.portfolio.open_lots
