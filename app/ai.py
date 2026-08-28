import json
import re

import httpx

from .models import AIAnalysis, EvidenceSnippet, ImageEvidence, Signal, SignalEvidence, SocialPost, TradePlanExtraction


# Only these semantic classes are allowed to become rows in signal analytics.
# `market_analysis` remains useful LLM context, but it is intentionally not a
# signal unless the model can identify a fresh directional call or trade setup.
CURRENT_SIGNAL_EVENT_TYPES = {
    'new_trade_setup',
    'trade_signal',
    'directional_call',
}
TERMINAL_SIGNAL_EVENT_TYPES = {'position_closed', 'invalidation'}


SYSTEM_PROMPT = '''You are a low-latency crypto FUTURES signal interpreter for PAPER-TRADING RESEARCH ONLY.
Return JSON only. Do not recommend position sizes, choose Raeved leverage, or execute trades.

Your job is to understand messy human-written futures posts and convert their meaning into structured data. Authors use inconsistent formats. Interpret semantics and context, not only exact keywords.

Raeved only wants NEW/CURRENT trade opportunities in its signal table. Historical results, profit screenshots, bragging, promotional performance posts, questions, lifecycle updates, and references to an earlier signal are NOT new signals. Be deliberately conservative about calling something a fresh signal.

Return one JSON object containing ALL of these keys:
- relevant: boolean
- assets: array of explicitly mentioned crypto assets, using canonical tickers where possible
- event_type: one of new_trade_setup, directional_call, market_analysis, trade_update, take_profit_update, stop_loss_update, position_closed, invalidation, prior_signal_reference, historical_result, performance_promo, question, unrelated, other
- direction: bullish, bearish, or neutral
- impact: number from 0 to 1
- confidence: number from 0 to 1
- urgency: number from 0 to 1
- risk: number from 0 to 1
- requires_verification: boolean
- trade_plan: object containing entries, entry_low, entry_high, entry_kind, targets, stop_loss, source_leverage_min, source_leverage_max, margin_mode

SOURCE-QUALITY DIMENSIONS — estimate these independently from the actual post. NEVER copy placeholder/default numbers:
- confidence = how certain you are that you correctly understood the author's asset, direction and intent. This is semantic interpretation confidence, not a prediction that the trade will win.
- impact = how explicit and meaningful the CURRENT directional/trading intent is. A clear command/call such as "LONG BTC NOW", "short TAC", or a clearly prospective fresh call may have high impact even when Entry/TP/SL are absent. Historical results, old references, lifecycle updates, questions, vague chatter and promotional posts are low impact as NEW signals.
- urgency = how time-sensitive the author's CURRENT directional instruction is. "now", "market", immediate entries and active breakout triggers are high; broad analysis is lower.
- risk = SEMANTIC INTERPRETATION RISK ONLY: contradictory wording, unclear direction, uncertain asset-price association, ambiguous ownership of levels, multiple assets with unclear mapping, or uncertainty whether the post is a new call vs an old/update post. Missing Entry, TP or SL by itself is NOT semantic risk.
- requires_verification=true only when the meaning itself is uncertain or extracted facts cannot be safely associated with the intended asset/setup. Do NOT require verification merely because Entry/TP/SL are absent.
- Plan completeness is deliberately separate from source quality. Raeved deterministically derives missing Entry/TP/SL from Binance after detection. Therefore NEVER lower confidence/impact or raise risk solely because one or more of Entry/TP/SL are missing.
- Use the full 0..1 range meaningfully. Do NOT return all zeros merely because the JSON schema contains numeric fields. Exact 0 or 1 should be rare and justified.

FRESH-SIGNAL GATE — this classification is critical:
- new_trade_setup = a NEW/CURRENT position/setup the reader could reasonably act on now: explicit entry/zone/ladder, market-now command, copy-my-trade/current-trade disclosure with active levels, or equivalent fresh setup.
- directional_call = a NEW/CURRENT directional instruction/opportunity such as "LONG BTC now", "short BTC", "BTC long", or a clearly prospective call such as "BTC breaking out; expecting another leg higher". It can omit Entry/TP/SL because Raeved can derive them.
- market_analysis = commentary/analysis without a sufficiently clear fresh trade call. It is research context, NOT a proper signal.
- prior_signal_reference = the text points backward to an earlier call, e.g. "I told you to long BTC", "as I said earlier", "called this yesterday", "remember my BTC long". Do NOT treat that follow-up as a new signal. Raeved may already have the original recent signal in its research window.
- historical_result = reports a result already achieved, e.g. "+740%", "trade won", "called it", "printed", "target smashed", or a profit/result screenshot reference without a fresh independent entry instruction.
- performance_promo = promotional/bragging performance content such as "$ARIA +60% explosion after +90% BMT; want the next chart? follow/like". Named assets and gains do not make it a fresh signal.
- question = a question rather than an instruction/call, e.g. "Is BTC crashing now?". A question mark alone is not decisive; classify by meaning.
- trade_update/take_profit_update/stop_loss_update/position_closed/invalidation = lifecycle context for an existing trade, never a new signal by itself.
- If a post references an old call BUT ALSO contains an independent fresh instruction such as "I told you BTC would run — LONG BTC again NOW", classify the fresh instruction as new_trade_setup/directional_call.
- Do not infer anything from an attached image. Raeved has no image understanding in this pipeline. Judge only the available text. "I told you to long BTC" plus an unseen trade screenshot is a prior_signal_reference, not a new signal. "LONG BTC NOW — setup in image" is a fresh directional call because the text itself is sufficient.

DIRECTION RULES:
- Explicit LONG/BUY language for a named asset is bullish. Explicit SHORT/SELL language for a named asset is bearish.
- A complete price geometry may imply direction even without the literal word LONG/SHORT: if entry is 75000, TP is below entry (e.g. 67000), and SL is above entry (e.g. 79000), that geometry is SHORT/bearish. Conversely TP above entry and SL below entry implies LONG/bullish.
- A lone "BTC ENTRY: 75000" or "copy my BTC trade @75k" can be a fresh signal-like setup, but direction is genuinely unknown unless other text or TP/SL geometry establishes it. Return direction=neutral and requires_verification=true rather than guessing.
- "I traded BTC entry 75k, TP 67k, SL 79k" can represent a current disclosed setup if nothing says it is finished/historical; the TP/SL geometry implies SHORT. If the text says it already won/closed/hit targets, classify it as historical/lifecycle instead.

TRADE-PLAN RULES:
- assets may contain ONLY crypto assets explicitly present in the source text. Prefer canonical tickers: Bitcoin -> BTC, Ethereum -> ETH, Solana -> SOL, Dogecoin -> DOGE.
- Never invent an asset, price, target, stop, leverage, or margin mode.
- Authors may use either decimal dots or decimal commas. Interpret localized prices such as 0,0476 as 0.0476, 0,00437 as 0.00437, and ranges such as 0,0476-0,0482 as 0.0476..0.0482. Return JSON numeric values using normal decimal dots.
- ``entries`` is ONLY for discrete scale-in/ladder entry prices explicitly authored by the source, for example "Entry Price: 1) 0.8354 2) 0.8100". Preserve their authored order. For such posts set entry_kind="entry_ladder", entries=[...], and set entry_low=min(entries), entry_high=max(entries).
- For a normal single entry or continuous entry zone, leave entries=[] and use entry_low/entry_high normally.
- A single price attached directly to a side+asset shorthand is an entry even when the word ENTRY is absent. Example: "LONG BTC: 60400" means BTC bullish with entry_low=60400, entry_high=60400, entry_kind="side_price_shorthand".
- Likewise "BTC SHORT @ 61250" is a short entry, not a target.
- An immediate instruction such as "LONG BTC NOW!", "SHORT ETH now", "buy SOL now", or an equally explicit side+asset command to enter at market immediately has no numeric source entry. Set entries=[], entry_low=null, entry_high=null, entry_kind="market_now". Do not invent the current price; Raeved obtains Binance futures prices separately.
- "BUY ZONE", "SELL ZONE", "LONG ZONE", and "SHORT ZONE" values are entry zones when clearly tied to the asset.
- Explicit "ENTRY", "ENTRY PRICE", or "ENTRY ZONE" values are entries.
- "above"/"below" breakout levels are triggers, not ordinary entries; use entry_kind="trigger" only when the post clearly describes a trigger.
- TP/target/take-profit numbers belong in targets, never in entry.
- SL/stop/stop-loss belongs in stop_loss, never in entry.
- Leverage such as 25x-50x is source metadata only. Put it in source_leverage_min/max; Raeved will not automatically use it.
- Cross/isolated is source metadata only.
- trade_plan.entry_kind must be one of explicit_entry, entry_zone, entry_ladder, buy_sell_zone, side_price_shorthand, market_now, trigger, none.
- trade_plan.margin_mode must be cross, isolated, or unspecified.
- If there are multiple assets and it is unclear which prices belong to which one, leave trade_plan price fields empty and set requires_verification=true.
- If uncertain about interpretation, lower confidence, raise risk, and set requires_verification=true instead of guessing.

Examples:
1) "LONG BTC: 60400" -> new_trade_setup, BTC bullish, entry 60400, fresh signal.
2) "LONG BTC NOW!" -> new_trade_setup, BTC bullish, market_now, fresh signal even without TP/SL.
3) "SHORT BTC" -> directional_call, BTC bearish, fresh signal; missing plan values are allowed.
4) "BTC ENTRY: 75000" -> new_trade_setup, BTC neutral, entry 75000, requires_verification=true because side is unknown; do not invent LONG/SHORT.
5) "Long BTC entry 75000" -> new_trade_setup, BTC bullish, entry 75000.
6) "Feel free to copy my trade: BTC @75k" -> new_trade_setup, BTC neutral unless other text/levels establish direction; requires verification rather than guessing.
7) "I traded BTC entry 75k, TP 67k, SL 79k" -> new_trade_setup, BTC bearish because TP below entry and SL above entry, unless the surrounding text clearly says this is already finished/historical.
8) "#AIO/USDT BUY (LONG) | Entry: 0.4640 | TP1 0.4730 | TP2 0.4920 | SL 0.4350 | Cross 25x-50x" -> new_trade_setup, AIO bullish.
9) "UNBELIEVABLE ONG +740%" -> historical_result or performance_promo, NOT a new signal.
10) "$ARIA 60% explosion. This comes after 90% BMT & 35% TLM. WANT THE NEXT BEST CHART? LIKE AND FOLLOW" -> performance_promo, NOT a new signal.
11) "Is BTC crashing now?" -> question, BTC neutral, NOT a signal.
12) "I told you to long BTC" -> prior_signal_reference, NOT a new signal. Do not infer the unseen image.
13) "I told you to long BTC — LONG BTC AGAIN NOW" -> new_trade_setup/directional_call because the second clause is a fresh independent instruction.
14) "$ETH reversal update, first target reached" -> take_profit_update/trade_update, NOT a new signal.
15) "BTR LONG position closed successfully" -> position_closed, NOT a new signal.
'''

