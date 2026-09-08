import json
import pytest
import httpx
from app.vision import GeminiImageExtractor


@pytest.mark.asyncio
async def test_extract_one_handles_list_payload():
    extractor = GeminiImageExtractor('fake_api_key', 'gemini-3.5-flash-lite', True)

    async def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'cdn.example.com':
            return httpx.Response(200, content=b'\x89PNG\r\n\x1a\nfakeimage', headers={'content-type': 'image/png'})
        if 'generateContent' in str(request.url):
            gemini_response = {
                'candidates': [{
                    'content': {
                        'parts': [{
                            'text': json.dumps([{
                                'visible_text': 'LONG BTC 50000',
                                'assets': ['BTCUSDT'],
                                'direction': 'bullish',
                                'entries': [50000.0],
                                'entry_kind': 'explicit_entry',
                                'extraction_confidence': 0.95,
                            }])
                        }]
                    }
                }]
            }
            return httpx.Response(200, json=gemini_response)
        return httpx.Response(404)

    extractor.client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    try:
        item = await extractor._extract_one('https://cdn.example.com/test.png')
        assert item is not None
        assert item.direction == 'bullish'
        assert item.assets == ['BTCUSDT']
        assert item.entries == [50000.0]
        assert item.entry_kind == 'explicit_entry'
    finally:
        await extractor.close()


@pytest.mark.asyncio
async def test_extract_one_handles_empty_list_payload():
    extractor = GeminiImageExtractor('fake_api_key', 'gemini-3.5-flash-lite', True)

    async def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'cdn.example.com':
            return httpx.Response(200, content=b'\x89PNG\r\n\x1a\nfakeimage', headers={'content-type': 'image/png'})
        if 'generateContent' in str(request.url):
            gemini_response = {
                'candidates': [{
                    'content': {
                        'parts': [{
                            'text': json.dumps([])
                        }]
                    }
                }]
            }
            return httpx.Response(200, json=gemini_response)
        return httpx.Response(404)

    extractor.client = httpx.AsyncClient(transport=httpx.MockTransport(mock_handler))
    try:
        item = await extractor._extract_one('https://cdn.example.com/test.png')
        assert item is not None
        assert item.direction == 'neutral'
        assert item.assets == []
        assert item.entries == []
    finally:
        await extractor.close()
