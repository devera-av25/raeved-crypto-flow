import json
import httpx
from .models import AIAnalysis, SocialPost

SYSTEM_PROMPT = '''You are a low-latency crypto news classifier for PAPER-TRADING RESEARCH ONLY.
Return JSON only. Do not recommend position sizes or execute trades.
Classify whether the social post is plausibly relevant to crypto markets.
Use this JSON shape exactly:
{"relevant":true,"assets":["BTC"],"event_type":"other","direction":"bullish","impact":0.0,"confidence":0.0,"urgency":0.0,"risk":0.0,"requires_verification":false}
All numeric scores are 0..1. direction must be bullish, bearish, or neutral.
If uncertain, reduce confidence and set requires_verification=true.'''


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
                {'role': 'user', 'content': f'Analyze this post as JSON:\nAuthor: @{post.username}\nPost: {post.text}'},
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
        return AIAnalysis.model_validate(json.loads(content))

    async def close(self) -> None:
        await self.client.aclose()
