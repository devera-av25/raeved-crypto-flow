import asyncio
import json
import logging
import shutil
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

import httpx

from .models import SocialPost

log = logging.getLogger(__name__)

THREAD_FIELDS = 'id,username,text,timestamp,permalink,media_type,is_quote_post'


async def _poll_watchlist_once(
    watchlist: list[str],
    concurrency: int,
    fetch_recent: Callable[[str], Awaitable[list[SocialPost]]],
    on_post: Callable[[SocialPost], Awaitable[None]],
    error_message: str,
) -> None:
    """Fetch profiles concurrently, then process the resulting posts oldest-first.

    The semaphore applies to profile retrieval only. Processing stays ordered and
    serial so a large watchlist cannot create an uncontrolled LLM request burst.
    """
    semaphore = asyncio.Semaphore(max(1, min(int(concurrency), 12)))

    async def fetch_one(username: str) -> list[SocialPost]:
        try:
            async with semaphore:
                return await fetch_recent(username)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception(error_message, username)
            return []

    batches = await asyncio.gather(*(fetch_one(username) for username in list(watchlist)))
    # Each provider returns newest-first. A global sort also gives posts from
    # different accounts a deterministic chronological order.
    posts = sorted(
        (post for batch in batches for post in batch),
        key=lambda post: (post.created_at, post.id),
    )
    for post in posts:
        try:
            await on_post(post)
        except asyncio.CancelledError:
            raise
        except Exception:
            # A malformed post or a transient database/AI failure must not
            # stop the remaining accounts from being processed this cycle.
            log.exception('Threads post processing failed for post %s from @%s', post.id, post.username)


