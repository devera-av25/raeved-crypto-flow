import asyncio
from datetime import datetime, timezone

import httpx
import pytest

from app.social import ThreadsCliProvider, ThreadsOfficialProvider
from app.models import SocialPost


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

    # This test covers normalization/auth only; disable age filtering so the
    # fixture timestamp does not become stale as wall-clock time advances.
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
    assert posts[0].id == '123'
    assert posts[0].username == 'example'
    assert posts[0].text == 'Bitcoin update'
    assert posts[0].url == 'https://www.threads.net/@example/post/abc'
    assert posts[0].created_at.isoformat() == '2026-08-26T07:00:00+00:00'


@pytest.mark.asyncio
async def test_threads_official_provider_applies_max_post_age_gate():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                'data': [
                    {
                        'id': 'very-old',
                        'username': 'example',
                        'text': 'LONG BTC NOW',
                        'timestamp': '2000-01-01T00:00:00Z',
                        'permalink': 'https://www.threads.net/@example/post/old',
                    }
                ]
            },
        )

    provider = ThreadsOfficialProvider('token', ['example'], max_post_age_seconds=300)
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

    assert posts == []


@pytest.mark.asyncio
async def test_threads_provider_without_token_returns_no_posts():
    provider = ThreadsOfficialProvider('', ['example'])
    try:
        assert await provider.fetch_recent('example') == []
    finally:
        await provider.close()


@pytest.mark.asyncio
async def test_threads_poll_once_bounds_fetches_and_processes_globally_oldest_first(monkeypatch):
    provider = ThreadsOfficialProvider('token', ['alpha', 'beta', 'gamma'], poll_concurrency=2)
    active_fetches = 0
    peak_fetches = 0

    async def fetch_recent(username: str) -> list[SocialPost]:
        nonlocal active_fetches, peak_fetches
        active_fetches += 1
        peak_fetches = max(peak_fetches, active_fetches)
        await asyncio.sleep(0.01)
        active_fetches -= 1
        minute = {'alpha': 3, 'beta': 1, 'gamma': 2}[username]
        return [
            SocialPost(
                id=username,
                username=username,
                text='',
                created_at=datetime(2026, 8, 26, 10, minute, tzinfo=timezone.utc),
            )
        ]

    monkeypatch.setattr(provider, 'fetch_recent', fetch_recent)
    processed: list[str] = []
    try:
        await provider.poll_once(lambda post: _append_post_id(processed, post))
    finally:
        await provider.close()

    assert peak_fetches == 2
    assert processed == ['beta', 'gamma', 'alpha']


async def _append_post_id(processed: list[str], post: SocialPost) -> None:
    processed.append(post.id)


def test_threads_cli_filters_stale_pinned_posts_and_sorts_newest_first():
    provider = ThreadsCliProvider(
        cli_path='th',
        watchlist=['example'],
        fetch_limit=5,
        max_post_age_seconds=300,
    )
    now = datetime(2026, 8, 26, 10, 10, tzinfo=timezone.utc)
    payload = [
        {
            'id': 'pinned-old',
            'username': 'example',
            'text': 'Pinned old post',
            'timestamp': '2026-05-21T03:04:07Z',
            'permalink': 'https://www.threads.com/@example/post/old',
        },
        {
            'id': 'newer',
            'username': 'example',
            'text': '#BMT/USDT LONG',
            'timestamp': '2026-08-26T10:09:59Z',
            'permalink': 'https://www.threads.com/@example/post/newer',
        },
        {
            'id': 'older',
            'username': 'example',
            'text': '#BTR/USDT LONG',
            'timestamp': '2026-08-26T10:06:02Z',
            'permalink': 'https://www.threads.com/@example/post/older',
        },
    ]

    posts = provider._normalize_items(payload, 'example', now=now)

    assert [post.id for post in posts] == ['newer', 'older']
    assert posts[0].created_at.isoformat() == '2026-08-26T10:09:59+00:00'


def test_threads_cli_can_disable_age_filter():
    provider = ThreadsCliProvider(
        cli_path='th',
        watchlist=['example'],
        max_post_age_seconds=0,
    )
    payload = [
        {
            'id': 'old',
            'username': 'example',
            'text': 'Old but valid public post',
            'timestamp': '2026-05-21T03:04:07Z',
            'permalink': 'https://www.threads.com/@example/post/old',
        }
    ]

    posts = provider._normalize_items(
        payload,
        'example',
        now=datetime(2026, 8, 26, 10, 10, tzinfo=timezone.utc),
    )

    assert len(posts) == 1
    assert posts[0].id == 'old'
