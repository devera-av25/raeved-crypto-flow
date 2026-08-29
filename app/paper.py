import re
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass, field

from .execution_plan import PaperExecutionPlan
from .models import AIAnalysis, PaperExit, PaperFunding, PaperTrade, Signal
from .open_market_symbols import track_market_symbol


@dataclass
class PaperPortfolio:
    """USD-M paper account with signal-isolated futures trades.

    ``open_lots`` is authoritative. Every executed signal remains an independent
    trade with its own side, fill, remaining quantity and immutable TP/SL plan.
    LONG and SHORT trades for the same symbol may coexist. ``positions`` and
    ``avg_costs`` are compatibility/reporting summaries only; risk, margin and PnL
    are calculated from the individual open lots so opposite trades never erase
    each other's lifecycle.
    """

    cash_usdt: float
    leverage: float = 1.0
    # Net signed quantity by symbol, retained for compact exposure snapshots.
    positions: dict[str, float] = field(default_factory=dict)
    # Average entry for the net/dominant side only; never used for trade PnL.
    avg_costs: dict[str, float] = field(default_factory=dict)
    # Independent signal trades grouped only for lookup by symbol.
    open_lots: dict[str, list[dict]] = field(default_factory=dict)
    realized_pnl_usdt: float = 0.0
    funding_pnl_usdt: float = 0.0
    applied_funding: set[str] = field(default_factory=set)

    def _iter_open_lots(self):
        for symbol, lots in self.open_lots.items():
            for lot in lots:
                quantity = max(0.0, float(lot.get('quantity') or 0.0))
                if quantity <= 1e-12:
                    continue
                yield symbol, lot, quantity

    def unrealized_pnl(self, prices: dict[str, float]) -> float:
        pnl = 0.0
        for symbol, lot, quantity in self._iter_open_lots():
            price = prices.get(symbol)
            entry = float(lot.get('fill_price') or 0.0)
            side = str(lot.get('side') or '').upper()
            if price is None or entry <= 0 or side not in {'LONG', 'SHORT'}:
                continue
            direction = 1.0 if side == 'LONG' else -1.0
            pnl += quantity * (float(price) - entry) * direction
        return pnl

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash_usdt + self.unrealized_pnl(prices)

    def used_margin(self, prices: dict[str, float]) -> float:
        """Gross isolated-trade margin; opposite sides do not net margin away."""
        leverage = max(float(self.leverage), 1.0)
        total = 0.0
        for symbol, lot, quantity in self._iter_open_lots():
            # A missing quote must never make a live position disappear from risk
            # calculations. Fall back to its fill price until a fresh mark arrives.
            price = max(0.0, float(prices.get(symbol, 0.0) or lot.get('fill_price') or 0.0))
            total += quantity * price / leverage
        return total

    def available_margin(self, prices: dict[str, float]) -> float:
        return max(0.0, self.equity(prices) - self.used_margin(prices))

    def gross_notional(self, prices: dict[str, float]) -> float:
        total = 0.0
        for symbol, lot, quantity in self._iter_open_lots():
            # Exposure reporting must stay conservative while a restored/dynamic
            # contract is waiting for its fresh mark-price listener.
            price = max(0.0, float(prices.get(symbol, 0.0) or lot.get('fill_price') or 0.0))
            total += quantity * price
        return total

    def net_notional(self, prices: dict[str, float]) -> float:
        total = 0.0
        for symbol, lot, quantity in self._iter_open_lots():
            price = max(0.0, float(prices.get(symbol, 0.0) or lot.get('fill_price') or 0.0))
            side = str(lot.get('side') or '').upper()
            sign = 1.0 if side == 'LONG' else -1.0 if side == 'SHORT' else 0.0
            total += sign * quantity * price
        return total

    def symbol_gross_notional(self, symbol: str, market_price: float) -> float:
        price = max(0.0, float(market_price or 0.0))
        return sum(
            max(0.0, float(lot.get('quantity') or 0.0)) * price
            for lot in self.open_lots.get(symbol, [])
        )

    def state_dump(self) -> dict:
        """Return the complete, JSON-serializable paper-account state."""
        return {
            'cash_usdt': self.cash_usdt,
            'leverage': self.leverage,
            'positions': self.positions,
            'avg_costs': self.avg_costs,
            'open_lots': self.open_lots,
            'realized_pnl_usdt': self.realized_pnl_usdt,
            'funding_pnl_usdt': self.funding_pnl_usdt,
            'applied_funding': sorted(self.applied_funding),
        }

    @classmethod
    def from_state(cls, state: dict) -> 'PaperPortfolio':
        """Restore a persisted account snapshot, rejecting malformed values."""
        if not isinstance(state, dict):
            raise ValueError('Invalid paper account state')
        portfolio = cls(
            cash_usdt=float(state['cash_usdt']),
            leverage=max(1.0, float(state.get('leverage', 1.0))),
            positions=dict(state.get('positions') or {}),
            avg_costs=dict(state.get('avg_costs') or {}),
            open_lots=dict(state.get('open_lots') or {}),
            realized_pnl_usdt=float(state.get('realized_pnl_usdt', 0.0)),
            funding_pnl_usdt=float(state.get('funding_pnl_usdt', 0.0)),
            applied_funding=set(state.get('applied_funding') or []),
        )
        for symbol in list(portfolio.open_lots):
            portfolio.rebuild_symbol_from_lots(symbol)
        return portfolio

    def add_open_lot(
        self,
        signal: Signal,
        trade_id: str,
        quantity: float,
        fill_price: float,
        execution_plan: PaperExecutionPlan | None,
    ) -> None:
        self.open_lots.setdefault(signal.symbol, []).append({
            'trade_id': trade_id,
            'post_id': signal.post_id,
            'username': signal.username,
            'side': signal.side,
            'quantity': float(quantity),
            'original_quantity': float(quantity),
            'fill_price': float(fill_price),
            'source_score': float(signal.score),
            'execution_plan': execution_plan.model_dump() if execution_plan else None,
            'targets_hit': 0,
        })
        self.rebuild_symbol_from_lots(signal.symbol)

    def rebuild_symbol_from_lots(self, symbol: str) -> None:
        """Refresh net exposure summaries without merging independent trades."""
        lots = [
            dict(lot)
            for lot in self.open_lots.get(symbol, [])
            if float(lot.get('quantity') or 0.0) > 1e-12
        ]
        if not lots:
            self.open_lots.pop(symbol, None)
            self.positions.pop(symbol, None)
            self.avg_costs.pop(symbol, None)
            return

        self.open_lots[symbol] = lots
        # Dynamic contracts must remain discoverable by the market feed across
        # process restarts. ``from_state`` reaches this same path for every
        # restored open symbol before the feed starts.
        track_market_symbol(symbol)
        long_lots = [lot for lot in lots if str(lot.get('side') or '').upper() == 'LONG']
        short_lots = [lot for lot in lots if str(lot.get('side') or '').upper() == 'SHORT']
        long_qty = sum(float(lot['quantity']) for lot in long_lots)
        short_qty = sum(float(lot['quantity']) for lot in short_lots)
        net_qty = long_qty - short_qty
        # Keep the symbol in this summary even when perfectly hedged so callers
        # can still discover its independent open trades through ``open_lots``.
        self.positions[symbol] = net_qty

        net_side_lots = long_lots if net_qty > 1e-12 else short_lots if net_qty < -1e-12 else []
        side_qty = sum(float(lot['quantity']) for lot in net_side_lots)
        if side_qty > 1e-12:
            self.avg_costs[symbol] = sum(
                float(lot['quantity']) * float(lot['fill_price']) for lot in net_side_lots
            ) / side_qty
        else:
            self.avg_costs[symbol] = 0.0


