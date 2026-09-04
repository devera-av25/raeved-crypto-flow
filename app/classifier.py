from __future__ import annotations

from .models import TradePlanExtraction


SIGNAL_CLASSES = ('A', 'B', 'C', 'D', 'E')


def classify_signal(plan: TradePlanExtraction) -> str:
    """Classify source-authored signal completeness without market inference.

    A: complete exact/discrete entry + TP + SL
    B: complete continuous entry range/zone + TP + SL
    C: exactly one of entry, TP or SL is missing
    D: two or more are missing, except explicit market-now calls
    E: explicit market-now call with no numeric Entry/TP/SL

    Binance prices never participate in this classification.
    """

    has_entry = bool(plan.entries) or plan.entry_low is not None or plan.entry_high is not None
    has_tp = bool(plan.targets)
    has_sl = plan.stop_loss is not None

    if plan.entry_kind == 'market_now' and not has_entry and not has_tp and not has_sl:
        return 'E'

    missing = int(not has_entry) + int(not has_tp) + int(not has_sl)
    if missing == 1:
        return 'C'
    if missing >= 2:
        return 'D'

    is_continuous_range = (
        plan.entry_kind in {'entry_zone', 'buy_sell_zone'}
        and plan.entry_low is not None
        and plan.entry_high is not None
        and plan.entry_low != plan.entry_high
    )
    return 'B' if is_continuous_range else 'A'
