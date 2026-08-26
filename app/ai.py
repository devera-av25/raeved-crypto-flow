import json
import re

import httpx

from .models import AIAnalysis, SocialPost

SYSTEM_PROMPT = '''You are a low-latency crypto FUTURES signal classifier for PAPER-TRADING RESEARCH ONLY.
Return JSON only. Do not recommend position sizes, leverage, or execute trades.
Classify whether the social post is plausibly relevant to crypto perpetual/futures markets.
Treat explicit LONG/BUY language as bullish and explicit SHORT/SELL language as bearish when it clearly refers to the named crypto asset. Do not infer direction from unrelated prose.
Use this JSON shape exactly:
{"relevant":true,"assets":["BTC"],"event_type":"trade_signal","direction":"bullish","impact":0.0,"confidence":0.0,"urgency":0.0,"risk":0.0,"requires_verification":false}
All numeric scores are 0..1. direction must be bullish, bearish, or neutral.
IMPORTANT: assets must contain only crypto assets explicitly named in the post text. Prefer canonical ticker symbols (Bitcoin -> BTC, Ethereum -> ETH, Solana -> SOL, Dogecoin -> DOGE). Do not infer BTC, ETH, or any other asset from generic words such as crypto, market, token, bullish, futures, long, short, or trading. If no asset is explicitly named, return an empty assets list.
Leverage, entry, TP, and stop-loss text may inform urgency/risk but must never cause you to invent an asset.
If uncertain, reduce confidence and set requires_verification=true.'''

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
                {'role': 'user', 'content': f'Analyze this futures-oriented post as JSON:\nAuthor: @{post.username}\nPost: {post.text}'},
            ],
            'thinking': {'type': 'disabled'},
            'response_format': {'type': 'json_object'},
            'temperature': 0,
            'max_tokens': 180,
        }
        response = await self.client.post(
            f'{self.base_url}/v1/chat/completions',
            headers={'Authorization': f'Bearer {self.api_key}', 'Content-Type': 'application/json'},
            json=payload,
        )
        response.raise_for_status()
        content = response.json()['choices'][0]['message']['content']
        analysis = AIAnalysis.model_validate(json.loads(content))
        return ground_analysis_assets(analysis, post)

    async def close(self) -> None:
        await self.client.aclose()