def _asset_to_symbol(asset: str) -> str | None:
    value = str(asset).strip().upper().lstrip('$#')
    value = re.sub(r'\s+', '', value)
    if value.endswith('/USDT') or value.endswith('-USDT') or value.endswith('_USDT'):
        value = value[:-5]
    elif value.endswith('USDT') and len(value) > 4:
        value = value[:-4]
    value = re.sub(r'[^A-Z0-9]', '', value)
    if not value or value == 'USDT':
        return None
    return f'{value}USDT'


class SignalEngine:
    """Score how confidently Raeved understood the source's directional intent."""

    def __init__(self, min_score: float):
        self.min_score = min_score

    def build(self, post_id: str, username: str, analysis: AIAnalysis) -> list[Signal]:
        if not analysis.relevant or not analysis.assets:
            return []

        score = 100 * (
            0.45 * analysis.confidence
            + 0.30 * analysis.impact
            + 0.15 * analysis.urgency
            + 0.10 * (1 - analysis.risk)
        )
        if analysis.requires_verification:
            score *= 0.75

        side = 'NONE'
        if score >= self.min_score:
            if analysis.direction == 'bullish':
                side = 'LONG'
            elif analysis.direction == 'bearish':
                side = 'SHORT'

        result: list[Signal] = []
        seen: set[str] = set()
        for asset in analysis.assets:
            symbol = _asset_to_symbol(asset)
            if not symbol or symbol in seen:
                continue
            seen.add(symbol)
            result.append(Signal(
                post_id=post_id,
                username=username,
                symbol=symbol,
                side=side,
                score=round(score, 2),
                reason=f'{analysis.event_type}: {analysis.direction}',
                analysis=analysis,
            ))
        return result


