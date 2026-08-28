import os
from datetime import datetime

import numpy as np
import talib.abstract as ta
from pandas import DataFrame

from freqtrade.strategy import IStrategy


class RaevedTechnicalObserver(IStrategy):
    """Baseline technical opportunity generator for Raeved cross-validation.

    This is intentionally an observable, explainable baseline rather than a
    claim of optimized alpha. It emits normal Freqtrade enter_long/enter_short
    columns plus technical features Raeved reads through /pair_candles.

    By default confirm_trade_entry() rejects every order. This lets a running
    Freqtrade bot continuously analyze candles and expose technical opportunities
    without opening even dry-run positions. Set RAEVED_FREQTRADE_OBSERVATION_ONLY
    to false only when intentionally promoting to the next dry-run phase.
    """

    INTERFACE_VERSION = 3
    can_short = True
    timeframe = '5m'
    process_only_new_candles = True
    startup_candle_count = 100

    minimal_roi = {'0': 10.0}
    stoploss = -0.10
    use_exit_signal = False

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe['ema_fast'] = ta.EMA(dataframe, timeperiod=20)
        dataframe['ema_slow'] = ta.EMA(dataframe, timeperiod=50)
        dataframe['rsi'] = ta.RSI(dataframe, timeperiod=14)
        dataframe['atr'] = ta.ATR(dataframe, timeperiod=14)

        macd = ta.MACD(dataframe, fastperiod=12, slowperiod=26, signalperiod=9)
        dataframe['macd'] = macd['macd']
        dataframe['macdsignal'] = macd['macdsignal']

        dataframe['volume_mean_20'] = dataframe['volume'].rolling(20).mean()
        dataframe['breakout_high_20'] = dataframe['high'].rolling(20).max().shift(1)
        dataframe['breakout_low_20'] = dataframe['low'].rolling(20).min().shift(1)

        long_strength = (
            (dataframe['ema_fast'] > dataframe['ema_slow']).astype(int) * 25
            + (dataframe['macd'] > dataframe['macdsignal']).astype(int) * 25
            + (dataframe['rsi'] >= 55).astype(int) * 20
            + (dataframe['close'] > dataframe['ema_fast']).astype(int) * 15
            + (dataframe['volume'] > dataframe['volume_mean_20']).astype(int) * 15
        )
        short_strength = (
            (dataframe['ema_fast'] < dataframe['ema_slow']).astype(int) * 25
            + (dataframe['macd'] < dataframe['macdsignal']).astype(int) * 25
            + (dataframe['rsi'] <= 45).astype(int) * 20
            + (dataframe['close'] < dataframe['ema_fast']).astype(int) * 15
            + (dataframe['volume'] > dataframe['volume_mean_20']).astype(int) * 15
        )

        dataframe['raeved_long_strength'] = long_strength.astype(float)
        dataframe['raeved_short_strength'] = short_strength.astype(float)
        dataframe['raeved_technical_strength'] = np.maximum(long_strength, short_strength).astype(float)
        dataframe['raeved_trend_side'] = np.select(
            [
                (long_strength >= 65) & (long_strength > short_strength),
                (short_strength >= 65) & (short_strength > long_strength),
            ],
            ['LONG', 'SHORT'],
            default='NONE',
        )
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        long_breakout = (
            (dataframe['close'] > dataframe['breakout_high_20'])
            & (dataframe['raeved_long_strength'] >= 80)
            & (dataframe['rsi'] < 75)
            & (dataframe['volume'] > 0)
        )
        short_breakout = (
            (dataframe['close'] < dataframe['breakout_low_20'])
            & (dataframe['raeved_short_strength'] >= 80)
            & (dataframe['rsi'] > 25)
            & (dataframe['volume'] > 0)
        )

        dataframe.loc[long_breakout, ['enter_long', 'enter_tag']] = (1, 'raeved_technical_breakout_long')
        dataframe.loc[short_breakout, ['enter_short', 'enter_tag']] = (1, 'raeved_technical_breakout_short')
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe['exit_long'] = 0
        dataframe['exit_short'] = 0
        return dataframe

    def confirm_trade_entry(
        self,
        pair: str,
        order_type: str,
        amount: float,
        rate: float,
        time_in_force: str,
        current_time: datetime,
        entry_tag: str | None,
        side: str,
        **kwargs,
    ) -> bool:
        observation_only = os.getenv('RAEVED_FREQTRADE_OBSERVATION_ONLY', 'true').strip().lower()
        return observation_only not in {'1', 'true', 'yes', 'on'}
