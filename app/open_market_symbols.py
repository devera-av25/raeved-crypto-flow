"""Process-local registry of contracts that still need live mark-price coverage.

Paper positions can be restored from SQLite before the market WebSocket feed is
started. Dynamic symbols discovered during the previous process therefore need
to be re-announced after restart. This registry is deliberately monotonic for
the lifetime of the process: once a contract has backed an open paper lot, it is
cheap and safer to keep its market listener available until the next restart.
"""

_tracked_symbols: set[str] = set()


def track_market_symbol(symbol: str) -> None:
    value = str(symbol or '').strip().upper()
    if value:
        _tracked_symbols.add(value)


def tracked_market_symbols() -> set[str]:
    return set(_tracked_symbols)


def clear_tracked_market_symbols() -> None:
    """Clear the process-local registry (primarily for deterministic tests)."""
    _tracked_symbols.clear()
