import re
from dataclasses import dataclass
from datetime import datetime, timezone


NUMBER_PATTERN = re.compile(r'(?<![A-Za-z0-9])\$?(\d+(?:\.\d+)?)(?![A-Za-z0-9])')
ENTRY_PATTERN = re.compile(r'\bentry\b', re.IGNORECASE)
ZONE_PATTERN = re.compile(r'\b(?:buy|sell|long|short)\s*zone\b', re.IGNORECASE)
STOP_TOKENS = re.compile(r'\b(?:target|targets|tp\d*|take[-\s]?profit|stop|stoploss|stop[-\s]?loss|sl|leverage|funding)\b', re.IGNORECASE)
SIDE_ASSET_PRICE_PATTERNS = (
    # LONG BTC: 60400 / SHORT $ETH @ 2550 / BUY #AIO 0.0464
    re.compile(
        r'\b(?:long|short|buy|sell)\b\s*'
        r'(?:[:\-]\s*)?'
        r'(?:[$#]?[A-Za-z][A-Za-z0-9]{1,11}(?:\s*/\s*USDT)?\s*)?'
        r'(?:@|:|=)?\s*\$?(\d+(?:\.\d+)?)(?![\d.])(?!\s*[xX](?:\b|\d))',
        re.IGNORECASE,
    ),
    # BTC LONG: 60400 / $ETH SHORT @ 2550
    re.compile(
        r'(?:[$#]?[A-Za-z][A-Za-z0-9]{1,11}(?:\s*/\s*USDT)?)\s*'
        r'\b(?:long|short|buy|sell)\b\s*(?:@|:|=)?\s*'
        r'\$?(\d+(?:\.\d+)?)(?![\d.])(?!\s*[xX](?:\b|\d))',
        re.IGNORECASE,
    ),
)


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


def _positive_numbers(text: str) -> list[float]:
    values: list[float] = []
    for raw in NUMBER_PATTERN.findall(text):
        try:
            value = float(raw)
        except ValueError:
            continue
        if value > 0:
            values.append(value)
    return values


def extract_explicit_entry_zone(text: str) -> tuple[float, float] | None:
    """Extract high-confidence entry prices from common futures signal formats.

    Deterministic parsing intentionally handles only formats whose semantics are
    strong enough to trust without guessing: explicit ENTRY labels, BUY/SELL/
    LONG/SHORT zones, and compact side+asset+price shorthand such as
    ``LONG BTC: 60400``. TP/SL/leverage numbers are excluded.
    """

    values: list[float] = []
    lines = str(text or '').splitlines()

    for line in lines:
        match = ENTRY_PATTERN.search(line)
        if match:
            tail = line[match.end():]
            stop = STOP_TOKENS.search(tail)
            if stop:
                tail = tail[:stop.start()]
            if ':' in tail:
                tail = tail.split(':', 1)[1]
            values.extend(_positive_numbers(tail))
            continue

        zone_match = ZONE_PATTERN.search(line)
        if zone_match:
            tail = line[zone_match.end():]
            stop = STOP_TOKENS.search(tail)
            if stop:
                tail = tail[:stop.start()]
            if ':' in tail:
                tail = tail.split(':', 1)[1]
            values.extend(_positive_numbers(tail))
            continue

        # Avoid interpreting lines explicitly describing targets/stops/leverage.
        if STOP_TOKENS.search(line):
            continue
        for pattern in SIDE_ASSET_PRICE_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            try:
                value = float(match.group(1))
            except ValueError:
                continue
            if value > 0:
                values.append(value)
            break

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
    semantic_entry_low: float | None = None,
    semantic_entry_high: float | None = None,
    now: datetime | None = None,
) -> EntryGateResult:
    """Decide whether a paper execution is still close enough to the intended entry.

    Deterministic text extraction is preferred. A grounded LLM trade-plan entry
    may be supplied as a fallback for formats that are semantically clear to the
    model but not covered by the compact parser. The LLM value is only accepted
    after the AI layer has verified that the number literally exists in the post.
    """

    now = now or datetime.now(timezone.utc)
    created = post_created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    age_seconds = max(0.0, (now - created.astimezone(timezone.utc)).total_seconds())

    zone = extract_explicit_entry_zone(text)
    if zone is None and (semantic_entry_low is not None or semantic_entry_high is not None):
        low = semantic_entry_low if semantic_entry_low is not None else semantic_entry_high
        high = semantic_entry_high if semantic_entry_high is not None else semantic_entry_low
        if low is not None and high is not None and low > 0 and high > 0:
            zone = (min(float(low), float(high)), max(float(low), float(high)))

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