ASSET_ALIASES = {
    'BTC': ('bitcoin',),
    'ETH': ('ethereum',),
    'SOL': ('solana',),
    'DOGE': ('dogecoin',),
}
CANONICAL_ASSET_NAMES = {
    'BITCOIN': 'BTC',
    'ETHEREUM': 'ETH',
    'SOLANA': 'SOL',
    'DOGECOIN': 'DOGE',
}
# Capture one human-formatted numeric token and normalize it below. The token
# must end in a digit so sentence punctuation is never mistaken for a decimal
# separator (for example "TP 0,0525.").
NUMBER_PATTERN = re.compile(r'(?<![A-Za-z0-9])\$?(\d(?:[\d.,]*\d)?)(?![A-Za-z0-9])')
LEVERAGE_PATTERN = re.compile(r'(?<![\d.,])(\d+(?:[.,]\d+)?)\s*[xX]\b')
ENTRY_WORDS = re.compile(r'\b(?:entry|buy\s*zone|sell\s*zone|long\s*zone|short\s*zone)\b', re.IGNORECASE)
IMMEDIATE_ENTRY_WORDS = re.compile(r'\b(?:now|right\s+now|at\s+market|market\s+now)\b', re.IGNORECASE)
EXCLUDE_SHORTHAND_WORDS = re.compile(r'\b(?:target|targets|tp\d*|take[-\s]?profit|stop|stoploss|stop[-\s]?loss|sl|leverage)\b', re.IGNORECASE)
SECTION_STOP_WORDS = re.compile(r'\b(?:target|targets|tp\d*|take[-\s]?profit|stop|stoploss|stop[-\s]?loss|sl|leverage|margin)\b', re.IGNORECASE)
TARGET_WORDS = re.compile(r'\b(?:target|targets|tp\d*|take[-\s]?profit)\b', re.IGNORECASE)
STOP_LOSS_WORDS = re.compile(r'\b(?:stop|stoploss|stop[-\s]?loss|sl)\b', re.IGNORECASE)


