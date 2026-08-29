import os
from datetime import datetime

import numpy as np
import talib.abstract as ta
from pandas import DataFrame

from freqtrade.strategy import IStrategy, informative


class RaevedTechnicalObserver(IStrategy):
    """Explainable technical observer controlled by Raeved's durable executor.

    The executable/research setup remains a 5-minute ``breakout`` or
    ``trend_continuation`` signal. Phase 6 additionally exposes completed 15m and
    1h informative context through Freqtrade's analyzed dataframe. Informative
    context is observational only and does not change the Phase-5/V1 entry rules.
    """

    INTERFACE_VERSION = 3
    can_short = True
    timeframe = '5m'
    process_only_new_candles = True
    startup_candle_count = 100
    minimal_roi = {'0': 10.0}
    stoploss = -0.10
    use_exit_signal = False

    @staticmethod
    def _populate_context(dataframe: DataFrame) -> DataFrame:
        """Calculate context fields shared by the 15m and 1h informative frames."""
        dataframe['ema_fast'] = ta.EMA(dataframe, timeperiod=20)
        dataframe['ema_slow'] = ta.EMA(dataframe, timeperiod=50)
        dataframe['rsi'] = ta.RSI(dataframe, timeperiod=14)
        dataframe['atr'] = ta.ATR(dataframe, timeperiod=14)
        macd = ta.MACD(dataframe, fastperiod=12, slowperiod=26, signalperiod=9)
        dataframe['macd'] = macd['macd']
        dataframe['macdsignal'] = macd['macdsignal']
        dataframe['volume_mean_20'] = dataframe['volume'].rolling(20).mean()
        dataframe['volume_ratio_20'] = dataframe['volume'] / dataframe['volume_mean_20']
        dataframe['ema_fast_slope_pct'] = (
            (dataframe['ema_fast'] / dataframe['ema_fast'].shift(3)) - 1.0
        ) * 100.0
        dataframe['atr_pct'] = (dataframe['atr'] / dataframe['close']) * 100.0
        dataframe['ema_distance_atr'] = (
            (dataframe['close'] - dataframe['ema_fast']).abs()
            / dataframe['atr'].replace(0, np.nan)
        )
        dataframe['raeved_context_side'] = np.select(
            [
                (dataframe['ema_fast'] > dataframe['ema_slow'])
                & (dataframe['ema_fast_slope_pct'] > 0)
                & (dataframe['macd'] > dataframe['macdsignal']),
                (dataframe['ema_fast'] < dataframe['ema_slow'])
                & (dataframe['ema_fast_slope_pct'] < 0)
                & (dataframe['macd'] < dataframe['macdsignal']),
            ],
            ['LONG', 'SHORT'],
            default='NONE',
        )
        return dataframe

    @informative('15m')
    def populate_indicators_15m(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        return self._populate_context(dataframe)

    @informative('1h')
    def populate_indicators_1h(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        return self._populate_context(dataframe)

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

        dataframe['ema_fast_slope_pct'] = (
            (dataframe['ema_fast'] / dataframe['ema_fast'].shift(3)) - 1.0
        ) * 100.0
        dataframe['atr_pct'] = (dataframe['atr'] / dataframe['close']) * 100.0
        dataframe['volume_ratio_20'] = dataframe['volume'] / dataframe['volume_mean_20']
        dataframe['ema_distance_atr'] = (
            (dataframe['close'] - dataframe['ema_fast']).abs()
            / dataframe['atr'].replace(0, np.nan)
        )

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
            & dataframe['rsi'].between(55, 75)
            & (dataframe['volume'] > dataframe['volume_mean_20'])
        )
        short_breakout = (
            (dataframe['close'] < dataframe['breakout_low_20'])
            & (dataframe['raeved_short_strength'] >= 80)
            & dataframe['rsi'].between(25, 45)
            & (dataframe['volume'] > dataframe['volume_mean_20'])
        )

        # Continuation candidates deliberately require an established trend but
        # avoid chasing price more than 0.75 ATR away from EMA20. This remains
        # exactly the V1 rule; higher-timeframe context is not a V1 entry filter.
        long_continuation = (
            ~long_breakout
            & (dataframe['raeved_long_strength'] >= 80)
            & (dataframe['ema_fast_slope_pct'] > 0)
            & dataframe['rsi'].between(52, 68)
            & (dataframe['close'] > dataframe['ema_fast'])
            & (dataframe['ema_distance_atr'] <= 0.75)
            & (dataframe['volume_ratio_20'] >= 0.75)
        )
        short_continuation = (
            ~short_breakout
            & (dataframe['raeved_short_strength'] >= 80)
            & (dataframe['ema_fast_slope_pct'] < 0)
            & dataframe['rsi'].between(32, 48)
            & (dataframe['close'] < dataframe['ema_fast'])
            & (dataframe['ema_distance_atr'] <= 0.75)
            & (dataframe['volume_ratio_20'] >= 0.75)
        )

        dataframe['raeved_signal_class'] = 'none'
        dataframe['raeved_signal_side'] = 'NONE'

        dataframe.loc[long_breakout, ['enter_long', 'enter_tag', 'raeved_signal_class', 'raeved_signal_side']] = (
            1, 'raeved_technical_breakout_long', 'breakout', 'LONG'
        )
        dataframe.loc[short_breakout, ['enter_short', 'enter_tag', 'raeved_signal_class', 'raeved_signal_side']] = (
            1, 'raeved_technical_breakout_short', 'breakout', 'SHORT'
        )
        dataframe.loc[long_continuation, ['enter_long', 'enter_tag', 'raeved_signal_class', 'raeved_signal_side']] = (
            1, 'raeved_technical_trend_continuation_long', 'trend_continuation', 'LONG'
        )
        dataframe.loc[short_continuation, ['enter_short', 'enter_tag', 'raeved_signal_class', 'raeved_signal_side']] = (
            1, 'raeved_technical_trend_continuation_short', 'trend_continuation', 'SHORT'
        )
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe['exit_long'] = 0
        dataframe['exit_short'] = 0
        return dataframe

    def confirm_trade_entry(self, pair: str, order_type: str, amount: float, rate: float,
                            time_in_force: str, current_time: datetime, entry_tag: str | None,
                            side: str, **kwargs) -> bool:
        observation_only = os.getenv('RAEVED_FREQTRADE_OBSERVATION_ONLY', 'true').strip().lower()
        execution_mode = os.getenv('RAEVED_FREQTRADE_EXECUTION_MODE', 'observe').strip().lower()
        trusted_tag = str(entry_tag or '').startswith('raeved-intent:')
        return bool(
            observation_only not in {'1', 'true', 'yes', 'on'}
            and execution_mode == 'dryrun'
            and self.config.get('dry_run') is True
            and self.config.get('force_entry_enable') is True
            and trusted_tag
        )
