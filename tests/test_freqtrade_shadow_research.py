from datetime import datetime, timedelta, timezone

import pytest

from app.execution.freqtrade import (
    FreqtradeDryRunExecutor,
    FreqtradeJournal,
    FreqtradeOpenTrade,
    FreqtradeOpportunity,
    FreqtradePairFrame,
)


class ShadowClient:
    configured = True

    def __init__(self, signal_candle: datetime):
        self.signal_candle = signal_candle
        self.frame_candle = signal_candle
        self.high = 101.0
        self.low = 99.0
        self.close = 100.0
        self.enter_calls = 0
        self.exit_calls = 0
        self.open = [
            FreqtradeOpenTrade(
                trade_id='existing-1',
                pair='BTC/USDT:USDT',
                side='LONG',
                enter_tag='raeved-intent:existing',
                open_rate=98.0,
                current_rate=100.0,
                stake_amount=100.0,
                leverage=1.0,
                open_date=signal_candle - timedelta(minutes=10),
            )
        ]

    async def show_config(self):
        return {
            'dry_run': True,
            'force_entry_enable': True,
            'trading_mode': 'futures',
            'margin_mode': 'isolated',
            'exchange': 'binance',
            'max_open_trades': 20,
        }

    async def status(self):
        return list(self.open)

    async def pair_candles(self, pair, timeframe, *, limit=2):
        row = {
            'date': self.frame_candle.isoformat(),
            'open': 100.0,
            'high': self.high,
            'low': self.low,
            'close': self.close,
            'atr': 2.0,
            'enter_long': 1,
            'enter_short': 0,
            'raeved_signal_class': 'breakout',
            'raeved_technical_strength': 90,
            'rsi': 61,
            'macd': 2,
            'macdsignal': 1,
            'ema_fast': 99,
            'ema_slow': 97,
        }
        return FreqtradePairFrame(
            pair=pair,
            timeframe=timeframe,
            strategy='RaevedTechnicalObserver',
            columns=list(row),
            rows=[row],
        )

    async def force_enter_dryrun(self, **kwargs):
        self.enter_calls += 1
        raise AssertionError('occupied-pair shadow research must not call /forceenter')

    async def force_exit_dryrun(self, **kwargs):
        self.exit_calls += 1
        raise AssertionError('shadow research must not call /forceexit')

    async def trade(self, trade_id):
        return next((row for row in self.open if str(row.trade_id) == str(trade_id)), None)


def recent_signal_candle() -> datetime:
    return datetime.now(timezone.utc) - timedelta(minutes=1)


def opportunity(signal_candle: datetime) -> FreqtradeOpportunity:
    return FreqtradeOpportunity(
        key=f'BTC/USDT:USDT|LONG|breakout|{signal_candle.isoformat()}',
        pair='BTC/USDT:USDT',
        symbol='BTCUSDT',
        side='LONG',
        signal_class='breakout',
        strategy='RaevedTechnicalObserver',
        timeframe='5m',
        candle_at=signal_candle,
        close_price=100.0,
        technical_strength=90,
        indicators={'atr': 2.0, 'rsi': 61, 'macd': 2, 'macdsignal': 1},
        coordination_state='no_raeved_position',
        coordination_reason='none',
        execution_collision=True,
        execution_collision_trade_id='existing-1',
        execution_collision_side='LONG',
        execution_collision_reason=(
            'Freqtrade already has open trade existing-1 on BTC/USDT:USDT; '
            'standard dry/live execution cannot open another independent trade for the same pair.'
        ),
        execution_state_verified=True,
        eligible_external=False,
    )


async def seed(journal: FreqtradeJournal, opp: FreqtradeOpportunity):
    await journal.upsert_opportunity(opp)
    return await journal.create_observed_intent(opp)


@pytest.mark.asyncio
async def test_occupied_pair_is_shadowed_immediately_and_never_replayed_natively(tmp_path):
    signal_candle = recent_signal_candle()
    path = str(tmp_path / 'raeved.db')
    client = ShadowClient(signal_candle)
    journal = FreqtradeJournal(path)
    opp = opportunity(signal_candle)
    intent = await seed(journal, opp)
    executor = FreqtradeDryRunExecutor(client, journal, path, enabled=True)

    await executor.tick([opp])

    current = next(row for row in await journal.list_intents() if row['id'] == intent['id'])
    shadow = next(
        row for row in executor.latest_executions
        if row['intent_id'] == intent['id'] and row.get('execution_mode') == 'shadow'
    )
    assert current['state'] == 'shadow_open'
    assert client.enter_calls == 0
    assert shadow['fill_price'] == 100.0
    assert shadow['stop_loss'] == 98.0
    assert shadow['targets'] == [104.0]
    assert shadow['signal_class'] == 'breakout'
    assert 'already has open trade' in shadow['native_block_reason']

    # The native pair becomes free later, but this old signal must remain the
    # already-frozen shadow observation rather than becoming a delayed entry.
    client.open = []
    client.frame_candle = datetime.now(timezone.utc) + timedelta(minutes=5)
    await executor.tick([opp])
    assert client.enter_calls == 0
    current = next(row for row in await journal.list_intents() if row['id'] == intent['id'])
    assert current['state'] == 'shadow_open'