class FuturesPaperExecutor:
    """USD-M futures paper simulator with one independent trade per signal."""

    def __init__(
        self,
        starting_cash: float,
        max_position_pct: float,
        max_asset_exposure_pct: float,
        fee_rate: float = 0.001,
        slippage_rate: float = 0.0005,
        leverage: float = 1.0,
        maintenance_margin_rate: float = 0.005,
    ):
        self.portfolio = PaperPortfolio(cash_usdt=starting_cash, leverage=max(1.0, float(leverage)))
        self.max_position_pct = max_position_pct
        self.max_asset_exposure_pct = max_asset_exposure_pct
        self.fee_rate = fee_rate
        self.slippage_rate = slippage_rate
        self.maintenance_margin_rate = max(0.0, min(float(maintenance_margin_rate), 0.25))

    @property
    def leverage(self) -> float:
        return self.portfolio.leverage

    @leverage.setter
    def leverage(self, value: float) -> None:
        self.portfolio.leverage = max(1.0, float(value))

    def expected_fill_price(self, side: str, market_price: float) -> float:
        side = str(side or '').upper()
        slip = self.slippage_rate if side == 'LONG' else -self.slippage_rate
        return float(market_price) * (1 + slip)

    def state_dump(self) -> dict:
        return self.portfolio.state_dump()

    def restore_state(self, state: dict) -> None:
        self.portfolio = PaperPortfolio.from_state(state)

    def liquidation_price(self, side: str, fill_price: float) -> float | None:
        """Conservative isolated-margin liquidation approximation for research.

        The exchange's bracketed maintenance margin and liquidation fees are not
        public constants, so this deliberately uses one configurable maintenance
        rate and must not be represented as a Binance liquidation price.
        """
        fill = float(fill_price)
        leverage = max(self.leverage, 1.0)
        buffer = (1.0 / leverage) - self.maintenance_margin_rate
        if fill <= 0 or buffer <= 0:
            return None
        side = str(side).upper()
        if side == 'LONG':
            return fill * max(0.0, 1.0 - buffer)
        if side == 'SHORT':
            return fill * (1.0 + buffer)
        return None

    def simulate(
        self,
        signal: Signal,
        market_price: float,
        all_prices: dict[str, float],
        execution_plan: PaperExecutionPlan | None = None,
    ) -> PaperTrade | None:
        """Open a new signal-isolated trade; never close an opposite signal trade."""
        if signal.side not in {'LONG', 'SHORT'} or market_price <= 0:
            return None

        equity = self.portfolio.equity(all_prices)
        if equity <= 0:
            return None

        leverage = max(self.leverage, 1.0)
        # Asset exposure is a gross risk limit. LONG and SHORT trades both consume
        # capacity because each has its own stop and can lose independently.
        current_asset_notional = self.portfolio.symbol_gross_notional(signal.symbol, market_price)
        current_asset_margin = current_asset_notional / leverage
        max_asset_margin = equity * self.max_asset_exposure_pct
        order_margin = min(
            equity * self.max_position_pct,
            max(0.0, max_asset_margin - current_asset_margin),
            self.portfolio.available_margin(all_prices),
        )
        if order_margin <= 0:
            return None

        fill_price = self.expected_fill_price(signal.side, market_price)
        if execution_plan is not None:
            if not execution_plan.valid:
                return None
            tolerance = max(abs(fill_price) * 1e-9, 1e-12)
            if abs(float(execution_plan.entry_price) - fill_price) > tolerance:
                return None

        requested_notional = order_margin * leverage
        quantity = requested_notional / fill_price
        if quantity <= 0:
            return None

        notional = quantity * fill_price
        fee = notional * self.fee_rate
        trade_id = str(uuid.uuid4())

        self.portfolio.add_open_lot(signal, trade_id, quantity, fill_price, execution_plan)
        self.portfolio.open_lots[signal.symbol][-1]['liquidation_price'] = self.liquidation_price(
            signal.side, fill_price
        )
        self.portfolio.open_lots[signal.symbol][-1]['opened_at'] = datetime.now(timezone.utc).isoformat()
        self.portfolio.cash_usdt -= fee

        return PaperTrade(
            id=trade_id,
            signal_post_id=signal.post_id,
            symbol=signal.symbol,
            side=signal.side,
            quantity=quantity,
            signal_price=market_price,
            fill_price=fill_price,
            fee_usdt=fee,
            notional_usdt=notional,
        )

    def apply_funding(
        self,
        symbol: str,
        funding_rate: float,
        funding_time: datetime,
        mark_price: float,
    ) -> list[PaperFunding]:
        """Apply one published funding settlement exactly once per open lot."""
        if mark_price <= 0:
            return []
        key_time = funding_time.astimezone(timezone.utc).isoformat()
        events: list[PaperFunding] = []
        for lot in self.portfolio.open_lots.get(symbol, []):
            event_key = f"{lot.get('trade_id')}:{key_time}"
            if event_key in self.portfolio.applied_funding:
                continue
            opened_at = lot.get('opened_at')
            if opened_at:
                try:
                    opened = datetime.fromisoformat(str(opened_at).replace('Z', '+00:00'))
                    if opened.tzinfo is None:
                        opened = opened.replace(tzinfo=timezone.utc)
                    if opened.astimezone(timezone.utc) > funding_time.astimezone(timezone.utc):
                        continue
                except ValueError:
                    continue
            quantity = max(0.0, float(lot.get('quantity') or 0.0))
            side = str(lot.get('side') or '').upper()
            if quantity <= 0 or side not in {'LONG', 'SHORT'}:
                continue
            # Positive funding: longs pay and shorts receive; the inverse holds
            # for negative funding.
            payment = quantity * float(mark_price) * float(funding_rate)
            if side == 'SHORT':
                payment *= -1
            self.portfolio.cash_usdt -= payment
            self.portfolio.funding_pnl_usdt -= payment
            self.portfolio.applied_funding.add(event_key)
            events.append(PaperFunding(
                id=str(uuid.uuid4()), parent_trade_id=str(lot.get('trade_id') or ''),
                symbol=symbol, position_side=side, funding_rate=float(funding_rate),
                mark_price=float(mark_price), payment_usdt=payment, funding_time=funding_time,
            ))
        return events

    def _exit_fill(self, position_side: str, trigger_type: str, trigger_price: float, current_price: float) -> float:
        if trigger_type in {'SL', 'LIQ'}:
            # A stop can gap through its trigger. Use the worse of trigger/current
            # before applying exit slippage rather than assuming a perfect stop.
            base = min(trigger_price, current_price) if position_side == 'LONG' else max(trigger_price, current_price)
        else:
            # A resting take-profit is assumed filled at its trigger, then paper
            # slippage is applied conservatively.
            base = trigger_price
        exit_slip = -self.slippage_rate if position_side == 'LONG' else self.slippage_rate
        return base * (1 + exit_slip)

    def manage_exit_triggers(self, all_prices: dict[str, float]) -> list[PaperExit]:
        """Apply each trade's own TP/SL plan independently.

        Multiple trades for the same contract, including simultaneous LONG and
        SHORT trades, never share Entry/TP/SL state. Multiple TPs scale out equally;
        the final target closes the remainder. SL closes only that trade's remainder.
        """

        exits: list[PaperExit] = []
        for symbol, raw_lots in list(self.portfolio.open_lots.items()):
            current = all_prices.get(symbol)
            if current is None or float(current) <= 0:
                continue
            current = float(current)
            kept: list[dict] = []

            for raw in list(raw_lots):
                lot = dict(raw)
                plan = lot.get('execution_plan')
                remaining = max(0.0, float(lot.get('quantity') or 0.0))
                if not plan or remaining <= 1e-12:
                    if remaining > 1e-12:
                        kept.append(lot)
                    continue

                side = str(lot.get('side') or '').upper()
                direction = 1.0 if side == 'LONG' else -1.0
                stop = float(plan.get('stop_loss') or 0.0)
                liquidation = float(lot.get('liquidation_price') or 0.0)
                targets = [float(value) for value in (plan.get('targets') or []) if float(value) > 0]
                hit_count = max(0, int(lot.get('targets_hit') or 0))
                original_qty = max(remaining, float(lot.get('original_quantity') or remaining))
                stop_hit = stop > 0 and ((side == 'LONG' and current <= stop) or (side == 'SHORT' and current >= stop))
                liquidation_hit = liquidation > 0 and (
                    (side == 'LONG' and current <= liquidation)
                    or (side == 'SHORT' and current >= liquidation)
                )

                def emit(qty: float, trigger_type: str, trigger_price: float, trigger_index: int | None) -> None:
                    nonlocal remaining
                    qty = min(max(0.0, qty), remaining)
                    if qty <= 1e-12:
                        return
                    fill = self._exit_fill(side, trigger_type, trigger_price, current)
                    fee = qty * fill * self.fee_rate
                    realized = qty * (fill - float(lot['fill_price'])) * direction
                    self.portfolio.realized_pnl_usdt += realized
                    self.portfolio.cash_usdt += realized - fee
                    remaining -= qty
                    exits.append(PaperExit(
                        id=str(uuid.uuid4()),
                        parent_trade_id=str(lot.get('trade_id') or ''),
                        signal_post_id=str(lot.get('post_id') or ''),
                        username=str(lot.get('username') or ''),
                        symbol=symbol,
                        position_side=side,
                        quantity=qty,
                        trigger_type=trigger_type,
                        trigger_index=trigger_index,
                        trigger_price=trigger_price,
                        fill_price=fill,
                        fee_usdt=fee,
                        realized_pnl_usdt=realized,
                    ))

                if liquidation_hit:
                    emit(remaining, 'LIQ', liquidation, None)
                elif stop_hit:
                    emit(remaining, 'SL', stop, None)
                else:
                    target_count = len(targets)
                    while remaining > 1e-12 and hit_count < target_count:
                        target = targets[hit_count]
                        hit = (side == 'LONG' and current >= target) or (side == 'SHORT' and current <= target)
                        if not hit:
                            break
                        is_last = hit_count == target_count - 1
                        slice_qty = remaining if is_last else min(remaining, original_qty / target_count)
                        emit(slice_qty, 'TP', target, hit_count + 1)
                        hit_count += 1

                if remaining > 1e-12:
                    lot['quantity'] = remaining
                    lot['targets_hit'] = hit_count
                    kept.append(lot)

            if kept:
                self.portfolio.open_lots[symbol] = kept
            else:
                self.portfolio.open_lots.pop(symbol, None)
            self.portfolio.rebuild_symbol_from_lots(symbol)

        return exits