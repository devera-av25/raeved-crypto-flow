from datetime import datetime, timezone

from app.ai import build_signal_evidence, ground_analysis_assets, ground_trade_plan, normalize_score_dimensions
from app.models import AIAnalysis, Signal, SocialPost, TradePlanExtraction


def _post(text: str) -> SocialPost:
    return SocialPost(
        id='p1',
        username='source',
        text=text,
        created_at=datetime(2026, 8, 26, tzinfo=timezone.utc),
    )


def test_generic_crypto_post_cannot_hallucinate_btc_asset():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        direction='neutral',
        confidence=0.2,
        risk=0.5,
    )

    grounded = ground_analysis_assets(analysis, _post('Good morning crypto world 🌍'))

    assert grounded.assets == []


def test_plain_uppercase_altcoin_ticker_is_grounded():
    analysis = AIAnalysis(relevant=True, assets=['MOVE'], direction='bullish')

    grounded = ground_analysis_assets(analysis, _post('Buy MOVE and thank me later 🤝'))

    assert grounded.assets == ['MOVE']


def test_lowercase_ordinary_word_does_not_ground_altcoin_guess():
    analysis = AIAnalysis(relevant=True, assets=['MOVE'], direction='bullish')

    grounded = ground_analysis_assets(analysis, _post('This market could move higher later.'))

    assert grounded.assets == []


def test_pair_and_prefixed_tickers_are_grounded_and_normalized():
    analysis = AIAnalysis(
        relevant=True,
        assets=['$BMT', 'BMT/USDT', 'BMTUSDT', '#ZORA'],
        direction='bullish',
    )

    grounded = ground_analysis_assets(
        analysis,
        _post('#BMT/USDT LONG and $ZORA could continue higher'),
    )

    assert grounded.assets == ['BMT', 'ZORA']


def test_major_full_name_alias_is_grounded():
    analysis = AIAnalysis(relevant=True, assets=['BTC'], direction='bullish')

    grounded = ground_analysis_assets(analysis, _post('Bitcoin is holding above support.'))

    assert grounded.assets == ['BTC']


def test_model_full_name_is_canonicalized_to_ticker():
    analysis = AIAnalysis(relevant=True, assets=['BITCOIN'], direction='bullish')

    grounded = ground_analysis_assets(analysis, _post('#BITCOIN BULL RUN BEGINS.'))

    assert grounded.assets == ['BTC']


def test_side_price_shorthand_trade_plan_is_kept_when_grounded():
    post = _post('LONG BTC: 60400\nTP1: 61200\nTP2: 62000\nSL: 59500')
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_low=60400,
            entry_high=60400,
            entry_kind='side_price_shorthand',
            targets=[61200, 62000],
            stop_loss=59500,
        ),
    )

    analysis = ground_analysis_assets(analysis, post)
    grounded = ground_trade_plan(analysis, post)

    assert grounded.trade_plan.entry_low == 60400
    assert grounded.trade_plan.entry_high == 60400
    assert grounded.trade_plan.entry_kind == 'side_price_shorthand'
    assert grounded.trade_plan.targets == [61200, 62000]
    assert grounded.trade_plan.stop_loss == 59500


def test_multiline_ladder_entries_are_preserved_and_normalized_to_envelope():
    post = _post('''#QTIUM/USDT LONG
Entry Price:
1) 0.835400
2) 0.810000
TP1: 0.840197
TP2: 0.857649
SL: 0.782769''')
    analysis = AIAnalysis(
        relevant=True,
        assets=['QTIUM'],
        event_type='new_trade_setup',
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entries=[0.8354, 0.81],
            entry_low=0.81,
            entry_high=0.8354,
            entry_kind='entry_ladder',
            targets=[0.840197, 0.857649],
            stop_loss=0.782769,
        ),
    )

    analysis = ground_analysis_assets(analysis, post)
    grounded = ground_trade_plan(analysis, post)

    assert grounded.trade_plan.entries == [0.8354, 0.81]
    assert grounded.trade_plan.entry_low == 0.81
    assert grounded.trade_plan.entry_high == 0.8354
    assert grounded.trade_plan.entry_kind == 'entry_ladder'
    assert grounded.trade_plan.targets == [0.840197, 0.857649]
    assert grounded.trade_plan.stop_loss == 0.782769


def test_decimal_comma_entry_zone_targets_and_stop_are_grounded():
    post = _post('$ARIA setup big long it again now entry 0,0476-0,0482 sl 0,03878 tp 0,0525')
    analysis = AIAnalysis(
        relevant=True,
        assets=['ARIA'],
        event_type='new_trade_setup',
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_low=0.0476,
            entry_high=0.0482,
            entry_kind='entry_zone',
            targets=[0.0525],
            stop_loss=0.03878,
        ),
    )

    analysis = ground_analysis_assets(analysis, post)
    grounded = ground_trade_plan(analysis, post)

    assert grounded.trade_plan.entry_low == 0.0476
    assert grounded.trade_plan.entry_high == 0.0482
    assert grounded.trade_plan.entry_kind == 'entry_zone'
    assert grounded.trade_plan.targets == [0.0525]
    assert grounded.trade_plan.stop_loss == 0.03878


