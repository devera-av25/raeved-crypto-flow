import httpx
import pytest

from app.social import ThreadsOfficialProvider


@pytest.mark.asyncio
async def test_threads_profile_posts_are_normalized():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/profile_posts'
        assert request.url.params['username'] == 'example'
        assert 'access_token' not in request.url.params
        assert request.headers['Authorization'] == 'Bearer token'
        return httpx.Response(
            200,
            json={
                'data': [
                    {
                        'id': '123',
                        'username': 'example',
                        'text': 'Bitcoin update',
                        'timestamp': '2026-08-26T07:00:00+0000',
                        'permalink': 'https://www.threads.net/@example/post/abc',
                        'media_type': 'TEXT_POST',
                        'is_quote_post': False,
                    }
                ]
            },
        )

    provider = ThreadsOfficialProvider('token', ['example'])
    await provider.client.aclose()
    provider.client = httpx.AsyncClient(
        base_url='https://graph.threads.net',
        headers={'Authorization': 'Bearer token'},
        transport=httpx.MockTransport(handler),
    )

    try:
        posts = await provider.fetch_recent('example')
    finally:
        await provider.close()

    assert len(posts) == 1
    assert posts[0].id == '123'
    assert posts[0].username == 'example'
    assert posts[0].text == 'Bitcoin update'
    assert posts[0].url == 'https://www.threads.net/@example/post/abc'
    assert posts[0].created_at.isoformat() == '2026-08-26T07:00:00+00:00'


@pytest.mark.asyncio
async def test_threads_provider_without_token_returns_no_posts():
    provider = ThreadsOfficialProvider('', ['example'])
    try:
        assert await provider.fetch_recent('example') == []
    finally:
        await provider.close()
