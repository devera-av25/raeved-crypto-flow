import asyncio
import logging
from datetime import datetime, timezone
from typing import Literal

from .store import Store

log = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PaperTradingEngine:
    """Automated local paper trading engine enforcing confirmation, lapse, and compounding rules."""

    def __init__(self, store: Store, market, runtime_values: dict):
        self.store = store
        self.market = market
        self.runtime_values = runtime_values
        self._lock = asyncio.Lock()
        self._running = False
        self._monitor_task: asyncio.Task | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.runtime_values.get('paper_trading_enabled', True))

    @property
    def leverage(self) -> int:
        return max(1, min(int(self.runtime_values.get('paper_leverage', 5)), 50))

    @property
    def margin_pct(self) -> float:
        val = self.runtime_values.get('paper_margin_pct', 5.0)
        return max(0.001, min(float(val if val is not None else 5.0), 100.0))

    @property
    def max_exposure_pct(self) -> float:
        return max(1.0, min(float(self.runtime_values.get('paper_max_exposure_pct', 50.0)), 100.0))

    @property
    def initial_balance(self) -> float:
        return max(1.0, float(self.runtime_values.get('paper_initial_balance', 20.0)))

    @property
    def max_open_positions(self) -> int:
        val = self.runtime_values.get('paper_max_open', 10)
        return max(0, int(val if val is not None else 10))

    @property
    def force_tp_enabled(self) -> bool:
        return bool(self.runtime_values.get('paper_force_tp_enabled', False))

    @property
    def force_tp_pct(self) -> float:
        return max(0.1, float(self.runtime_values.get('paper_force_tp_pct', 10.0)))

    @property
    def force_tp_mode(self) -> str:
        return str(self.runtime_values.get('paper_force_tp_mode', 'roe')).lower()

    @property
    def fee_rate_pct(self) -> float:
        # Default 0.05% per side (Binance Futures standard taker fee rate)
        return max(0.0, float(self.runtime_values.get('paper_fee_rate_pct', 0.05)))

    async def evaluate_signal(self, signal: dict) -> int | None:
        """Evaluate a signal against the user's automated paper trading rules."""
        if not self.enabled:
            return None

        signal_id = signal.get('id')
        if not signal_id:
            return None

        signal_class = str(signal.get('signal_class') or '').upper()

        # Rule 5: class_d and class_e always manual, never consider in auto trading
        if signal_class in {'D', 'E'}:
            return None

        # Ensure we haven't already taken a paper trade on this signal
        existing = await self.store.get_paper_trades_by_signal_id(signal_id)
        if existing:
            return None

        symbol = str(signal.get('symbol') or '').upper()
        side = str(signal.get('side') or '').upper()
        if side not in {'LONG', 'SHORT'} or not symbol:
            return None

        snapshot = await self.market.ensure_price(symbol)
        current_price = snapshot.price if snapshot else signal.get('current_price')
        if not current_price or current_price <= 0:
            return None

        # Rule 1: since_signal goes +% (momentum confirmation)
        source_price = signal.get('source_time_price') or signal.get('baseline_price')
        if source_price and source_price > 0:
            raw_change = ((current_price / source_price) - 1.0) * 100.0
            directional_pct = raw_change * (1.0 if side == 'LONG' else -1.0)
        else:
            directional_pct = signal.get('directional_since_signal_pct') or 0.0

        if directional_pct <= 0:
            # Not confirmed in the signal's direction yet
            return None

        # Parse authored levels
        targets = [float(x) for x in (signal.get('targets') or []) if x is not None]
        sl = float(signal['stop_loss']) if signal.get('stop_loss') is not None else None

        entry_low = float(signal['entry_low']) if signal.get('entry_low') is not None else None
        entry_high = float(signal['entry_high']) if signal.get('entry_high') is not None else None
        entries = [float(x) for x in (signal.get('entries') or []) if x is not None]
        authored_entry = entries[0] if entries else (entry_low if entry_low is not None and entry_low == entry_high else entry_low)

        exec_entry = float(current_price)
        trade_plans: list[tuple[str, float, float]] = []

        # Rule 2: Class A - exact as provided in signal
        if signal_class == 'A':
            if authored_entry is None or not targets or sl is None:
                return None
            if side == 'LONG' and current_price <= sl:
                return None
            if side == 'SHORT' and current_price >= sl:
                return None

            for i, target_val in enumerate(targets, 1):
                if side == 'LONG' and current_price >= target_val:
                    continue  # Surpassed
                if side == 'SHORT' and current_price <= target_val:
                    continue  # Surpassed
                trade_plans.append((f'TP{i}', target_val, sl))

        # Rule 3: Class B - entry range, further into range/discount is preferred
        elif signal_class == 'B':
            if entry_low is None or entry_high is None or not targets or sl is None:
                return None
            if side == 'LONG' and current_price <= sl:
                return None
            if side == 'SHORT' and current_price >= sl:
                return None

            for i, target_val in enumerate(targets, 1):
                if side == 'LONG' and current_price >= target_val:
                    continue
                if side == 'SHORT' and current_price <= target_val:
                    continue
                trade_plans.append((f'TP{i}', target_val, sl))

        # Rule 4: Class C handling
        elif signal_class == 'C':
            has_entry = authored_entry is not None or (entry_low is not None and entry_high is not None)
            has_tp = bool(targets)
            has_sl = sl is not None

            # C1 & C2: Has entry, but missing TP and/or missing SL
            if has_entry and (not has_tp or not has_sl):
                base_e = authored_entry if (authored_entry is not None and signal.get('entry_kind') != 'market_now') else exec_entry
                exec_sl = sl if has_sl else round(base_e * (0.90 if side == 'LONG' else 1.10), 8)
                if side == 'LONG' and current_price <= exec_sl:
                    return None
                if side == 'SHORT' and current_price >= exec_sl:
                    return None

                if has_tp:
                    for i, target_val in enumerate(targets, 1):
                        if side == 'LONG' and current_price >= target_val:
                            continue
                        if side == 'SHORT' and current_price <= target_val:
                            continue
                        trade_plans.append((f'TP{i}', target_val, exec_sl))
                else:
                    synth_tp = round(base_e * (1.05 if side == 'LONG' else 0.95), 8)
                    if side == 'LONG' and current_price >= synth_tp:
                        return None
                    if side == 'SHORT' and current_price <= synth_tp:
                        return None
                    trade_plans.append(('TP1', synth_tp, exec_sl))

            # C3: Missing Entry -> if distance from current_price to TP is < 5%, do NOT enter
            elif has_tp and has_sl and not has_entry:
                if side == 'LONG' and current_price <= sl:
                    return None
                if side == 'SHORT' and current_price >= sl:
                    return None

                for i, target_val in enumerate(targets, 1):
                    if side == 'LONG':
                        remaining_gain = (target_val - current_price) / current_price
                        if remaining_gain < 0.05 or current_price >= target_val:
                            continue
                    else:
                        remaining_gain = (current_price - target_val) / current_price
                        if remaining_gain < 0.05 or current_price <= target_val:
                            continue
                    trade_plans.append((f'TP{i}', target_val, sl))
            else:
                return None
        else:
            return None

        if not trade_plans:
            return None

        created_trade_ids: list[int] = []
        for label, exec_tp, exec_sl in trade_plans:
            account = await self.store.get_paper_account_summary(
                initial_balance=self.initial_balance,
                margin_pct=self.margin_pct,
                max_exposure_pct=self.max_exposure_pct,
            )

            current_balance = account['current_balance']
            locked_margin = account['locked_margin']
            available_margin = account['available_margin']

            if current_balance <= 1.0 or available_margin < 0.1:
                log.info('Paper trade [%s] rejected: insufficient available margin (balance=$%s, locked=$%s)', label, current_balance, locked_margin)
                break

            if self.max_open_positions > 0 and account['total_open'] >= self.max_open_positions:
                log.info('Paper trade [%s] rejected: max open positions (%s) reached', label, self.max_open_positions)
                break

            margin_usdt = account['next_trade_margin']
            if margin_usdt < 0.1:
                break

            notional_usdt = round(margin_usdt * self.leverage, 2)

            trade_id = await self.store.create_paper_trade(
                signal_id=signal_id,
                symbol=symbol,
                side=side,
                signal_class=signal_class,
                leverage=self.leverage,
                margin_usdt=margin_usdt,
                notional_usdt=notional_usdt,
                entry_price=exec_entry,
                tp_price=exec_tp,
                sl_price=exec_sl,
                target_label=label,
            )

            log.info(
                'Opened paper trade #%s [%s] for %s %s [Class %s]: Entry=%s, TP=%s, SL=%s, Margin=$%s (%sx, Notional=$%s)',
                trade_id, label, symbol, side, signal_class, exec_entry, exec_tp, exec_sl, margin_usdt, self.leverage, notional_usdt,
            )
            created_trade_ids.append(trade_id)

        if not created_trade_ids:
            return None
        return created_trade_ids[0] if len(created_trade_ids) == 1 else created_trade_ids

    async def check_open_trades(self) -> int:
        """Evaluate all open paper trades against latest Binance prices for TP / SL hits."""
        open_trades = await self.store.get_open_paper_trades()
        if not open_trades:
            return 0

        closed_count = 0
        for trade in open_trades:
            symbol = trade['symbol']
            snapshot = await self.market.ensure_price(symbol)
            if not snapshot or snapshot.price <= 0:
                continue

            current = snapshot.price
            side = trade['side']
            entry_price = trade['entry_price']
            tp_price = trade['tp_price']
            sl_price = trade['sl_price']
            margin = trade['margin_usdt']
            lev = trade['leverage']

            close_reason: str | None = None
            close_price = current

            if side == 'LONG':
                if tp_price is not None and current >= tp_price:
                    close_reason = 'TP'
                    close_price = tp_price
                elif sl_price is not None and current <= sl_price:
                    close_reason = 'SL'
                    close_price = sl_price
            elif side == 'SHORT':
                if tp_price is not None and current <= tp_price:
                    close_reason = 'TP'
                    close_price = tp_price
                elif sl_price is not None and current >= sl_price:
                    close_reason = 'SL'
                    close_price = sl_price

            if self.force_tp_enabled:
                multiplier = 1.0 if side == 'LONG' else -1.0
                notional_entry = margin * lev
                notional_current = notional_entry * (current / entry_price)
                fee_rate = self.fee_rate_pct / 100.0
                est_fees = (notional_entry + notional_current) * fee_rate
                gross_pnl = notional_entry * (((current / entry_price) - 1.0) * multiplier)
                net_live_pnl = gross_pnl - est_fees
                net_live_return = (net_live_pnl / margin) * 100.0
                price_gain_pct = (((current / entry_price) - 1.0) * multiplier) * 100.0

                target_met = False
                if self.force_tp_mode == 'price':
                    target_met = price_gain_pct >= self.force_tp_pct
                else:
                    target_met = net_live_return >= self.force_tp_pct

                if target_met:
                    close_reason = 'Force TP'
                    close_price = current

            if close_reason:
                multiplier = 1.0 if side == 'LONG' else -1.0
                notional_entry = margin * lev
                notional_exit = notional_entry * (close_price / entry_price)
                fee_rate = self.fee_rate_pct / 100.0
                total_fees = (notional_entry + notional_exit) * fee_rate

                gross_pnl = notional_entry * (((close_price / entry_price) - 1.0) * multiplier)
                net_pnl = round(gross_pnl - total_fees, 4)
                net_return = round((net_pnl / margin) * 100.0, 4)

                closed = await self.store.close_paper_trade(
                    trade['id'],
                    close_price=close_price,
                    close_reason=close_reason,
                    return_pct=net_return,
                    pnl_usdt=net_pnl,
                )
                if closed:
                    closed_count += 1
                    log.info(
                        'Closed paper trade #%s (%s %s) at %s [%s]. Net Return: %s%%, Net PnL: $%s (Fees: -$%s)',
                        trade['id'], symbol, side, close_price, close_reason, round(net_return, 2), net_pnl, round(total_fees, 4),
                    )
        return closed_count

    async def close_trade(self, trade_id: int, reason: str = 'manual') -> dict | None:
        """Manually close an open paper trade at current market price."""
        open_trades = await self.store.get_open_paper_trades()
        target = next((t for t in open_trades if t['id'] == trade_id), None)
        if not target:
            return None

        symbol = target['symbol']
        snapshot = await self.market.ensure_price(symbol)
        close_price = snapshot.price if snapshot and snapshot.price > 0 else target['entry_price']

        side = target['side']
        entry_price = target['entry_price']
        margin = target['margin_usdt']
        lev = target['leverage']

        multiplier = 1.0 if side == 'LONG' else -1.0
        notional_entry = margin * lev
        notional_exit = notional_entry * (close_price / entry_price)
        fee_rate = self.fee_rate_pct / 100.0
        total_fees = (notional_entry + notional_exit) * fee_rate

        gross_pnl = notional_entry * (((close_price / entry_price) - 1.0) * multiplier)
        net_pnl = round(gross_pnl - total_fees, 4)
        net_return = round((net_pnl / margin) * 100.0, 4)

        closed = await self.store.close_paper_trade(
            trade_id,
            close_price=close_price,
            close_reason=reason,
            return_pct=net_return,
            pnl_usdt=net_pnl,
        )
        if closed:
            return {
                'id': trade_id,
                'symbol': symbol,
                'side': side,
                'close_price': close_price,
                'close_reason': reason,
                'return_pct': net_return,
                'pnl_usdt': net_pnl,
                'fees_usdt': round(total_fees, 4),
            }
        return None

    async def scan_candidate_signals(self) -> int:
        """Scan recent unreviewed / fresh signals to evaluate whether any now meet entry confirmation."""
        if not self.enabled:
            return 0
        signals = await self.store.list_signals(hours=6, limit=100)
        opened = 0
        for s in signals:
            if s.get('signal_class') in {'D', 'E'}:
                continue
            res = await self.evaluate_signal(s)
            if res:
                opened += len(res) if isinstance(res, list) else 1
        return opened

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._monitor_task = asyncio.create_task(self._monitor_loop(), name='paper-trading-engine')

    async def stop(self) -> None:
        self._running = False
        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass

    async def _monitor_loop(self) -> None:
        """Background monitoring loop checking open trades and evaluating new signal triggers."""
        while self._running:
            try:
                await self.check_open_trades()
                await self.scan_candidate_signals()
            except asyncio.CancelledError:
                break
            except Exception:
                log.exception('Error in paper trading monitor loop')
            await asyncio.sleep(4.0)
