import asyncio
import json
import logging
from datetime import datetime, timezone

import httpx
import websockets

from .models import MarketSnapshot

log = logging.getLogger(__name__)


class BinanceFuturesPriceFeed:
    """Read-only Binance USD-M Futures mark prices with dynamic discovery.

    Configured symbols stream continuously over the public mark-price WebSocket.
    Dynamic contracts are verified through the public premium-index endpoint.
    Outcome sampling can explicitly refresh a mark price through REST so a
    stalled WebSocket cannot silently turn every reaction into 0.00%.
    """

    def __init__(
        self,
        ws_base: str,
        symbols: list[str],
        rest_base: str = 'https://fapi.binance.com',
    ):
        self.ws_base = ws_base.rstrip('/')
        self.rest_base = rest_base.rstrip('/')
        self.symbols = {symbol.lower() for symbol in symbols}
        self.latest: dict[str, MarketSnapshot] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self.connected_streams: set[str] = set()
        self._running = False
        self.client = httpx.AsyncClient(base_url=self.rest_base, timeout=5.0)

    def get(self, symbol: str) -> MarketSnapshot | None:
        return self.latest.get(symbol.lower())

    @staticmethod
    def _is_fresh(snapshot: MarketSnapshot, max_age_seconds: float = 5.0) -> bool:
        event_time = snapshot.event_time
        if event_time.tzinfo is None:
            event_time = event_time.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - event_time.astimezone(timezone.utc)).total_seconds()
        return -2.0 <= age <= max_age_seconds

    def fresh_snapshot_count(self, max_age_seconds: float = 5.0) -> int:
        return sum(1 for snapshot in self.latest.values() if self._is_fresh(snapshot, max_age_seconds))

    def _start_listener(self, symbol: str) -> None:
        symbol = symbol.lower()
        task = self._tasks.get(symbol)
        if task and not task.done():
            return
        self._tasks[symbol] = asyncio.create_task(
            self._listen(symbol),
            name=f'binance-futures-{symbol}',
        )

    async def refresh_price(self, symbol: str) -> MarketSnapshot | None:
        """Fetch and cache a fresh USD-M futures mark price from public REST."""

        key = symbol.lower()
        try:
            response = await self.client.get(
                '/fapi/v1/premiumIndex',
                params={'symbol': symbol.upper()},
            )
            if response.status_code in {400, 404}:
                log.info('Binance USD-M futures contract unavailable: %s', symbol.upper())
                return None
            response.raise_for_status()
            payload = response.json()
            price = float(payload['markPrice'])
            event_ms = payload.get('time')
            event_time = (
                datetime.fromtimestamp(float(event_ms) / 1000, tz=timezone.utc)
                if event_ms is not None
                else datetime.now(timezone.utc)
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            log.exception('Public Binance USD-M mark-price lookup failed for %s', symbol.upper())
            return None

        snap = MarketSnapshot(
            symbol=symbol.upper(),
            price=price,
            event_time=event_time,
        )
        self.latest[key] = snap
        return snap

    async def ensure_price(self, symbol: str) -> MarketSnapshot | None:
        """Resolve a USD-M contract and guarantee a reasonably fresh baseline."""

        key = symbol.lower()
        current = self.get(key)
        if current and key in self.symbols and self._is_fresh(current):
            return current

        snap = await self.refresh_price(symbol)
        if snap is None:
            return None

        newly_discovered = key not in self.symbols
        self.symbols.add(key)
        if self._running and (newly_discovered or key not in self._tasks or self._tasks[key].done()):
            self._start_listener(key)
        return snap

    async def _listen(self, symbol: str) -> None:
        url = f'{self.ws_base}/{symbol}@markPrice@1s'
        retry_seconds = 1
        while True:
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                    self.connected_streams.add(symbol)
                    retry_seconds = 1
                    try:
                        async for raw in ws:
                            payload = json.loads(raw)
                            self.latest[symbol] = MarketSnapshot(
                                symbol=symbol.upper(),
                                price=float(payload['p']),
                                event_time=datetime.fromtimestamp(payload['E'] / 1000, tz=timezone.utc),
                            )
                    finally:
                        self.connected_streams.discard(symbol)
            except asyncio.CancelledError:
                self.connected_streams.discard(symbol)
                raise
            except Exception:
                self.connected_streams.discard(symbol)
                log.exception('Public Binance USD-M mark-price feed failed for %s', symbol)
                await asyncio.sleep(retry_seconds)
                retry_seconds = min(retry_seconds * 2, 30)

    async def run(self) -> None:
        self._running = True
        for symbol in sorted(self.symbols):
            self._start_listener(symbol)
        try:
            await asyncio.Future()
        finally:
            self._running = False
            for task in self._tasks.values():
                task.cancel()
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
            self._tasks.clear()
            self.connected_streams.clear()

    async def close(self) -> None:
        await self.client.aclose()
