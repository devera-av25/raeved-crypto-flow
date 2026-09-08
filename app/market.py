import asyncio
import json
import logging
from datetime import datetime, timezone

import httpx
import websockets

from .models import MarketSnapshot

log = logging.getLogger(__name__)


class BinanceFuturesPriceFeed:
    """Read-only Binance USD-M mark prices for signal context and journaling."""

    def __init__(self, ws_base: str, symbols: list[str], rest_base: str = 'https://fapi.binance.com'):
        self.ws_base = ws_base.rstrip('/')
        self.rest_base = rest_base.rstrip('/')
        self.symbols = {symbol.lower() for symbol in symbols}
        self.latest: dict[str, MarketSnapshot] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self.connected_streams: set[str] = set()
        self._running = False
        self.client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self.client is None or self.client.is_closed:
            self.client = httpx.AsyncClient(base_url=self.rest_base, timeout=5.0)
        return self.client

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
        return sum(1 for item in self.latest.values() if self._is_fresh(item, max_age_seconds))

    async def refresh_price(self, symbol: str) -> MarketSnapshot | None:
        key = symbol.lower()
        try:
            client = self._get_client()
            try:
                response = await client.get('/fapi/v1/premiumIndex', params={'symbol': symbol.upper()})
            except RuntimeError:
                self.client = httpx.AsyncClient(base_url=self.rest_base, timeout=5.0)
                response = await self.client.get('/fapi/v1/premiumIndex', params={'symbol': symbol.upper()})
            if response.status_code in {400, 404}:
                return None
            response.raise_for_status()
            payload = response.json()
            price = float(payload['markPrice'])
            event_ms = payload.get('time')
            event_time = (
                datetime.fromtimestamp(float(event_ms) / 1000, tz=timezone.utc)
                if event_ms is not None else datetime.now(timezone.utc)
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError, RuntimeError):
            log.exception('Binance mark-price lookup failed for %s', symbol.upper())
            return None
        snapshot = MarketSnapshot(symbol=symbol.upper(), price=price, event_time=event_time)
        self.latest[key] = snapshot
        return snapshot

    async def historical_price(self, symbol: str, at: datetime) -> tuple[MarketSnapshot | None, str | None]:
        target = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        target = min(target.astimezone(timezone.utc), datetime.now(timezone.utc))
        target_ms = int(target.timestamp() * 1000)
        client = self._get_client()
        try:
            try:
                response = await client.get(
                    '/fapi/v1/aggTrades',
                    params={
                        'symbol': symbol.upper(),
                        'startTime': max(0, target_ms - 5000),
                        'endTime': target_ms,
                        'limit': 1000,
                    },
                )
            except RuntimeError:
                client = self.client = httpx.AsyncClient(base_url=self.rest_base, timeout=5.0)
                response = await client.get(
                    '/fapi/v1/aggTrades',
                    params={
                        'symbol': symbol.upper(),
                        'startTime': max(0, target_ms - 5000),
                        'endTime': target_ms,
                        'limit': 1000,
                    },
                )
            if response.status_code in {400, 404}:
                return None, None
            response.raise_for_status()
            payload = response.json()
            candidates = []
            for item in payload if isinstance(payload, list) else []:
                try:
                    trade_ms = int(item['T'])
                    price = float(item['p'])
                except (KeyError, TypeError, ValueError):
                    continue
                if price > 0 and trade_ms <= target_ms:
                    candidates.append((trade_ms, price))
            if candidates:
                trade_ms, price = max(candidates, key=lambda item: item[0])
                return MarketSnapshot(
                    symbol=symbol.upper(),
                    price=price,
                    event_time=datetime.fromtimestamp(trade_ms / 1000, tz=timezone.utc),
                ), 'agg_trade_at_or_before_post'

            minute_start_ms = (target_ms // 60000) * 60000
            response = await client.get(
                '/fapi/v1/markPriceKlines',
                params={
                    'symbol': symbol.upper(), 'interval': '1m',
                    'startTime': minute_start_ms, 'endTime': minute_start_ms + 59999, 'limit': 1,
                },
            )
            if response.status_code in {400, 404}:
                return None, None
            response.raise_for_status()
            rows = response.json()
            if not isinstance(rows, list) or not rows:
                return None, None
            open_ms = int(rows[0][0])
            open_price = float(rows[0][1])
            if open_price <= 0:
                return None, None
            return MarketSnapshot(
                symbol=symbol.upper(),
                price=open_price,
                event_time=datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc),
            ), 'mark_1m_open'
        except (httpx.HTTPError, IndexError, TypeError, ValueError):
            log.exception('Historical Binance price lookup failed for %s', symbol.upper())
            return None, None

    async def ensure_price(self, symbol: str) -> MarketSnapshot | None:
        key = symbol.lower()
        current = self.latest.get(key)
        if current and self._is_fresh(current):
            return current
        snapshot = await self.refresh_price(symbol)
        if snapshot is None:
            return None
        newly_discovered = key not in self.symbols
        self.symbols.add(key)
        if self._running and (newly_discovered or key not in self._tasks or self._tasks[key].done()):
            self._start_listener(key)
        return snapshot

    def _start_listener(self, symbol: str) -> None:
        key = symbol.lower()
        task = self._tasks.get(key)
        if task and not task.done():
            return
        self._tasks[key] = asyncio.create_task(self._listen(key), name=f'binance-{key}')

    async def _listen(self, symbol: str) -> None:
        retry_seconds = 1
        while True:
            try:
                async with websockets.connect(
                    f'{self.ws_base}/{symbol}@markPrice@1s', ping_interval=20, ping_timeout=20
                ) as ws:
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
                log.exception('Binance mark-price stream failed for %s', symbol)
                await asyncio.sleep(retry_seconds)
                retry_seconds = min(30, retry_seconds * 2)

    async def run(self) -> None:
        self._running = True
        for symbol in sorted(self.symbols):
            self._start_listener(symbol)
        await asyncio.gather(*list(self._tasks.values()))

    async def close(self) -> None:
        self._running = False
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self.connected_streams.clear()
        if self.client and not self.client.is_closed:
            await self.client.aclose()
