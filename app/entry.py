import re
from dataclasses import dataclass
from datetime import datetime, timezone


NUMBER_PATTERN = re.compile(r'(?<![A-Za-z0-9])\$?(\d+(?:\.\d+)?)(?![A-Za-z0-9])')
ENTRY_PATTERN = re.compile(r'\bentry\b', re.IGNORECASE)
STOP_TOKENS = re.compile(r'\b(?:target|targets|tp\d*|take[-\s]?profit|stop|stoploss|stop[-\s]?loss|sl|leverage|funding)\b', re.IGNORECASE)


@dataclass(frozen=True)
class EntryGateResult:
    passed: bool
    reason: str
    entry_low: float | None = None
    entry_high: float | None = None
    distance_pct: float | None = None
    post_age_seconds: float = 0.0

    @property
    def has_explicit_entry(self) -> bool:
        return self.entry_low is not None and self.entry_high is not None


def extract_explicit_entry_zone(text: str) -> tuple[float, float] | None:
    """Extract explicitly labelled entry prices from common signal formats.

    Only numbers appearing after an ``entry`` label are considered. This avoids
    treating leverage, targets, stop losses, percentages, or unrelated prices
    elsewhere in a post as execution entries.
    """

    values: list[float] = []
    for line in str(text or '').splitlines():
        match = ENTRY_PATTERN.search(line)
        if not match:
            continue

        tail = line[match.end():]
        stop = STOP_TOKENS.search(tail)
        if stop:
            tail = tail[:stop.start()]

        # Labels such as "ENTRY PRICE:" and "ENTRY Zone:" are common. When a
        # colon exists, only parse what follows it so words/ordinals in the
        # label cannot become accidental prices.
        if ':' in tail:
            tail = tail.split(':', 1)[1]

        for raw in NUMBER_PATTERN.findall(tail):
            try:
                value = float(raw)
            except ValueError:
                continue
            if value > 0:
                values.append(value)

    if not values:
        return None
    return min(values), max(values)


def distance_to_entry_zone_pct(current_price: float, low: float, high: float) -> float:
    if current_price <= 0 or low <= 0 or high <= 0:
        return float('inf')
    low, high = min(low, high), max(low, high)
    if low <= current_price <= high:
        return 0.0
    if current_price < low:
        return ((low - current_price) / low) * 100.0
    return ((current_price - high) / high) * 100.0


def validate_entry_gate(
    text: str,
    post_created_at: datetime,
    current_price: float,
    *,
    max_entry_deviation_pct: float,
    no_entry_max_age_seconds: int,
    now: datetime | None = None,
) -> EntryGateResult:
    """Decide whether a paper execution is still close enough to the intended entry.

    Posts may be ingested for a broad research window (for example one hour).
    Execution remains conservative:
    - explicit entry/entry-zone posts may execute only while current price is
      within the configured distance of that zone;
    - posts with no explicit entry are only executable while still very fresh.

    Research observation is unaffected by this result.
    """

    now = now or datetime.now(timezone.utc)
    created = post_created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    age_seconds = max(0.0, (now - created.astimezone(timezone.utc)).total_seconds())

    zone = extract_explicit_entry_zone(text)
    if zone:
        low, high = zone
        distance = distance_to_entry_zone_pct(current_price, low, high)
        max_pct_points = max(0.0, float(max_entry_deviation_pct)) * 100.0
        passed = distance <= max_pct_points
        return EntryGateResult(
            passed=passed,
            reason='entry_within_tolerance' if passed else 'entry_too_far_from_market',
            entry_low=low,
            entry_high=high,
            distance_pct=round(distance, 6),
            post_age_seconds=round(age_seconds, 3),
        )

    fresh_enough = age_seconds <= max(0, int(no_entry_max_age_seconds))
    return EntryGateResult(
        passed=fresh_enough,
        reason='fresh_without_explicit_entry' if fresh_enough else 'stale_without_explicit_entry',
        post_age_seconds=round(age_seconds, 3),
    )