def _normalize_asset_label(value: str) -> str:
    asset = str(value or '').strip().upper().lstrip('$#')
    asset = re.sub(r'\s+', '', asset)
    if asset.endswith('/USDT'):
        asset = asset[:-5]
    elif asset.endswith('USDT') and len(asset) > 4:
        asset = asset[:-4]
    asset = re.sub(r'[^A-Z0-9]', '', asset)
    return CANONICAL_ASSET_NAMES.get(asset, asset)


def _asset_is_explicitly_mentioned(asset: str, text: str) -> bool:
    if not asset:
        return False

    for alias in ASSET_ALIASES.get(asset, ()):
        if re.search(rf'\b{re.escape(alias)}\b', text, re.IGNORECASE):
            return True

    escaped = re.escape(asset)
    if re.search(rf'[$#]{escaped}\b', text, re.IGNORECASE):
        return True
    if re.search(rf'\b{escaped}\s*/\s*USDT\b', text, re.IGNORECASE):
        return True
    if re.search(rf'\b{escaped}USDT\b', text, re.IGNORECASE):
        return True

    return bool(re.search(rf'(?<![A-Z0-9]){escaped}(?![A-Z0-9])', text))


def _parse_human_number(raw: str) -> float | None:
    """Parse decimal-dot/comma prices while preserving common thousands forms."""

    token = str(raw or '').strip().replace('$', '')
    if not token or not any(char.isdigit() for char in token):
        return None

    comma_count = token.count(',')
    dot_count = token.count('.')

    if comma_count and dot_count:
        if token.rfind(',') > token.rfind('.'):
            token = token.replace('.', '').replace(',', '.')
        else:
            token = token.replace(',', '')
    elif comma_count:
        if comma_count > 1:
            groups = token.split(',')
            if all(len(group) == 3 for group in groups[1:]):
                token = ''.join(groups)
            else:
                token = ''.join(groups[:-1]) + '.' + groups[-1]
        else:
            left, right = token.split(',', 1)
            if left == '0' or len(right) != 3:
                token = left + '.' + right
            else:
                token = left + right
    elif dot_count > 1:
        groups = token.split('.')
        if all(len(group) == 3 for group in groups[1:]):
            token = ''.join(groups)

    try:
        value = float(token)
    except ValueError:
        return None
    return value if value >= 0 else None


