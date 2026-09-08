from datetime import datetime, timezone

from app.ai import ground_analysis_assets, ground_trade_plan, infer_direction_from_trade_plan
from app.models import AIAnalysis, SocialPost, TradePlanExtraction


def _post(text: str) -> SocialPost:
    return SocialPost(
        id='p1',
        username='source',
        text=text,
        created_at=datetime(2026, 9, 4, tzinfo=timezone.utc),
    )


def test_hallucinated_asset_is_removed():
    analysis = AIAnalysis(relevant=True, assets=['BTC'], direction='neutral')
    grounded = ground_analysis_assets(analysis, _post('Good morning crypto world'))
    assert grounded.assets == []


def test_exact_entry_target_and_stop_are_grounded():
    post = _post('LONG BTC: 60400\nTP1: 61200\nTP2: 62000\nSL: 59500')
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_low=60400,
            entry_high=60400,
            entry_kind='side_price_shorthand',
            targets=[61200, 62000],
            stop_loss=59500,
        ),
    )
    grounded = ground_trade_plan(ground_analysis_assets(analysis, post), post)
    assert grounded.trade_plan.entry_low == 60400
    assert grounded.trade_plan.targets == [61200, 62000]
    assert grounded.trade_plan.stop_loss == 59500


def test_market_now_is_grounded_without_numeric_entry():
    post = _post('LONG BTC NOW!')
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='bullish',
        trade_plan=TradePlanExtraction(entry_kind='market_now'),
    )
    grounded = ground_trade_plan(ground_analysis_assets(analysis, post), post)
    assert grounded.trade_plan.entry_kind == 'market_now'
    assert grounded.trade_plan.entry_low is None
    assert grounded.trade_plan.entry_high is None


def test_same_threads_post_image_evidence_can_ground_entry_zone():
    post = _post('''ETH setup below
[IMAGE EVIDENCE FROM THIS THREADS POST]
VISIBLE TEXT: ETH SHORT Entry Zone 4420-4450 TP 4250 SL 4510
ASSETS: ETH
DIRECTION: bearish
ENTRY KIND: entry_zone
ENTRY LOW: 4420
ENTRY HIGH: 4450
TARGETS: [4250]
STOP: 4510''')
    analysis = AIAnalysis(
        relevant=True,
        assets=['ETH'],
        event_type='new_trade_setup',
        direction='bearish',
        trade_plan=TradePlanExtraction(
            entry_low=4420,
            entry_high=4450,
            entry_kind='entry_zone',
            targets=[4250],
            stop_loss=4510,
        ),
    )
    grounded = ground_trade_plan(ground_analysis_assets(analysis, post), post)
    assert grounded.assets == ['ETH']
    assert grounded.trade_plan.entry_kind == 'entry_zone'
    assert grounded.trade_plan.entry_low == 4420
    assert grounded.trade_plan.entry_high == 4450
    assert grounded.trade_plan.targets == [4250]
    assert grounded.trade_plan.stop_loss == 4510


def test_complete_price_geometry_can_infer_short_direction():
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


def test_hybrid_immediate_numeric_entry_is_grounded():
    post = _post('📈Long #MUBARAK\n⚡️Entry: now - 0.0297\n❌SL: 0.02864\n💵TP : 0.0321 - 0.0338 - 0.035511')
    analysis = AIAnalysis(
        relevant=True,
        assets=['MUBARAK'],
        event_type='new_trade_setup',
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_low=0.0297,
            entry_high=0.0297,
            entry_kind='explicit_entry',
            targets=[0.0321, 0.0338, 0.035511],
            stop_loss=0.02864,
        ),
    )
    grounded = ground_trade_plan(ground_analysis_assets(analysis, post), post)
    assert grounded.assets == ['MUBARAK']
    assert grounded.trade_plan.entry_low == 0.0297
    assert grounded.trade_plan.entry_high == 0.0297
    assert grounded.trade_plan.entry_kind == 'explicit_entry'
    assert grounded.trade_plan.targets == [0.0321, 0.0338, 0.035511]
    assert grounded.trade_plan.stop_loss == 0.02864


def test_hybrid_immediate_numeric_entry_recovers_when_llm_omitted_entry():
    post = _post('📈Long #MUBARAK\n⚡️Entry: now - 0.0297\n❌SL: 0.02864\n💵TP : 0.0321 - 0.0338 - 0.035511')
    # Simulate LLM returning market_now or none with null entry values due to the word "now"
    analysis = AIAnalysis(
        relevant=True,
        assets=['MUBARAK'],
        event_type='new_trade_setup',
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_kind='market_now',
            targets=[0.0321, 0.0338, 0.035511],
            stop_loss=0.02864,
        ),
    )
    grounded = ground_trade_plan(ground_analysis_assets(analysis, post), post)
    assert grounded.trade_plan.entry_low == 0.0297
    assert grounded.trade_plan.entry_high == 0.0297
    assert grounded.trade_plan.entry_kind == 'explicit_entry'


def test_multiline_market_now_is_grounded():
    post = _post('LONG BTC\nEntry: now\nTP: 100000\nSL: 90000')
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_kind='market_now',
            targets=[100000],
            stop_loss=90000,
        ),
    )
    grounded = ground_trade_plan(ground_analysis_assets(analysis, post), post)
    assert grounded.trade_plan.entry_kind == 'market_now'
    assert grounded.trade_plan.entry_low is None

