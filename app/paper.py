import re
import uuid
from dataclasses import dataclass, field

from .models import AIAnalysis, PaperTrade, Signal


@dataclass
class PaperPortfolio:
    cash_usdt: float
    positions: dict[str, float] = field(default_factory=dict)
    avg_costs: dict[str, float] = field(default_factory=dict)
    realized_pnl_usdt: float = 0.0

    def equity(self, prices: dict[str, float]) -> float:
        value = self.cash_usdt
        for symbol, qty in self.positions.items():
            value += qty * prices.get(symbol, 0.0)
        return value

    def unrealized_pnl(self, prices: dict[str, float]) -> float:
        pnl = 0.0
        for symbol, qty in self.positions.items():
            price = prices.get(symbol)
            avg_cost = self.avg_costs.get(symbol)
            if price is None or avg_cost is None:
                continue
            pnl += qty * (price - avg_cost)
        return pnl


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
    """Deterministic research scoring. AI classifies; code decides whether to simulate."""

    def __init__(self, min_score: float):
        self.min_score = min_score

    def build(self, post_id: str, username: str, analysis: AIAnalysis) -> list[Signal]:
        if not analysis.relevant or not analysis.assets:
            return []
        # Penalize uncertainty/risk instead of letting model prose decide execution.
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
                side = 'BUY'
            elif analysis.direction == 'bearish':
                side = 'SELL'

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


class PaperExecutor:
    """Simulation only. This module has no exchange client and cannot place real orders."""

    def __init__(
        self,
        starting_cash: float,
        max_position_pct: float,
        max_asset_exposure_pct: float,
        fee_rate: float = 0.001,
        slippage_rate: float = 0.0005,
    ):
        self.portfolio = PaperPortfolio(cash_usdt=starting_cash)
        self.max_position_pct = max_position_pct
        self.max_asset_exposure_pct = max_asset_exposure_pct
        self.fee_rate = fee_rate
        self.slippage_rate = slippage_rate

    def simulate(self, signal: Signal, market_price: float, all_prices: dict[str, float]) -> PaperTrade | None:
        if signal.side == 'NONE' or market_price <= 0:
            return None

        equity = self.portfolio.equity(all_prices)
        current_qty = self.portfolio.positions.get(signal.symbol, 0.0)
        current_value = abs(current_qty * market_price)
        max_asset_value = equity * self.max_asset_exposure_pct
        order_budget = min(equity * self.max_position_pct, max(0.0, max_asset_value - current_value))
        if order_budget <= 0:
            return None

        slip = self.slippage_rate if signal.side == 'BUY' else -self.slippage_rate
        fill_price = market_price * (1 + slip)
        quantity = order_budget / fill_price
        fee = order_budget * self.fee_rate

        if signal.side == 'BUY':
            total_cost = order_budget + fee
            if total_cost > self.portfolio.cash_usdt:
                return None
            previous_cost = current_qty * self.portfolio.avg_costs.get(signal.symbol, 0.0)
            new_qty = current_qty + quantity
            self.portfolio.cash_usdt -= total_cost
            self.portfolio.positions[signal.symbol] = new_qty
            self.portfolio.avg_costs[signal.symbol] = (previous_cost + total_cost) / new_qty
        else:
            # Paper SELL is spot-only in MVP: never creates a short position.
            sell_qty = min(max(current_qty, 0.0), quantity)
            if sell_qty <= 0:
                return None
            quantity = sell_qty
            proceeds = quantity * fill_price
            fee = proceeds * self.fee_rate
            avg_cost = self.portfolio.avg_costs.get(signal.symbol, 0.0)
            self.portfolio.realized_pnl_usdt += proceeds - fee - (quantity * avg_cost)
            self.portfolio.cash_usdt += proceeds - fee
            remaining = current_qty - quantity
            if remaining <= 1e-12:
                self.portfolio.positions.pop(signal.symbol, None)
                self.portfolio.avg_costs.pop(signal.symbol, None)
            else:
                self.portfolio.positions[signal.symbol] = remaining
            order_budget = proceeds

        return PaperTrade(
            id=str(uuid.uuid4()),
            signal_post_id=signal.post_id,
            symbol=signal.symbol,
            side=signal.side,
            quantity=quantity,
            signal_price=market_price,
            fill_price=fill_price,
            fee_usdt=fee,
            notional_usdt=order_budget,
        )