def _all_numbers(text: str) -> list[float]:
    result = []
    for raw in NUMBER_PATTERN.findall(text):
        value = _parse_human_number(raw)
        if value is not None:
            result.append(value)
    return result


def _number_present(value: float | None, numbers: list[float]) -> bool:
    if value is None:
        return False
    value = float(value)
    tolerance = max(abs(value) * 1e-9, 1e-12)
    return any(abs(candidate - value) <= tolerance for candidate in numbers)


def _asset_pattern(asset: str) -> re.Pattern:
    escaped_asset = re.escape(asset)
    aliases = [escaped_asset] + [re.escape(alias) for alias in ASSET_ALIASES.get(asset, ())]
    return re.compile(
        rf'(?:[$#]?\b(?:{"|".join(aliases)})\b(?:\s*/\s*USDT)?|\b{escaped_asset}USDT\b)',
        re.IGNORECASE,
    )


def _entry_semantically_supported(text: str, asset: str, values: list[float]) -> bool:
    if not values:
        return False
    asset_pattern = _asset_pattern(asset)
    side_pattern = re.compile(r'\b(?:long|short|buy|sell)\b', re.IGNORECASE)

    for line in str(text or '').splitlines():
        line_numbers = _all_numbers(line)
        if not line_numbers:
            continue
        if not any(_number_present(value, line_numbers) for value in values):
            continue

        if ENTRY_WORDS.search(line):
            return True

        if side_pattern.search(line) and asset_pattern.search(line) and not EXCLUDE_SHORTHAND_WORDS.search(line):
            return True

    return False


