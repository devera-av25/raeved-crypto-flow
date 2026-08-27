import re
import uuid
from dataclasses import dataclass, field

from .execution_plan import PaperExecutionPlan
from .models import AIAnalysis, PaperExit, PaperTrade, Signal


@dataclass
class PaperPortfolio:
    """Simple USD-M futures paper account using one-way signed positions.

    ``open_lots`` preserves each signal fill inside the aggregated one-way
    position. Every new lot may also carry its own immutable execution TP/SL plan.
    """

    cash_usdt: float
    leverage: float = 1.0
    positions: dict[str, float] = field(default_factory=dict)
    avg_costs: dict[str, float] = field(default_factory=dict)
    open_lots: dict[str, list[dict]] = field(default_factory=dict)
    realized_pnl_usdt: float = 0.0

    def unrealized_pnl(self, prices: dict[str, float]) -> float:
        pnl = 0.0
        for symbol, qty in self.positions.items():
            price = prices.get(symbol)
            avg_entry = self.avg_costs.get(symbol)
            if price is None or avg_entry is None:
                continue
            pnl += qty * (price - avg_entry)
        return pnl

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash_usdt + self.unrealized_pnl(prices)

    def used_margin(self, prices: dict[str, float]) -> float:
        leverage = max(float(self.leverage), 1.0)
        return sum(abs(qty * prices.get(symbol, 0.0)) / leverage for symbol, qty in self.positions.items())

    def available_margin(self, prices: dict[str, float]) -> float:
        return max(0.0, self.equity(prices) - self.used_margin(prices))

    def gross_notional(self, prices: dict[str, float]) -> float:
        return sum(abs(qty * prices.get(symbol, 0.0)) for symbol, qty in self.positions.items())

    def net_notional(self, prices: dict[str, float]) -> float:
        return sum(qty * prices.get(symbol, 0.0) for symbol, qty in self.positions.items())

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

    def reduce_open_lots(self, symbol: str, quantity: float) -> list[dict]:
        """Reduce contributing lots FIFO and return the exact closed portions."""

        remaining = max(0.0, float(quantity))
        lots = list(self.open_lots.get(symbol, []))
        kept: list[dict] = []
        closed: list[dict] = []
        for raw in lots:
            lot = dict(raw)
            lot_qty = max(0.0, float(lot.get('quantity') or 0.0))
            if remaining > 0 and lot_qty > 0:
                reduction = min(lot_qty, remaining)
                if reduction > 0:
                    portion = dict(lot)
                    portion['quantity'] = reduction
                    closed.append(portion)
                    lot_qty -= reduction
                    remaining -= reduction
            if lot_qty > 1e-12:
                lot['quantity'] = lot_qty
                kept.append(lot)
        if kept:
            self.open_lots[symbol] = kept
        else:
            self.open_lots.pop(symbol, None)
        return closed

    def rebuild_symbol_from_lots(self, symbol: str) -> None:
        lots = [dict(lot) for lot in self.open_lots.get(symbol, []) if float(lot.get('quantity') or 0) > 1e-12]
        if not lots:
            self.open_lots.pop(symbol, None)
            self.positions.pop(symbol, None)
            self.avg_costs.pop(symbol, None)
            return
        side = str(lots[0].get('side') or '').upper()
        sign = 1.0 if side == 'LONG' else -1.0
        total_qty = sum(float(lot['quantity']) for lot in lots)
        cost = sum(float(lot['quantity']) * float(lot['fill_price']) for lot in lots)
        self.positions[symbol] = sign * total_qty
        self.avg_costs[symbol] = cost / total_qty
        self.open_lots[symbol] = lots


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
    """USD-M futures simulation only; it cannot place real exchange orders."""

    def __init__(
        self,
        starting_cash: float,
        max_position_pct: float,
        max_asset_exposure_pct: float,
        fee_rate: float = 0.001,
        slippage_rate: float = 0.0005,
        leverage: float = 1.0,
    ):
        self.portfolio = PaperPortfolio(cash_usdt=starting_cash, leverage=max(1.0, float(leverage)))
        self.max_position_pct = max_position_pct
        self.max_asset_exposure_pct = max_asset_exposure_pct
        self.fee_rate = fee_rate
        self.slippage_rate = slippage_rate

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

    def simulate(
        self,
        signal: Signal,
        market_price: float,
        all_prices: dict[str, float],
        execution_plan: PaperExecutionPlan | None = None,
    ) -> PaperTrade | None:
        if signal.side == 'NONE' or market_price <= 0:
            return None

        equity = self.portfolio.equity(all_prices)
        if equity <= 0:
            return None

        leverage = max(self.leverage, 1.0)
        current_qty = self.portfolio.positions.get(signal.symbol, 0.0)
        current_notional = abs(current_qty * market_price)
        order_sign = 1.0 if signal.side == 'LONG' else -1.0
        same_direction = current_qty == 0 or (current_qty > 0 and order_sign > 0) or (current_qty < 0 and order_sign < 0)

        if same_direction:
            current_margin = current_notional / leverage
            max_asset_margin = equity * self.max_asset_exposure_pct
            order_margin = min(
                equity * self.max_position_pct,
                max(0.0, max_asset_margin - current_margin),
                self.portfolio.available_margin(all_prices),
            )
            if order_margin <= 0:
                return None
            requested_notional = order_margin * leverage
        else:
            requested_notional = min(equity * self.max_position_pct * leverage, current_notional)
            if requested_notional <= 0:
                return None

        fill_price = self.expected_fill_price(signal.side, market_price)
        if same_direction and execution_plan is not None:
            if not execution_plan.valid:
                return None
            tolerance = max(abs(fill_price) * 1e-9, 1e-12)
            if abs(float(execution_plan.entry_price) - fill_price) > tolerance:
                return None

        quantity = requested_notional / fill_price
        if not same_direction:
            quantity = min(quantity, abs(current_qty))
        if quantity <= 0:
            return None

        notional = quantity * fill_price
        fee = notional * self.fee_rate
        trade_id = str(uuid.uuid4())
        realized = 0.0

        if same_direction:
            self.portfolio.add_open_lot(signal, trade_id, quantity, fill_price, execution_plan)
            self.portfolio.rebuild_symbol_from_lots(signal.symbol)
        else:
            current_side = 'LONG' if current_qty > 0 else 'SHORT'
            direction = 1.0 if current_side == 'LONG' else -1.0
            closed = self.portfolio.reduce_open_lots(signal.symbol, quantity)
            closed_qty = 0.0
            for portion in closed:
                q = float(portion.get('quantity') or 0.0)
                entry = float(portion.get('fill_price') or 0.0)
                realized += q * (fill_price - entry) * direction
                closed_qty += q
            # Legacy/restarted positions may not have lot attribution yet.
            if closed_qty + 1e-12 < quantity:
                avg_entry = float(self.portfolio.avg_costs.get(signal.symbol, 0.0))
                realized += (quantity - closed_qty) * (fill_price - avg_entry) * direction
            self.portfolio.rebuild_symbol_from_lots(signal.symbol)

        self.portfolio.realized_pnl_usdt += realized
        self.portfolio.cash_usdt += realized - fee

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

    def _exit_fill(self, position_side: str, trigger_type: str, trigger_price: float, current_price: float) -> float:
        if trigger_type == 'SL':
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
        """Apply per-lot execution TP/SL plans to current mark prices.

        Source and derived targets both manage an already-open lot. Multiple TPs
        scale out equally; the final target closes the remainder. SL always closes
        all remaining quantity for that lot.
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
                targets = [float(value) for value in (plan.get('targets') or []) if float(value) > 0]
                hit_count = max(0, int(lot.get('targets_hit') or 0))
                original_qty = max(remaining, float(lot.get('original_quantity') or remaining))
                stop_hit = stop > 0 and ((side == 'LONG' and current <= stop) or (side == 'SHORT' and current >= stop))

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

                if stop_hit:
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