class ThreadsOfficialProvider:
    """Poll public Threads profiles through Meta's official Threads API.

    Authentication is sent in the Authorization header so access tokens never
    appear in request URLs or ordinary HTTP client logs.
    """

    name = 'meta-official-api'

    def __init__(
        self,
        access_token: str,
        watchlist: list[str],
        api_base: str = 'https://graph.threads.net',
        poll_seconds: int = 15,
        poll_concurrency: int = 6,
        max_post_age_seconds: int = 3600,
    ):
        self.access_token = access_token.strip()
        self.watchlist = watchlist
        self.poll_seconds = max(5, poll_seconds)
        self.poll_concurrency = max(1, min(int(poll_concurrency), 12))
        self.max_post_age_seconds = max(0, int(max_post_age_seconds))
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
        now = datetime.now(timezone.utc)
        max_age = timedelta(seconds=self.max_post_age_seconds)

        result: list[SocialPost] = []
        for item in payload.get('data', []):
            post_id = str(item.get('id', '')).strip()
            if not post_id:
                continue

            created = _parse_timestamp(item.get('timestamp'))
            if self.max_post_age_seconds and now - created > max_age:
                continue
            result.append(
                SocialPost(
                    id=post_id,
                    username=item.get('username') or username,
                    text=item.get('text') or '',
                    created_at=created,
                    url=item.get('permalink') or f'https://www.threads.com/@{username}',
                    media_type=item.get('media_type'),
                    media_urls=[str(value) for value in item.get('media_urls', []) if str(value).startswith('https://')],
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
            await self.poll_once(on_post)
            await asyncio.sleep(self.poll_seconds)

    async def poll_once(self, on_post: Callable[[SocialPost], Awaitable[None]]) -> None:
        await _poll_watchlist_once(
            self.watchlist,
            self.poll_concurrency,
            self.fetch_recent,
            on_post,
            'Threads polling failed for @%s',
        )


class ThreadsCliProvider:
    """Read recent public Threads posts through tamnd/threads-cli.

    The CLI uses Threads' anonymous public crawler surface, so this provider
    does not need a Meta access token. Only public content is available.
    """

    name = 'threads-cli-anonymous'

    def __init__(
        self,
        cli_path: str,
        watchlist: list[str],
        poll_seconds: int = 15,
        poll_concurrency: int = 6,
        fetch_limit: int = 10,
        max_post_age_seconds: int = 300,
    ):
        self.cli_path = cli_path.strip() or 'th'
        self.watchlist = watchlist
        self.poll_seconds = max(5, poll_seconds)
        self.poll_concurrency = max(1, min(int(poll_concurrency), 12))
        self.fetch_limit = max(1, min(fetch_limit, 50))
        self.max_post_age_seconds = max(0, max_post_age_seconds)
        self.last_error: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.watchlist and shutil.which(self.cli_path))

    async def close(self) -> None:
        return None

    async def fetch_recent(self, username: str) -> list[SocialPost]:
        executable = shutil.which(self.cli_path)
        if not executable:
            self.last_error = f'threads-cli executable not found: {self.cli_path}'
            raise RuntimeError(self.last_error)

        process = await asyncio.create_subprocess_exec(
            executable,
            'profile',
            username,
            '--posts',
            '-n',
            str(self.fetch_limit),
            '-o',
            'json',
            '--no-cache',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30)
        except TimeoutError:
            process.kill()
            await process.communicate()
            self.last_error = f'threads-cli timed out for @{username}'
            raise RuntimeError(self.last_error)

        stderr_text = stderr.decode('utf-8', errors='replace').strip()
        if process.returncode != 0:
            detail = stderr_text[-800:] or f'exit code {process.returncode}'
            self.last_error = f'threads-cli error for @{username}: {detail}'
            raise RuntimeError(self.last_error)

        raw = stdout.decode('utf-8', errors='replace').strip()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            lines = raw.splitlines()
            start = next((i for i, line in enumerate(lines) if line.strip().startswith('[')), None)
            if start is None:
                self.last_error = f'threads-cli returned invalid JSON for @{username}'
                raise RuntimeError(self.last_error) from exc
            try:
                payload = json.loads('\n'.join(lines[start:]))
            except json.JSONDecodeError as nested_exc:
                self.last_error = f'threads-cli returned invalid JSON for @{username}'
                raise RuntimeError(self.last_error) from nested_exc

        if not isinstance(payload, list):
            self.last_error = f'threads-cli returned an unexpected payload for @{username}'
            raise RuntimeError(self.last_error)

        self.last_error = None
        return self._normalize_items(payload, username)

    def _normalize_items(
        self,
        payload: list[dict],
        username: str,
        now: datetime | None = None,
    ) -> list[SocialPost]:
        now = now or datetime.now(timezone.utc)
        max_age = timedelta(seconds=self.max_post_age_seconds)
        result: list[SocialPost] = []

        for item in payload:
            post_id = str(item.get('id', '')).strip()
            if not post_id:
                continue

            created = _parse_timestamp(item.get('timestamp'))
            if self.max_post_age_seconds and now - created > max_age:
                continue

            result.append(
                SocialPost(
                    id=post_id,
                    username=item.get('username') or username,
                    text=item.get('text') or '',
                    created_at=created,
                    url=item.get('permalink') or f'https://www.threads.com/@{username}',
                    media_type=item.get('media_type'),
                    media_urls=[str(value) for value in item.get('media_urls', []) if str(value).startswith('https://')],
                )
            )

        # Pinned posts can appear ahead of newer posts on the crawler surface.
        # Sort by timestamp rather than trusting response order.
        result.sort(key=lambda post: post.created_at, reverse=True)
        return result

    async def run(self, on_post: Callable[[SocialPost], Awaitable[None]]) -> None:
        if not self.watchlist:
            log.warning('THREADS_WATCHLIST is empty; Threads ingestion is disabled')
            return
        if not shutil.which(self.cli_path):
            self.last_error = f'threads-cli executable not found: {self.cli_path}'
            log.error(self.last_error)
            return

        while True:
            await self.poll_once(on_post)
            await asyncio.sleep(self.poll_seconds)

    async def poll_once(self, on_post: Callable[[SocialPost], Awaitable[None]]) -> None:
        await _poll_watchlist_once(
            self.watchlist,
            self.poll_concurrency,
            self.fetch_recent,
            on_post,
            'Threads CLI polling failed for @%s',
        )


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
    return parsed.astimezone(timezone.utc)