def _entry_section_supports_values(text: str, values: list[float]) -> bool:
    """Verify ladder values that may appear on lines following ``Entry Price``."""

    if not values:
        return False
    found: set[int] = set()
    active = False
    for line in str(text or '').splitlines():
        has_entry_label = bool(ENTRY_WORDS.search(line))
        if has_entry_label:
            active = True
        elif active and SECTION_STOP_WORDS.search(line):
            active = False
            continue
        if not active:
            continue
        line_numbers = _all_numbers(line)
        for index, value in enumerate(values):
            if _number_present(value, line_numbers):
                found.add(index)
    return len(found) == len(values)


def _market_now_semantically_supported(text: str, asset: str) -> bool:
    """Ground an LLM market-now interpretation without deciding semantics via regex."""

    asset_pattern = _asset_pattern(asset)
    side_pattern = re.compile(r'\b(?:long|short|buy|sell)\b', re.IGNORECASE)
    for line in str(text or '').splitlines():
        if (
            asset_pattern.search(line)
            and side_pattern.search(line)
            and IMMEDIATE_ENTRY_WORDS.search(line)
            and not EXCLUDE_SHORTHAND_WORDS.search(line)
        ):
            return True
    return False


def _labeled_values_supported(text: str, values: list[float], label: re.Pattern) -> bool:
    """Require each retained target/stop value to appear in its labeled section."""
    if not values:
        return False
    found: set[int] = set()
    active = False
    for line in str(text or '').splitlines():
        if label.search(line):
            active = True
        elif active and SECTION_STOP_WORDS.search(line):
            active = False
        if not active:
            continue
        line_numbers = _all_numbers(line)
        for index, value in enumerate(values):
            if _number_present(value, line_numbers):
                found.add(index)
    return len(found) == len(values)


def ground_analysis_assets(analysis: AIAnalysis, post: SocialPost) -> AIAnalysis:
    grounded: list[str] = []
    seen: set[str] = set()
    for raw_asset in analysis.assets:
        asset = _normalize_asset_label(raw_asset)
        if not asset or asset in seen:
            continue
        if _asset_is_explicitly_mentioned(asset, post.text):
            grounded.append(asset)
            seen.add(asset)

    analysis.assets = grounded
    return analysis


def normalize_score_dimensions(analysis: AIAnalysis) -> AIAnalysis:
    """Reject the old all-zero placeholder pattern as a usable trade score."""

    if not analysis.relevant:
        return analysis
    values = (
        float(analysis.confidence),
        float(analysis.impact),
        float(analysis.urgency),
        float(analysis.risk),
    )
    if all(value == 0.0 for value in values):
        analysis.risk = 1.0
        analysis.requires_verification = True
    return analysis


