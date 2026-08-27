import re
from dataclasses import dataclass
from datetime import datetime, timezone


NUMBER_PATTERN = re.compile(r'(?<![A-Za-z0-9])\$?(\d+(?:\.\d+)?)(?![A-Za-z0-9])')
ENTRY_PATTERN = re.compile(r'\bentry\b', re.IGNORECASE)
ZONE_PATTERN = re.compile(r'\b(?:buy|sell|long|short)\s*zone\b', re.IGNORECASE)
STOP_TOKENS = re.compile(r'\b(?:target|targets|tp\d*|take[-\s]?profit|stop|stoploss|stop[-\s]?loss|sl|leverage|funding)\b', re.IGNORECASE)
SIDE_ASSET_PRICE_PATTERNS = (
    re.compile(
        r'\b(?:long|short|buy|sell)\b\s*'
        r'(?:[:\-]\s*)?'
        r'(?:[$#]?[A-Za-z][A-Za-z0-9]{1,11}(?:\s*/\s*USDT)?\s*)?'
        r'(?:@|:|=)?\s*\$?(\d+(?:\.\d+)?)(?![\d.])(?!\s*[xX](?:\b|\d))',
        re.IGNORECASE,
    ),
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
    """Extract high-confidence entry prices from common futures signal formats."""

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
    semantic_entry_low: float | None = None,
    semantic_entry_high: float | None = None,
    now: datetime | None = None,
) -> EntryGateResult:
    """Check entry-price proximity after the Threads age gate admitted a post.

    Freshness is intentionally NOT decided here. ``THREADS_MAX_POST_AGE_SECONDS``
    is the sole post-age gate upstream. If the source has a grounded entry, this
    helper can still reject a chase that is too far from that entry. If no source
    entry exists, the post remains eligible for Raeved's derived-plan/market-V
    evaluation rather than being rejected by a second timer.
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

    return EntryGateResult(
        passed=True,
        reason='no_source_entry_use_derived_plan',
        post_age_seconds=round(age_seconds, 3),
    )
