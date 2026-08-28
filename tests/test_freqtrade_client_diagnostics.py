import httpx
import pytest

from app.execution.freqtrade.client import FreqtradeClient, FreqtradeClientError


@pytest.mark.asyncio
async def test_forceenter_http_error_includes_freqtrade_response_detail():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith('/forceenter')
        return httpx.Response(400, json={'detail': 'Pair MELANIA/USDT:USDT is not in the whitelist'})

    client = FreqtradeClient('http://127.0.0.1:8080/api/v1', 'user', 'pass', enabled=True)
    await client.client.aclose()
    client.client = httpx.AsyncClient(
        base_url=client.base_url,
        auth=httpx.BasicAuth('user', 'pass'),
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(FreqtradeClientError) as excinfo:
            await client.force_enter_dryrun(
                pair='MELANIA/USDT:USDT', side='LONG', stake_amount=100,
                leverage=1, entry_tag='raeved-intent:test',
            )
        message = str(excinfo.value)
        assert 'HTTP 400' in message
        assert 'Pair MELANIA/USDT:USDT is not in the whitelist' in message
    finally:
        await client.close()
