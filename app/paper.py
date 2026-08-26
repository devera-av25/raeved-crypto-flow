import re
import uuid
from dataclasses import dataclass, field

from .models import AIAnalysis, PaperTrade, Signal


@dataclass
class PaperPortfolio:
    """Simple USD-M futures paper account using one-way signed positions.

    ``cash_usdt`` is the virtual wallet balance. Positive position quantity is
    LONG and negative quantity is SHORT. Margin is reserved conceptually rather
    than subtracted from wallet balance; equity = wallet + unrealized P&L.
    """

    cash_usdt: float
    leverage: float = 1.0
    positions: dict[str, float] = field(default_factory=dict)
    avg_costs: dict[str, float] = field(default_factory=dict)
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
        return sum(
            abs(qty * prices.get(symbol, 0.0)) / leverage
            for symbol, qty in self.positions.items()
        )

    def available_margin(self, prices: dict[str, float]) -> float:
        return max(0.0, self.equity(prices) - self.used_margin(prices))

    def gross_notional(self, prices: dict[str, float]) -> float:
        return sum(abs(qty * prices.get(symbol, 0.0)) for symbol, qty in self.positions.items())

    def net_notional(self, prices: dict[str, float]) -> float:
        return sum(qty * prices.get(symbol, 0.0) for symbol, qty in self.positions.items())


def _asset_to_symbol(asset: str) -> str | None:
    """Normalize model asset labels such as `$BMT`, `BMT/USDT` or `BMTUSDT`."""

    value = str(asset).strip().upper().lstrip('$#')
    value = re.sub(r'\s+', '', value)
    if value.endswith('/USDT'):
        value = value[:-5]
    elif value.endswith('-USDT'):
        value = value[:-5]
    elif value.endswith('_USDT'):
        value = value[:-5]
    elif value.endswith('USDT') and len(value) > 4:
        value = value[:-4]

    value = re.sub(r'[^A-Z0-9]', '', value)
    if not value or value == 'USDT':
        return None
    return f'{value}USDT'


class SignalEngine:
    """Deterministic futures scoring. AI classifies; code decides LONG/SHORT."""

    def __init__(self, min_score: float):
        self.min_score = min_score

    def build(self, post_id: str, username: str, analysis: AIAnalysis) -> list[Signal]:
        if not analysis.relevant or not analysis.assets:
            return []
        score = 100 * (
            0.30 * analysis.confidence
            + 0.25 * analysis.impact
            + 0.20 * analysis.urgency
            + 0.25 * (1 - analysis.risk)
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
            result.append(
                Signal(
                    post_id=post_id,
                    username=username,
                    symbol=symbol,
                    side=side,
                    score=round(score, 2),
                    reason=f'{analysis.event_type}: {analysis.direction}',
                    analysis=analysis,
                )
            )
        return result


class FuturesPaperExecutor:
    """USD-M futures simulation only; it cannot place real exchange orders.

    Raeved uses its own configured leverage. Leverage mentioned by a social
    source is not mirrored automatically. Position/exposure percentages are
    treated as margin-allocation limits; notional exposure scales by leverage.
    """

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

    def simulate(self, signal: Signal, market_price: float, all_prices: dict[str, float]) -> PaperTrade | None:
        if signal.side == 'NONE' or market_price <= 0:
            return None

        equity = self.portfolio.equity(all_prices)
        if equity <= 0:
            return None

        leverage = max(self.leverage, 1.0)
        current_qty = self.portfolio.positions.get(signal.symbol, 0.0)
        avg_entry = self.portfolio.avg_costs.get(signal.symbol, 0.0)
        current_notional = abs(current_qty * market_price)
        order_sign = 1.0 if signal.side == 'LONG' else -1.0
        same_direction = current_qty == 0 or (current_qty > 0 and order_sign > 0) or (current_qty < 0 and order_sign < 0)

        if same_direction:
            current_margin = current_notional / leverage
            max_asset_margin = equity * self.max_asset_exposure_pct
            available_for_asset = max(0.0, max_asset_margin - current_margin)
            order_margin = min(
                equity * self.max_position_pct,
                available_for_asset,
                self.portfolio.available_margin(all_prices),
            )
            if order_margin <= 0:
                return None
            requested_notional = order_margin * leverage
        else:
            # Opposite futures signals reduce/close the existing one-way
            # position first. A single signal never flips through zero and into
            # fresh opposite exposure; a later signal can open the new side.
            requested_notional = min(equity * self.max_position_pct * leverage, current_notional)
            if requested_notional <= 0:
                return None

        slip = self.slippage_rate if signal.side == 'LONG' else -self.slippage_rate
        fill_price = market_price * (1 + slip)
        quantity = requested_notional / fill_price

        if not same_direction:
            quantity = min(quantity, abs(current_qty))
        if quantity <= 0:
            return None

        signed_delta = order_sign * quantity
        notional = quantity * fill_price
        fee = notional * self.fee_rate
        new_qty = current_qty + signed_delta
        realized = 0.0

        if same_direction:
            previous_abs = abs(current_qty)
            new_abs = abs(new_qty)
            previous_cost = previous_abs * avg_entry
            self.portfolio.positions[signal.symbol] = new_qty
            self.portfolio.avg_costs[signal.symbol] = (
                (previous_cost + quantity * fill_price) / new_abs
                if new_abs > 0
                else fill_price
            )
        else:
            closing_qty = quantity
            # Signed current_qty makes the same formula work for long and short:
            # long profits when fill > entry, short profits when fill < entry.
            direction = 1.0 if current_qty > 0 else -1.0
            realized = closing_qty * (fill_price - avg_entry) * direction
            if abs(new_qty) <= 1e-12:
                self.portfolio.positions.pop(signal.symbol, None)
                self.portfolio.avg_costs.pop(signal.symbol, None)
            else:
                self.portfolio.positions[signal.symbol] = new_qty
                # Remaining exposure is still the original side/entry.
                self.portfolio.avg_costs[signal.symbol] = avg_entry

        self.portfolio.realized_pnl_usdt += realized
        self.portfolio.cash_usdt += realized - fee

        return PaperTrade(
            id=str(uuid.uuid4()),
            signal_post_id=signal.post_id,
            symbol=signal.symbol,
            side=signal.side,
            quantity=quantity,
            signal_price=market_price,
            fill_price=fill_price,
            fee_usdt=fee,
            notional_usdt=notional,
        )


# Compatibility name for existing imports; this is now futures-only.
PaperExecutor = FuturesPaperExecutor
