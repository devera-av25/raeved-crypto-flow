from datetime import datetime, timezone

import httpx
import pytest

from app.social import ThreadsCliProvider, ThreadsOfficialProvider


@pytest.mark.asyncio
async def test_official_threads_post_keeps_attached_media_url():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == '/profile_posts'
        assert 'media_url' in request.url.params['fields']
        assert request.headers['Authorization'] == 'Bearer token'
        return httpx.Response(
            200,
            json={
                'data': [{
                    'id': '123',
                    'username': 'example',
                    'text': 'BTC setup below',
                    'timestamp': '2026-09-04T05:00:00Z',
                    'permalink': 'https://www.threads.com/@example/post/123',
                    'media_type': 'IMAGE',
                    'media_url': 'https://cdn.example.com/signal.jpg',
                }]
            },
        )

    provider = ThreadsOfficialProvider('token', ['example'], max_post_age_seconds=0)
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
    assert posts[0].text == 'BTC setup below'
    assert posts[0].media_urls == ['https://cdn.example.com/signal.jpg']


def test_cli_post_keeps_media_urls_and_filters_stale_posts():
    provider = ThreadsCliProvider(
        cli_path='th',
        watchlist=['example'],
        max_post_age_seconds=300,
    )
    now = datetime(2026, 9, 4, 10, 10, tzinfo=timezone.utc)
    payload = [
        {
            'id': 'old',
            'username': 'example',
            'text': 'Pinned old post',
            'timestamp': '2026-08-01T00:00:00Z',
        },
        {
            'id': 'new',
            'username': 'example',
            'text': 'ETH setup',
            'timestamp': '2026-09-04T10:09:00Z',
            'media_urls': ['https://cdn.example.com/eth.png'],
        },
    ]

    posts = provider._normalize_items(payload, 'example', now=now)

    assert [post.id for post in posts] == ['new']
    assert posts[0].media_urls == ['https://cdn.example.com/eth.png']


def test_cli_age_filter_can_be_disabled():
    provider = ThreadsCliProvider('th', ['example'], max_post_age_seconds=0)
    posts = provider._normalize_items(
        [{
            'id': 'old',
            'username': 'example',
            'text': 'Old but accepted',
            'timestamp': '2020-01-01T00:00:00Z',
        }],
        'example',
        now=datetime(2026, 9, 4, tzinfo=timezone.utc),
    )
    assert len(posts) == 1


@pytest.mark.asyncio
async def test_cli_fetch_recent_empty_output_returns_empty_list(monkeypatch):
    provider = ThreadsCliProvider('th', ['emptyuser'])

    class DummyProcess:
        returncode = 0
        async def communicate(self):
            return (b'', b'[th] walking posts for emptyuser\n')

    async def fake_subprocess_exec(*args, **kwargs):
        return DummyProcess()

    monkeypatch.setattr('asyncio.create_subprocess_exec', fake_subprocess_exec)
    posts = await provider.fetch_recent('emptyuser')
    assert posts == []
    assert provider.last_error is None

