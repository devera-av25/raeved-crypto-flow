from datetime import datetime, timedelta, timezone

import pytest

from app.execution.freqtrade import FreqtradeJournal, FreqtradeOpportunity, FreqtradePairFrame, assess_frame
from app.execution.freqtrade.prospective_v2 import (
    FreqtradeProspectiveV2Research,
    V2_RESEARCH_VERSION,
    evaluate_v2_candidate,
)


def signal_time() -> datetime:
    return datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=10)


def opportunity(
    at: datetime,
    *,
    side: str = 'SHORT',
    signal_class: str = 'trend_continuation',
    strength: float = 80,
    rsi: float = 45,
    distance: float = 0.50,
    symbol: str = 'BTCUSDT',
    pair: str = 'BTC/USDT:USDT',
) -> FreqtradeOpportunity:
    return FreqtradeOpportunity(
        key=f'{pair}|{side}|{signal_class}|{at.isoformat()}',
        pair=pair,
        symbol=symbol,
        side=side,
        signal_class=signal_class,
        strategy='RaevedTechnicalObserver',
        timeframe='5m',
        candle_at=at,
        close_price=100.0,
        technical_strength=strength,
        indicators={
            'atr': 2.0,
            'rsi': rsi,
            'ema_distance_atr': distance,
            'ema_fast': 99.0,
            'ema_slow': 101.0,
            'ema_fast_slope_pct': -0.2,
            'macd': -2.0,
            'macdsignal': -1.0,
            'raeved_context_side_15m': 'SHORT',
            'raeved_context_side_1h': 'SHORT',
        },
        coordination_state='no_raeved_position',
        coordination_reason='none',
        execution_state_verified=True,
        eligible_external=True,
    )


class V2Client:
    configured = True

    def __init__(self, at: datetime):
        self.at = at
        self.later_high = 101.0
        self.later_low = 95.0
        self.later_close = 97.0

    async def pair_candles(self, pair, timeframe, *, limit=100):
        rows = [
            {
                'date': self.at.isoformat(),
                'open': 100.0,
                'high': 105.0,
                'low': 95.0,
                'close': 100.0,
            },
            {
                'date': (self.at + timedelta(minutes=5)).isoformat(),
                'open': 100.0,
                'high': self.later_high,
                'low': self.later_low,
                'close': self.later_close,
            },
        ]
        return FreqtradePairFrame(
            pair=pair,
            timeframe=timeframe,
            strategy='RaevedTechnicalObserver',
            columns=list(rows[0]),
            rows=rows,
        )


@pytest.mark.parametrize(
    ('kwargs', 'matched', 'reason'),
    [
        ({}, True, 'matched'),
        ({'rsi': 43.9}, False, 'rsi_outside_44_48'),
        ({'rsi': 48.1}, False, 'rsi_outside_44_48'),
        ({'distance': 0.581}, False, 'ema_distance_above_0_58_atr'),
        ({'side': 'LONG'}, False, 'side_not_short'),
        ({'signal_class': 'breakout'}, False, 'not_trend_continuation'),
    ],
)
def test_frozen_v2_rule(kwargs, matched, reason):
    candidate = opportunity(signal_time(), **kwargs)
    assert evaluate_v2_candidate(candidate) == (matched, reason)


def test_assessment_preserves_freqtrade_informative_context():
    at = signal_time()
    row = {
        'date': at.isoformat(),
        'close': 100.0,
        'enter_short': 1,
        'enter_long': 0,
        'raeved_signal_class': 'trend_continuation',
        'raeved_technical_strength': 80,
        'rsi': 45.0,
        'atr': 2.0,
        'ema_distance_atr': 0.5,
        'ema_fast_15m': 99.0,
        'ema_slow_15m': 101.0,
        'ema_fast_slope_pct_15m': -0.2,
        'rsi_15m': 44.0,
        'macd_15m': -2.0,
        'macdsignal_15m': -1.0,
        'raeved_context_side_15m': 'SHORT',
        'ema_fast_1h': 98.0,
        'ema_slow_1h': 102.0,
        'ema_fast_slope_pct_1h': -0.4,
        'rsi_1h': 42.0,
        'macd_1h': -3.0,
        'macdsignal_1h': -2.0,
        'raeved_context_side_1h': 'SHORT',
    }
    frame = FreqtradePairFrame(
        pair='BTC/USDT:USDT', timeframe='5m', strategy='RaevedTechnicalObserver', rows=[row]
    )

    assessed = assess_frame(frame)

    assert assessed.indicators['raeved_context_side_15m'] == 'SHORT'
    assert assessed.indicators['ema_fast_slope_pct_15m'] == -0.2
    assert assessed.indicators['raeved_context_side_1h'] == 'SHORT'
    assert assessed.indicators['rsi_1h'] == 42.0