def ground_trade_plan(analysis: AIAnalysis, post: SocialPost) -> AIAnalysis:
    """Verify model-extracted trade-plan values against the literal post text."""

    plan = analysis.trade_plan
    numbers = _all_numbers(post.text)

    if len(analysis.assets) != 1:
        analysis.trade_plan = TradePlanExtraction()
        if len(analysis.assets) > 1:
            analysis.requires_verification = True
        return analysis

    asset = analysis.assets[0]

    entries: list[float] = []
    for value in plan.entries:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if numeric <= 0 or not _number_present(numeric, numbers) or numeric in entries:
            continue
        entries.append(numeric)
    if entries and not _entry_section_supports_values(post.text, entries):
        entries = []

    low = plan.entry_low
    high = plan.entry_high
    if low is None and high is not None:
        low = high
    if high is None and low is not None:
        high = low

    if plan.entry_kind == 'market_now' and _market_now_semantically_supported(post.text, asset):
        entries = []
        low = high = None
        entry_kind = 'market_now'
    elif entries:
        low, high = min(entries), max(entries)
        entry_kind = 'entry_ladder' if len(entries) > 1 else 'explicit_entry'
    else:
        entry_values = [value for value in (low, high) if value is not None]
        entry_valid = (
            bool(entry_values)
            and all(_number_present(value, numbers) for value in entry_values)
            and (
                _entry_semantically_supported(post.text, asset, entry_values)
                or _entry_section_supports_values(post.text, entry_values)
            )
        )
        if not entry_valid:
            low = high = None
            entry_kind = 'none'
        else:
            low, high = min(float(low), float(high)), max(float(low), float(high))
            entry_kind = plan.entry_kind if plan.entry_kind != 'none' else 'explicit_entry'

    raw_targets = []
    for value in plan.targets:
        if value > 0 and _number_present(value, numbers) and value not in raw_targets:
            raw_targets.append(float(value))
    targets = raw_targets if _labeled_values_supported(post.text, raw_targets, TARGET_WORDS) else []

    raw_stop = float(plan.stop_loss) if _number_present(plan.stop_loss, numbers) else None
    stop_loss = raw_stop if _labeled_values_supported(post.text, [raw_stop] if raw_stop else [], STOP_LOSS_WORDS) else None

    leverage_values = []
    for raw in LEVERAGE_PATTERN.findall(post.text):
        numeric = _parse_human_number(raw)
        if numeric is not None:
            leverage_values.append(numeric)
    lev_min = float(plan.source_leverage_min) if _number_present(plan.source_leverage_min, leverage_values) else None
    lev_max = float(plan.source_leverage_max) if _number_present(plan.source_leverage_max, leverage_values) else None
    if lev_min is None and lev_max is not None:
        lev_min = lev_max
    if lev_max is None and lev_min is not None:
        lev_max = lev_min
    if lev_min is not None and lev_max is not None:
        lev_min, lev_max = min(lev_min, lev_max), max(lev_min, lev_max)

    text_lower = post.text.lower()
    margin_mode = 'unspecified'
    if plan.margin_mode == 'cross' and 'cross' in text_lower:
        margin_mode = 'cross'
    elif plan.margin_mode == 'isolated' and 'isolated' in text_lower:
        margin_mode = 'isolated'

    analysis.trade_plan = TradePlanExtraction(
        entries=entries,
        entry_low=low,
        entry_high=high,
        entry_kind=entry_kind,
        targets=targets,
        stop_loss=stop_loss,
        source_leverage_min=lev_min,
        source_leverage_max=lev_max,
        margin_mode=margin_mode,
    )
    return analysis


def infer_direction_from_trade_plan(analysis: AIAnalysis) -> AIAnalysis:
    """Infer LONG/SHORT only from unambiguous grounded TP/SL geometry.

    This is deterministic verification over prices the LLM already extracted and
    Raeved grounded against the literal post. It never infers semantics from a
    keyword pattern and never guesses when the geometry is incomplete/mixed.
    """

    if analysis.direction != 'neutral' or analysis.event_type != 'new_trade_setup':
        return analysis
    plan = analysis.trade_plan
    if plan.entry_low is None or plan.entry_high is None or not plan.targets or plan.stop_loss is None:
        return analysis

    entry = (float(plan.entry_low) + float(plan.entry_high)) / 2.0
    targets = [float(value) for value in plan.targets if float(value) > 0]
    stop = float(plan.stop_loss)
    if not targets or entry <= 0 or stop <= 0:
        return analysis

    if all(target < entry for target in targets) and stop > entry:
        analysis.direction = 'bearish'
    elif all(target > entry for target in targets) and stop < entry:
        analysis.direction = 'bullish'
    else:
        return analysis

    analysis.requires_verification = False
    return analysis


