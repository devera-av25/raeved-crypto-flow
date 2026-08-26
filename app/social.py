import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

import httpx

from .models import SocialPost

log = logging.getLogger(__name__)

THREAD_FIELDS = 'id,username,text,timestamp,permalink,media_type,is_quote_post'


class ThreadsOfficialProvider:
    """Poll public Threads profiles through Meta's official Threads API.

    Authentication is sent in the Authorization header so access tokens never
    appear in request URLs or ordinary HTTP client logs.
    """

    def __init__(
        self,
        access_token: str,
        watchlist: list[str],
        api_base: str = 'https://graph.threads.net',
        poll_seconds: int = 15,
    ):
        self.access_token = access_token.strip()
        self.watchlist = watchlist
        self.poll_seconds = max(5, poll_seconds)
        headers = {'Authorization': f'Bearer {self.access_token}'} if self.access_token else {}
        self.client = httpx.AsyncClient(
            base_url=api_base.rstrip('/'),
            timeout=15.0,
            headers=headers,
        )
        self.last_error: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.access_token and self.watchlist)

    async def close(self) -> None:
        await self.client.aclose()

    async def fetch_recent(self, username: str) -> list[SocialPost]:
        if not self.access_token:
            return []

        response = await self.client.get(
            '/profile_posts',
            params={
                'username': username,
                'fields': THREAD_FIELDS,
                'limit': 10,
            },
        )
        if response.is_error:
            body = response.text[:800].replace('\n', ' ')
            self.last_error = f'HTTP {response.status_code}: {body}'
            log.error('Threads API error for @%s: %s', username, self.last_error)
            response.raise_for_status()

        self.last_error = None
        payload = response.json()

        result: list[SocialPost] = []
        for item in payload.get('data', []):
            post_id = str(item.get('id', '')).strip()
            if not post_id:
                continue

            created = _parse_timestamp(item.get('timestamp'))
            result.append(
                SocialPost(
                    id=post_id,
                    username=item.get('username') or username,
                    text=item.get('text') or '',
                    created_at=created,
                    url=item.get('permalink') or f'https://www.threads.net/@{username}',
                )
            )
        return result

    async def run(self, on_post: Callable[[SocialPost], Awaitable[None]]) -> None:
        if not self.access_token:
            log.warning('THREADS_ACCESS_TOKEN is not configured; Threads ingestion is disabled')
            return
        if not self.watchlist:
            log.warning('THREADS_WATCHLIST is empty; Threads ingestion is disabled')
            return

        while True:
            for username in self.watchlist:
                try:
                    for post in reversed(await self.fetch_recent(username)):
                        await on_post(post)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception('Threads polling failed for @%s', username)
            await asyncio.sleep(self.poll_seconds)


def _parse_timestamp(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    normalized = value.replace('Z', '+00:00')
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return datetime.now(timezone.utc)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed
