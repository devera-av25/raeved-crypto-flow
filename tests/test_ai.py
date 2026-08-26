from datetime import datetime, timezone

from app.ai import ground_analysis_assets
from app.models import AIAnalysis, SocialPost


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