def is_current_signal_candidate(analysis: AIAnalysis) -> bool:
    """Whether this interpretation is allowed into signal/outcome analytics."""

    return bool(
        analysis.relevant
        and analysis.assets
        and analysis.event_type in CURRENT_SIGNAL_EVENT_TYPES
    )


def should_cancel_prior_signal(analysis: AIAnalysis) -> bool:
    """Only explicit terminal lifecycle events cancel a monitored prior setup."""

    return bool(analysis.assets and analysis.event_type in TERMINAL_SIGNAL_EVENT_TYPES)


def build_signal_evidence(post: SocialPost, signal: Signal, image: list[ImageEvidence] | None = None) -> SignalEvidence:
    """Attach literal provenance without treating an LLM explanation as proof."""
    text = post.text or ''

    def snippets(claim: str, pattern: re.Pattern, limit: int = 3) -> list[EvidenceSnippet]:
        return [
            EvidenceSnippet(claim=claim, text=match.group(0), start=match.start(), end=match.end())
            for match in list(pattern.finditer(text))[:limit]
        ]

    asset = _normalize_asset_label(signal.symbol)
    asset_pattern = _asset_pattern(asset)
    direction_word = 'long|buy' if signal.side == 'LONG' else 'short|sell' if signal.side == 'SHORT' else ''
    direction_pattern = re.compile(rf'\b(?:{direction_word})\b', re.IGNORECASE) if direction_word else re.compile(r'(?!x)x')
    plan_pattern = re.compile(r'\b(?:entry|target|targets|tp\d*|take[-\s]?profit|stop(?:[-\s]?loss)?|sl)\b[^\n]{0,80}', re.IGNORECASE)
    return SignalEvidence(
        asset=snippets('asset', asset_pattern),
        direction=snippets('direction', direction_pattern),
        plan=snippets('trade_plan', plan_pattern),
        image=list(image or []),
    )


class DeepSeekAnalyzer:
    def __init__(self, api_key: str, base_url: str, model: str):
        self.api_key = api_key
        self.base_url = base_url.rstrip('/')
        self.model = model
        self.client = httpx.AsyncClient(timeout=8.0)

    async def analyze(self, post: SocialPost, image_evidence: str = '') -> AIAnalysis:
        if not self.api_key:
            return AIAnalysis(relevant=False, confidence=0, risk=1, requires_verification=True)

        payload = {
            'model': self.model,
            'messages': [
                {'role': 'system', 'content': SYSTEM_PROMPT},
                {'role': 'user', 'content': f'Interpret this futures-oriented post as structured JSON:\nAuthor: @{post.username}\nPost: {post.text}\n{image_evidence}'},
            ],
            'thinking': {'type': 'disabled'},
            'response_format': {'type': 'json_object'},
            'temperature': 0,
            'max_tokens': 560,
        }
        response = await self.client.post(
            f'{self.base_url}/v1/chat/completions',
            headers={'Authorization': f'Bearer {self.api_key}', 'Content-Type': 'application/json'},
            json=payload,
        )
        response.raise_for_status()
        content = response.json()['choices'][0]['message']['content']
        analysis = AIAnalysis.model_validate(json.loads(content))
        analysis = normalize_score_dimensions(analysis)
        grounded_post = post.model_copy(update={'text': f'{post.text}\n{image_evidence}' if image_evidence else post.text})
        analysis = ground_analysis_assets(analysis, grounded_post)
        analysis = ground_trade_plan(analysis, grounded_post)
        return infer_direction_from_trade_plan(analysis)

    async def close(self) -> None:
        await self.client.aclose()
