from app.ai import (
    infer_direction_from_trade_plan,
    is_current_signal_candidate,
    should_cancel_prior_signal,
)
from app.models import AIAnalysis, TradePlanExtraction


def test_explicit_current_directional_call_is_allowed_into_signal_analytics():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='directional_call',
        direction='bearish',
        confidence=0.95,
        impact=0.9,
        urgency=0.8,
        risk=0.1,
    )

    assert is_current_signal_candidate(analysis) is True


def test_performance_promo_is_not_a_signal_even_with_named_assets():
    analysis = AIAnalysis(
        relevant=True,
        assets=['ARIA', 'BMT', 'TLM'],
        event_type='performance_promo',
        direction='bullish',
        confidence=0.95,
    )

    assert is_current_signal_candidate(analysis) is False


def test_question_is_not_a_signal():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='question',
        direction='neutral',
        confidence=0.95,
    )

    assert is_current_signal_candidate(analysis) is False


def test_prior_signal_reference_is_not_a_duplicate_signal():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='prior_signal_reference',
        direction='bullish',
        confidence=0.95,
    )

    assert is_current_signal_candidate(analysis) is False
    assert should_cancel_prior_signal(analysis) is False


def test_position_closed_cancels_prior_candidate_but_is_not_new_signal():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='position_closed',
        direction='bullish',
        confidence=0.99,
    )

    assert is_current_signal_candidate(analysis) is False
    assert should_cancel_prior_signal(analysis) is True


def test_market_analysis_is_research_context_not_signal_table_content():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='market_analysis',
        direction='bullish',
        confidence=0.9,
    )

    assert is_current_signal_candidate(analysis) is False


def test_short_direction_can_be_inferred_from_grounded_entry_tp_sl_geometry():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='neutral',
        requires_verification=True,
        trade_plan=TradePlanExtraction(
            entry_low=75000,
            entry_high=75000,
            entry_kind='explicit_entry',
            targets=[67000],
            stop_loss=79000,
        ),
    )

    inferred = infer_direction_from_trade_plan(analysis)

    assert inferred.direction == 'bearish'
    assert inferred.requires_verification is False
    assert is_current_signal_candidate(inferred) is True


def test_long_direction_can_be_inferred_from_grounded_entry_tp_sl_geometry():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='neutral',
        requires_verification=True,
        trade_plan=TradePlanExtraction(
            entry_low=75000,
            entry_high=75000,
            entry_kind='explicit_entry',
            targets=[79000, 81000],
            stop_loss=72000,
        ),
    )

    inferred = infer_direction_from_trade_plan(analysis)

    assert inferred.direction == 'bullish'
    assert inferred.requires_verification is False


def test_entry_only_signal_is_kept_as_signal_like_but_direction_is_not_invented():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='neutral',
        requires_verification=True,
        trade_plan=TradePlanExtraction(
            entry_low=75000,
            entry_high=75000,
            entry_kind='explicit_entry',
        ),
    )

    inferred = infer_direction_from_trade_plan(analysis)

    assert inferred.direction == 'neutral'
    assert inferred.requires_verification is True
    assert is_current_signal_candidate(inferred) is True
