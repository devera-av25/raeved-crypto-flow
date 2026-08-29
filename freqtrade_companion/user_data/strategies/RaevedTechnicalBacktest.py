from datetime import datetime

from pandas import DataFrame

from freqtrade.strategy import stoploss_from_absolute

from RaevedTechnicalObserver import RaevedTechnicalObserver


class RaevedTechnicalBacktestBase(RaevedTechnicalObserver):
    """Backtest adapter for Raeved's Freqtrade-origin research geometry.

    The observer intentionally uses placeholder native ROI/stop values because
    Raeved controls dry-run exits. Backtesting needs the opposite: normal strategy
    entries plus a frozen 1-ATR stop and 2R target anchored to the entry-time ATR.

    This remains a research approximation of Raeved's prompt /forceenter fill.
    ``custom_entry_price`` asks for the analyzed signal close, but Freqtrade's
    historical fill model and candle bounds still apply. Use 1m timeframe-detail
    in the runner to reduce intrabar ambiguity.
    """

    minimal_roi = {'0': 10.0}
    stoploss = -0.99
    use_custom_stoploss = True
    use_custom_roi = True
    use_exit_signal = False
    position_adjustment_enable = False

    research_stop_atr_multiple = 1.0
    research_take_profit_rr = 2.0

    def confirm_trade_entry(self, pair: str, order_type: str, amount: float, rate: float,
                            time_in_force: str, current_time: datetime, entry_tag: str | None,
                            side: str, **kwargs) -> bool:
        # Backtest subclasses are research-only and never run through run_native.sh.
        return True

    def leverage(self, pair: str, current_time: datetime, current_rate: float,
                 proposed_leverage: float, max_leverage: float, entry_tag: str | None,
                 side: str, **kwargs) -> float:
        # Phase-5/6 research R geometry is easiest to compare at 1x.
        return 1.0

    def custom_entry_price(self, pair: str, trade, current_time: datetime,
                           proposed_rate: float, entry_tag: str | None, side: str,
                           **kwargs) -> float:
        try:
            dataframe, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
            if dataframe is not None and not dataframe.empty:
                close = float(dataframe.iloc[-1]['close'])
                if close > 0:
                    return close
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        return float(proposed_rate)

    def order_filled(self, pair: str, trade, order, current_time: datetime, **kwargs) -> None:
        """Freeze the ATR/context available when the first entry is filled."""
        try:
            if trade.get_custom_data(key='raeved_entry_atr') is not None:
                return
        except Exception:
            # Older/custom Trade stubs may not expose a readable custom-data API.
            pass

        try:
            dataframe, _ = self.dp.get_analyzed_dataframe(pair, self.timeframe)
            if dataframe is None or dataframe.empty:
                return
            row = dataframe.iloc[-1]
            atr = float(row['atr'])
            if atr <= 0:
                return
            trade.set_custom_data(key='raeved_entry_atr', value=atr)
            trade.set_custom_data(key='raeved_signal_class', value=str(row.get('raeved_signal_class', 'unknown')))
            trade.set_custom_data(key='raeved_rsi', value=float(row['rsi']))
            trade.set_custom_data(key='raeved_ema_distance_atr', value=float(row['ema_distance_atr']))
            for timeframe in ('15m', '1h'):
                key = f'raeved_context_side_{timeframe}'
                if key in row:
                    trade.set_custom_data(key=key, value=str(row[key]))
        except (AttributeError, KeyError, TypeError, ValueError):
            return

    @staticmethod
    def _entry_atr(trade) -> float | None:
        try:
            value = trade.get_custom_data(key='raeved_entry_atr')
            atr = float(value)
            return atr if atr > 0 else None
        except (AttributeError, TypeError, ValueError):
            return None

    def custom_stoploss(self, pair: str, trade, current_time: datetime,
                        current_rate: float, current_profit: float,
                        after_fill: bool = False, **kwargs) -> float | None:
        atr = self._entry_atr(trade)
        if atr is None or trade.open_rate <= 0:
            return None
        distance = atr * float(self.research_stop_atr_multiple)
        stop_price = trade.open_rate + distance if trade.is_short else trade.open_rate - distance
        return stoploss_from_absolute(
            stop_price,
            current_rate=current_rate,
            is_short=trade.is_short,
            leverage=trade.leverage,
        )

    def custom_roi(self, pair: str, trade, current_time: datetime, trade_duration: int,
                   entry_tag: str | None, side: str, **kwargs) -> float | None:
        atr = self._entry_atr(trade)
        if atr is None or trade.open_rate <= 0:
            return None
        return (
            atr
            * float(self.research_stop_atr_multiple)
            * float(self.research_take_profit_rr)
            / trade.open_rate
        )


class RaevedTechnicalBacktestV1(RaevedTechnicalBacktestBase):
    """Unchanged Phase-5 5m breakout + trend-continuation baseline."""


class RaevedTechnicalBacktestV2(RaevedTechnicalBacktestBase):
    """Frozen V2 candidate discovered at the ~200 FT-origin checkpoint."""

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe = super().populate_entry_trend(dataframe, metadata)
        matched = (
            (dataframe['enter_short'] == 1)
            & (dataframe['raeved_signal_class'] == 'trend_continuation')
            & dataframe['rsi'].between(44.0, 48.0)
            & (dataframe['ema_distance_atr'] <= 0.58)
        )
        dataframe['enter_long'] = 0
        dataframe['enter_short'] = 0
        dataframe['enter_tag'] = None
        dataframe['raeved_signal_class'] = 'none'
        dataframe['raeved_signal_side'] = 'NONE'
        dataframe.loc[
            matched,
            ['enter_short', 'enter_tag', 'raeved_signal_class', 'raeved_signal_side'],
        ] = (1, 'v2_short_tc_rsi44_ema058', 'trend_continuation', 'SHORT')
        return dataframe


class RaevedTechnicalBacktestV2M15(RaevedTechnicalBacktestV2):
    """Exploratory V2 variant requiring completed 15m bearish context."""

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe = super().populate_entry_trend(dataframe, metadata)
        matched = (
            (dataframe['enter_short'] == 1)
            & (dataframe.get('raeved_context_side_15m') == 'SHORT')
        )
        dataframe.loc[~matched, 'enter_short'] = 0
        dataframe.loc[~matched, 'enter_tag'] = None
        dataframe.loc[~matched, 'raeved_signal_class'] = 'none'
        dataframe.loc[~matched, 'raeved_signal_side'] = 'NONE'
        dataframe.loc[matched, 'enter_tag'] = 'v2_short_tc_rsi44_ema058_m15'
        return dataframe


class RaevedTechnicalBacktestV2M15H1(RaevedTechnicalBacktestV2):
    """Exploratory V2 variant requiring completed 15m + 1h bearish context."""

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe = super().populate_entry_trend(dataframe, metadata)
        matched = (
            (dataframe['enter_short'] == 1)
            & (dataframe.get('raeved_context_side_15m') == 'SHORT')
            & (dataframe.get('raeved_context_side_1h') == 'SHORT')
        )
        dataframe.loc[~matched, 'enter_short'] = 0
        dataframe.loc[~matched, 'enter_tag'] = None
        dataframe.loc[~matched, 'raeved_signal_class'] = 'none'
        dataframe.loc[~matched, 'raeved_signal_side'] = 'NONE'
        dataframe.loc[matched, 'enter_tag'] = 'v2_short_tc_rsi44_ema058_m15_h1'
        return dataframe