def test_decimal_comma_short_plan_is_grounded():
    post = _post('$TAC setup big short it again now entry 0,00437-0,00445 sl 0,00526 tp 0,0039')
    analysis = AIAnalysis(
        relevant=True,
        assets=['TAC'],
        event_type='new_trade_setup',
        direction='bearish',
        trade_plan=TradePlanExtraction(
            entry_low=0.00437,
            entry_high=0.00445,
            entry_kind='entry_zone',
            targets=[0.0039],
            stop_loss=0.00526,
        ),
    )

    analysis = ground_analysis_assets(analysis, post)
    grounded = ground_trade_plan(analysis, post)

    assert grounded.trade_plan.entry_low == 0.00437
    assert grounded.trade_plan.entry_high == 0.00445
    assert grounded.trade_plan.targets == [0.0039]
    assert grounded.trade_plan.stop_loss == 0.00526


def test_market_now_trade_plan_is_kept_without_inventing_numeric_entry():
    post = _post('LONG BTC NOW!')
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        direction='bullish',
        trade_plan=TradePlanExtraction(entry_kind='market_now'),
    )

    analysis = ground_analysis_assets(analysis, post)
    grounded = ground_trade_plan(analysis, post)

    assert grounded.trade_plan.entry_kind == 'market_now'
    assert grounded.trade_plan.entry_low is None
    assert grounded.trade_plan.entry_high is None


def test_market_now_marker_is_dropped_when_literal_post_does_not_support_it():
    post = _post('BTC looks constructive over the next few weeks')
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        direction='bullish',
        trade_plan=TradePlanExtraction(entry_kind='market_now'),
    )

    analysis = ground_analysis_assets(analysis, post)
    grounded = ground_trade_plan(analysis, post)

    assert grounded.trade_plan.entry_kind == 'none'


def test_trade_plan_drops_hallucinated_price_not_present_in_post():
    post = _post('LONG BTC: 60400')
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_low=60000,
            entry_high=60000,
            entry_kind='side_price_shorthand',
            targets=[65000],
            stop_loss=58000,
        ),
    )

    analysis = ground_analysis_assets(analysis, post)
    grounded = ground_trade_plan(analysis, post)

    assert grounded.trade_plan.entry_low is None
    assert grounded.trade_plan.entry_high is None
    assert grounded.trade_plan.targets == []
    assert grounded.trade_plan.stop_loss is None


def test_trade_plan_drops_numbers_that_are_not_labeled_as_targets_or_stop():
    post = _post('LONG BTC: 60400\nPrevious resistance: 65000\nInvalid below 58000')
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_low=60400,
            entry_high=60400,
            entry_kind='side_price_shorthand',
            targets=[65000],
            stop_loss=58000,
        ),
    )

    grounded = ground_trade_plan(ground_analysis_assets(analysis, post), post)

    assert grounded.trade_plan.entry_low == 60400
    assert grounded.trade_plan.targets == []
    assert grounded.trade_plan.stop_loss is None


def test_signal_evidence_keeps_literal_asset_direction_and_plan_provenance():
    post = _post('LONG BTC\nEntry: 60000\nTP: 62000\nSL: 59000')
    signal = Signal(
        post_id=post.id,
        username=post.username,
        symbol='BTCUSDT',
        side='LONG',
        score=90,
        reason='trade_signal: bullish',
        analysis=AIAnalysis(relevant=True, assets=['BTC'], direction='bullish'),
    )

    evidence = build_signal_evidence(post, signal)

    assert evidence.asset[0].text == 'BTC'
    assert evidence.direction[0].text == 'LONG'
    assert 'Entry: 60000' in evidence.plan[0].text


def test_trade_plan_keeps_source_leverage_only_when_literal():
    post = _post('#AIO/USDT LONG\nEntry: 0.4640\nCross 25x-50x')
    analysis = AIAnalysis(
        relevant=True,
        assets=['AIO'],
        direction='bullish',
        trade_plan=TradePlanExtraction(
            entry_low=0.4640,
            entry_high=0.4640,
            entry_kind='explicit_entry',
            source_leverage_min=25,
            source_leverage_max=50,
            margin_mode='cross',
        ),
    )

    analysis = ground_analysis_assets(analysis, post)
    grounded = ground_trade_plan(analysis, post)

    assert grounded.trade_plan.source_leverage_min == 25
    assert grounded.trade_plan.source_leverage_max == 50
    assert grounded.trade_plan.margin_mode == 'cross'


def test_all_zero_placeholder_score_dimensions_are_made_conservative():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='bullish',
        impact=0,
        confidence=0,
        urgency=0,
        risk=0,
        requires_verification=False,
    )

    normalized = normalize_score_dimensions(analysis)

    assert normalized.risk == 1
    assert normalized.requires_verification is True


def test_meaningful_score_dimensions_are_preserved():
    analysis = AIAnalysis(
        relevant=True,
        assets=['BTC'],
        event_type='new_trade_setup',
        direction='bullish',
        impact=0.8,
        confidence=0.9,
        urgency=0.7,
        risk=0.3,
    )

    normalized = normalize_score_dimensions(analysis)

    assert normalized.impact == 0.8
    assert normalized.confidence == 0.9
    assert normalized.urgency == 0.7
    assert normalized.risk == 0.3