@pytest.mark.asyncio
async def test_shadow_tp_closes_and_scores_separately_from_native(tmp_path):
    signal_candle = recent_signal_candle()
    path = str(tmp_path / 'raeved.db')
    client = ShadowClient(signal_candle)
    journal = FreqtradeJournal(path)
    opp = opportunity(signal_candle)
    intent = await seed(journal, opp)
    executor = FreqtradeDryRunExecutor(client, journal, path, enabled=True)
    await executor.tick([opp])

    client.frame_candle = datetime.now(timezone.utc) + timedelta(minutes=5)
    client.low = 99.5
    client.high = 104.2
    client.close = 103.8
    await executor.tick([])

    current = next(row for row in await journal.list_intents() if row['id'] == intent['id'])
    shadow = next(
        row for row in executor.latest_executions
        if row['intent_id'] == intent['id'] and row.get('execution_mode') == 'shadow'
    )
    research = executor.latest_research
    assert current['state'] == 'shadow_closed'
    assert shadow['status'] == 'closed'
    assert shadow['exit_reason'] == 'SHADOW_TP'
    assert shadow['realized_r'] == pytest.approx(2.0)
    assert research['freqtrade']['scored'] == 1
    assert research['freqtrade_native']['scored'] == 0
    assert research['freqtrade_shadow']['scored'] == 1
    assert research['freqtrade_by_execution_mode'][0]['key'] == 'shadow'
    assert client.enter_calls == 0
    assert client.exit_calls == 0


@pytest.mark.asyncio
async def test_shadow_same_candle_tp_and_sl_is_closed_but_unscored(tmp_path):
    signal_candle = recent_signal_candle()
    path = str(tmp_path / 'raeved.db')
    client = ShadowClient(signal_candle)
    journal = FreqtradeJournal(path)
    opp = opportunity(signal_candle)
    intent = await seed(journal, opp)
    executor = FreqtradeDryRunExecutor(client, journal, path, enabled=True)
    await executor.tick([opp])

    client.frame_candle = datetime.now(timezone.utc) + timedelta(minutes=5)
    client.low = 97.5
    client.high = 104.5
    client.close = 101.0
    await executor.tick([])

    current = next(row for row in await journal.list_intents() if row['id'] == intent['id'])
    shadow = next(
        row for row in executor.latest_executions
        if row['intent_id'] == intent['id'] and row.get('execution_mode') == 'shadow'
    )
    assert current['state'] == 'shadow_closed'
    assert shadow['status'] == 'closed'
    assert shadow['exit_reason'] == 'SHADOW_AMBIGUOUS_BOTH_TOUCHED_SAME_CANDLE'
    assert shadow['realized_r'] is None
    assert executor.latest_research['freqtrade_shadow']['closed'] == 1
    assert executor.latest_research['freqtrade_shadow']['scored'] == 0


@pytest.mark.asyncio
async def test_shadow_ignores_high_low_from_candle_that_started_before_entry(tmp_path):
    signal_candle = recent_signal_candle()
    path = str(tmp_path / 'raeved.db')
    client = ShadowClient(signal_candle)
    journal = FreqtradeJournal(path)
    opp = opportunity(signal_candle)
    intent = await seed(journal, opp)
    executor = FreqtradeDryRunExecutor(client, journal, path, enabled=True)
    await executor.tick([opp])

    # This candle started before the shadow was actually opened. Its high says TP
    # was touched, but that high could have occurred pre-entry and must be ignored.
    client.frame_candle = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    client.low = 99.5
    client.high = 104.5
    client.close = 103.8
    await executor.tick([])
    current = next(row for row in await journal.list_intents() if row['id'] == intent['id'])
    assert current['state'] == 'shadow_open'

    # A candle which starts after entry may use its complete extrema safely.
    client.frame_candle = datetime.now(timezone.utc) + timedelta(minutes=5)
    await executor.tick([])
    current = next(row for row in await journal.list_intents() if row['id'] == intent['id'])
    assert current['state'] == 'shadow_closed'
