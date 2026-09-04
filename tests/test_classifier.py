from app.classifier import classify_signal
from app.models import TradePlanExtraction


def test_class_a_exact_complete_signal():
    plan = TradePlanExtraction(
        entry_low=100,
        entry_high=100,
        entry_kind='explicit_entry',
        targets=[110],
        stop_loss=95,
    )
    assert classify_signal(plan) == 'A'


def test_class_a_discrete_ladder_is_not_treated_as_range():
    plan = TradePlanExtraction(
        entries=[100, 98],
        entry_low=98,
        entry_high=100,
        entry_kind='entry_ladder',
        targets=[110],
        stop_loss=94,
    )
    assert classify_signal(plan) == 'A'


def test_class_b_continuous_entry_zone():
    plan = TradePlanExtraction(
        entry_low=98,
        entry_high=100,
        entry_kind='entry_zone',
        targets=[110],
        stop_loss=94,
    )
    assert classify_signal(plan) == 'B'


def test_class_c_exactly_one_component_missing():
    plan = TradePlanExtraction(
        entry_low=100,
        entry_high=100,
        entry_kind='explicit_entry',
        targets=[110],
    )
    assert classify_signal(plan) == 'C'


def test_class_d_two_or_more_components_missing():
    plan = TradePlanExtraction(targets=[110])
    assert classify_signal(plan) == 'D'


def test_class_e_market_now_without_numeric_plan_values():
    plan = TradePlanExtraction(entry_kind='market_now')
    assert classify_signal(plan) == 'E'


def test_market_now_with_tp_and_sl_is_class_c_not_e():
    plan = TradePlanExtraction(entry_kind='market_now', targets=[110], stop_loss=95)
    assert classify_signal(plan) == 'C'
