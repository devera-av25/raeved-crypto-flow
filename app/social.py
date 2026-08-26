import asyncio
import logging
from datetime import datetime, timezone
from collections.abc import Awaitable, Callable
from twikit.guest import GuestClient
from .models import SocialPost

log = logging.getLogger(__name__)


class TwikitGuestProvider:
    """Best-effort, $0 X reader using Twikit guest access.

    This is intentionally isolated behind a provider so it can later be replaced
    by the official X API without changing the trading pipeline.
    """

    def __init__(self, watchlist: list[str], poll_seconds: int = 15):
        self.watchlist = watchlist
        self.poll_seconds = max(5, poll_seconds)
        self.client = GuestClient()
        self._activated = False

    async def activate(self) -> None:
        if not self._activated:
            await self.client.activate()
            self._activated = True

    async def fetch_recent(self, username: str) -> list[SocialPost]:
        await self.activate()
        user = await self.client.get_user_by_screen_name(username)
        tweets = await self.client.get_user_tweets(str(user.id))
        result: list[SocialPost] = []
        for tweet in list(tweets)[:10]:
            created = getattr(tweet, 'created_at_datetime', None)
            if created is None:
                raw = getattr(tweet, 'created_at', None)
                if raw:
                    try:
                        created = datetime.strptime(raw, '%a %b %d %H:%M:%S %z %Y')
                    except ValueError:
                        created = None
            created = created or datetime.now(timezone.utc)
            text = getattr(tweet, 'text', None) or getattr(tweet, 'full_text', '') or ''
            tweet_id = str(tweet.id)
            result.append(SocialPost(
                id=tweet_id,
                username=username,
                text=text,
                created_at=created,
                url=f'https://x.com/{username}/status/{tweet_id}',
            ))
        return result

    async def run(self, on_post: Callable[[SocialPost], Awaitable[None]]) -> None:
        while True:
            for username in self.watchlist:
                try:
                    for post in reversed(await self.fetch_recent(username)):
                        await on_post(post)
                except Exception:
                    log.exception('X polling failed for @%s', username)
                    # Guest tokens/endpoints can change; retry activation on next poll.
                    self._activated = False
            await asyncio.sleep(self.poll_seconds)