@pytest.mark.asyncio
async def test_v2_capture_is_idempotent_and_does_not_mutate_v1_intent(tmp_path):
    at = signal_time()
    path = str(tmp_path / 'raeved.db')
    journal = FreqtradeJournal(path)
    opp = opportunity(at)
    await journal.upsert_opportunity(opp)
    intent = await journal.create_observed_intent(opp)
    research = FreqtradeProspectiveV2Research(
        V2Client(at), journal, path, universe_symbols=['BTCUSDT']
    )

    assert await research.capture([opp]) == 1
    assert await research.capture([opp]) == 0

    rows = await research.list_open()
    assert len(rows) == 1
    assert rows[0]['research_version'] == V2_RESEARCH_VERSION
    assert rows[0]['entry_price'] == 100.0
    assert rows[0]['stop_loss'] == 102.0
    assert rows[0]['target_price'] == 96.0

    current = next(row for row in await journal.list_intents() if row['id'] == intent['id'])
    assert current['state'] == 'observed'

    payload = await research.payload()
    assert payload['summary']['captured'] == 1
    assert payload['summary']['open'] == 1
    assert payload['by_underlying_mode'][0]['key'] == 'unresolved'


@pytest.mark.asyncio
async def test_v2_controlled_universe_excludes_other_pairs(tmp_path):
    at = signal_time()
    path = str(tmp_path / 'raeved.db')
    journal = FreqtradeJournal(path)
    opp = opportunity(at, symbol='ASTERUSDT', pair='ASTER/USDT:USDT')
    await journal.upsert_opportunity(opp)
    await journal.create_observed_intent(opp)
    research = FreqtradeProspectiveV2Research(
        V2Client(at), journal, path, universe_symbols=['BTCUSDT']
    )

    assert await research.capture([opp]) == 0
    assert await research.list_open() == []


@pytest.mark.asyncio
async def test_v2_target_scores_plus_two_r_from_post_signal_candle(tmp_path):
    at = signal_time()
    path = str(tmp_path / 'raeved.db')
    journal = FreqtradeJournal(path)
    opp = opportunity(at)
    await journal.upsert_opportunity(opp)
    intent = await journal.create_observed_intent(opp)
    client = V2Client(at)
    research = FreqtradeProspectiveV2Research(
        client, journal, path, universe_symbols=['BTCUSDT']
    )
    await research.capture([opp])

    await research.manage_open()

    payload = await research.payload()
    assert payload['summary']['closed'] == 1
    assert payload['summary']['scored'] == 1
    assert payload['summary']['win_rate'] == 1.0
    assert payload['summary']['expectancy_r'] == pytest.approx(2.0)
    # No loss yet: PF is deliberately null instead of non-standard JSON Infinity.
    assert payload['summary']['profit_factor_r'] is None
    assert payload['recent'][0]['exit_reason'] == 'V2_TP'
    assert payload['recent'][0]['realized_r'] == pytest.approx(2.0)

    current = next(row for row in await journal.list_intents() if row['id'] == intent['id'])
    assert current['state'] == 'observed'


@pytest.mark.asyncio
async def test_v2_same_later_candle_tp_and_sl_is_unscored(tmp_path):
    at = signal_time()
    path = str(tmp_path / 'raeved.db')
    journal = FreqtradeJournal(path)
    opp = opportunity(at)
    await journal.upsert_opportunity(opp)
    await journal.create_observed_intent(opp)
    client = V2Client(at)
    client.later_high = 103.0
    client.later_low = 95.0
    research = FreqtradeProspectiveV2Research(
        client, journal, path, universe_symbols=['BTCUSDT']
    )
    await research.capture([opp])

    await research.manage_open()

    payload = await research.payload()
    assert payload['summary']['closed'] == 1
    assert payload['summary']['scored'] == 0
    assert payload['summary']['excluded'] == 1
    assert payload['recent'][0]['exit_reason'] == 'V2_AMBIGUOUS_BOTH_TOUCHED_SAME_CANDLE'
    assert payload['recent'][0]['realized_r'] is None
