import json
import re

import httpx

from .models import AIAnalysis, SocialPost, TradePlanExtraction

SYSTEM_PROMPT = '''You are a low-latency crypto FUTURES signal interpreter for PAPER-TRADING RESEARCH ONLY.
Return JSON only. Do not recommend position sizes, choose Raeved leverage, or execute trades.

Your job is to understand messy human-written futures calls and convert them into structured data. Authors use many inconsistent formats. Interpret the meaning, not only exact keywords.

Return this JSON shape exactly:
{"relevant":true,"assets":["BTC"],"event_type":"trade_signal","direction":"bullish","impact":0.0,"confidence":0.0,"urgency":0.0,"risk":0.0,"requires_verification":false,"trade_plan":{"entry_low":null,"entry_high":null,"entry_kind":"none","targets":[],"stop_loss":null,"source_leverage_min":null,"source_leverage_max":null,"margin_mode":"unspecified"}}

Rules:
- All impact/confidence/urgency/risk values are 0..1.
- direction must be bullish, bearish, or neutral.
- Explicit LONG/BUY language for a named asset is bullish. Explicit SHORT/SELL language for a named asset is bearish.
- assets may contain ONLY crypto assets explicitly present in the source text. Prefer canonical tickers: Bitcoin -> BTC, Ethereum -> ETH, Solana -> SOL, Dogecoin -> DOGE.
- Never invent an asset, price, target, stop, leverage, or margin mode.
- A single price attached directly to a side+asset shorthand is an entry even when the word ENTRY is absent. Example: "LONG BTC: 60400" means BTC bullish with entry_low=60400, entry_high=60400, entry_kind="side_price_shorthand".
- Likewise "BTC SHORT @ 61250" is a short entry, not a target.
- An immediate instruction such as "LONG BTC NOW!", "SHORT ETH now", "buy SOL now", or an equally explicit side+asset command to enter at market immediately has no numeric source entry. Set entry_low=null, entry_high=null, entry_kind="market_now". Do not invent the current price; Raeved will obtain the historical Binance futures price at the post timestamp separately.
- "BUY ZONE", "SELL ZONE", "LONG ZONE", and "SHORT ZONE" values are entry zones when clearly tied to the asset.
- Explicit "ENTRY", "ENTRY PRICE", or "ENTRY ZONE" values are entries.
- "above"/"below" breakout levels are triggers, not ordinary entries; use entry_kind="trigger" only when the post clearly describes a trigger.
- TP/target/take-profit numbers belong in targets, never in entry.
- SL/stop/stop-loss belongs in stop_loss, never in entry.
- Leverage such as 25x-50x is source metadata only. Put it in source_leverage_min/max; Raeved will not automatically use it.
- Cross/isolated is source metadata only.
- If there are multiple assets and it is unclear which prices belong to which one, leave trade_plan price fields empty and set requires_verification=true.
- If uncertain about interpretation, lower confidence and set requires_verification=true instead of guessing.

Examples:
1) "LONG BTC: 60400" -> asset BTC, bullish, entry 60400..60400, side_price_shorthand.
2) "LONG BTC NOW!" -> asset BTC, bullish, entry_low null, entry_high null, market_now.
3) "#AIO/USDT BUY (LONG) | Entry: 0.4640 | TP1 0.4730 | TP2 0.4920 | SL 0.4350 | Cross 25x-50x" -> AIO bullish, entry 0.4640, targets [0.4730,0.4920], stop 0.4350, leverage 25..50, cross.
4) "#BICO LONG SETUP | BUY ZONE $0.022 | TARGETS $0.025 -> $0.035 | STOP $0.017" -> BICO bullish, entry 0.022, targets [0.025,0.035], stop 0.017, buy_sell_zone.
5) "$ETH reversal update, first target reached" -> ETH may be relevant/bullish context, but do NOT invent an entry if no entry is stated.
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
NUMBER_PATTERN = re.compile(r'(?<![A-Za-z0-9])\$?(\d+(?:\.\d+)?)(?![A-Za-z0-9])')
LEVERAGE_PATTERN = re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s*[xX]\b')
ENTRY_WORDS = re.compile(r'\b(?:entry|buy\s*zone|sell\s*zone|long\s*zone|short\s*zone)\b', re.IGNORECASE)
IMMEDIATE_ENTRY_WORDS = re.compile(r'\b(?:now|right\s+now|at\s+market|market\s+now)\b', re.IGNORECASE)
EXCLUDE_SHORTHAND_WORDS = re.compile(r'\b(?:target|targets|tp\d*|take[-\s]?profit|stop|stoploss|stop[-\s]?loss|sl|leverage)\b', re.IGNORECASE)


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


def _all_numbers(text: str) -> list[float]:
    result = []
    for raw in NUMBER_PATTERN.findall(text):
        try:
            result.append(float(raw))
        except ValueError:
            continue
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

        # Shorthand such as "LONG BTC: 0.04640" or "BTC SHORT @ 61250".
        # Require side + asset on the same line and reject lines explicitly
        # labelled as targets/stops/leverage.
        if side_pattern.search(line) and asset_pattern.search(line) and not EXCLUDE_SHORTHAND_WORDS.search(line):
            return True

    return False


def _market_now_semantically_supported(text: str, asset: str) -> bool:
    """Ground an LLM market-now interpretation without deciding semantics via regex.

    The LLM remains responsible for interpreting intent. This validator only
    confirms that the literal source contains the named asset, a side command,
    and an immediate-market phrase on the same line.
    """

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


def ground_trade_plan(analysis: AIAnalysis, post: SocialPost) -> AIAnalysis:
    """Verify model-extracted trade-plan values against the literal post text."""

    plan = analysis.trade_plan
    numbers = _all_numbers(post.text)

    # One shared TradePlanExtraction cannot safely describe multiple assets.
    if len(analysis.assets) != 1:
        analysis.trade_plan = TradePlanExtraction()
        if len(analysis.assets) > 1:
            analysis.requires_verification = True
        return analysis

    asset = analysis.assets[0]
    low = plan.entry_low
    high = plan.entry_high
    if low is None and high is not None:
        low = high
    if high is None and low is not None:
        high = low

    if plan.entry_kind == 'market_now' and _market_now_semantically_supported(post.text, asset):
        low = high = None
        entry_kind = 'market_now'
    else:
        entry_values = [value for value in (low, high) if value is not None]
        entry_valid = (
            bool(entry_values)
            and all(_number_present(value, numbers) for value in entry_values)
            and _entry_semantically_supported(post.text, asset, entry_values)
        )
        if not entry_valid:
            low = high = None
            entry_kind = 'none'
        else:
            low, high = min(float(low), float(high)), max(float(low), float(high))
            entry_kind = plan.entry_kind if plan.entry_kind != 'none' else 'explicit_entry'

    targets: list[float] = []
    for value in plan.targets:
        if value > 0 and _number_present(value, numbers) and value not in targets:
            targets.append(float(value))

    stop_loss = float(plan.stop_loss) if _number_present(plan.stop_loss, numbers) else None

    leverage_values = []
    for raw in LEVERAGE_PATTERN.findall(post.text):
        try:
            leverage_values.append(float(raw))
        except ValueError:
            continue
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


class DeepSeekAnalyzer:
    def __init__(self, api_key: str, base_url: str, model: str):
        self.api_key = api_key
        self.base_url = base_url.rstrip('/')
        self.model = model
        self.client = httpx.AsyncClient(timeout=8.0)

    async def analyze(self, post: SocialPost) -> AIAnalysis:
        if not self.api_key:
            return AIAnalysis(relevant=False, confidence=0, risk=1, requires_verification=True)

        payload = {
            'model': self.model,
            'messages': [
                {'role': 'system', 'content': SYSTEM_PROMPT},
                {'role': 'user', 'content': f'Interpret this futures-oriented post as structured JSON:\nAuthor: @{post.username}\nPost: {post.text}'},
            ],
            'thinking': {'type': 'disabled'},
            'response_format': {'type': 'json_object'},
            'temperature': 0,
            'max_tokens': 360,
        }
        response = await self.client.post(
            f'{self.base_url}/v1/chat/completions',
            headers={'Authorization': f'Bearer {self.api_key}', 'Content-Type': 'application/json'},
            json=payload,
        )
        response.raise_for_status()
        content = response.json()['choices'][0]['message']['content']
        analysis = AIAnalysis.model_validate(json.loads(content))
        analysis = ground_analysis_assets(analysis, post)
        return ground_trade_plan(analysis, post)

    async def close(self) -> None:
        await self.client.aclose()
