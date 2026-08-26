import asyncio
import json
import logging
from datetime import datetime, timezone

import httpx
import websockets

from .models import MarketSnapshot

log = logging.getLogger(__name__)


class BinancePublicPriceFeed:
    """Read-only public Binance market data with dynamic symbol discovery.

    Configured symbols stream continuously over WebSocket. When an AI signal
    references another asset, a public REST ticker lookup first verifies that
    the pair exists and supplies an immediate price, then a WebSocket listener
    is started so subsequent prices stay live. No account credentials or order
    APIs are used.
    """

    def __init__(
        self,
        ws_base: str,
        symbols: list[str],
        rest_base: str = 'https://api.binance.com',
    ):
        self.ws_base = ws_base.rstrip('/')
        self.rest_base = rest_base.rstrip('/')
        self.symbols = {symbol.lower() for symbol in symbols}
        self.latest: dict[str, MarketSnapshot] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._running = False
        self.client = httpx.AsyncClient(base_url=self.rest_base, timeout=5.0)

    def get(self, symbol: str) -> MarketSnapshot | None:
        return self.latest.get(symbol.lower())

    def _start_listener(self, symbol: str) -> None:
        symbol = symbol.lower()
        task = self._tasks.get(symbol)
        if task and not task.done():
            return
        self._tasks[symbol] = asyncio.create_task(
            self._listen(symbol),
            name=f'binance-{symbol}',
        )

    async def ensure_price(self, symbol: str) -> MarketSnapshot | None:
        """Return a current price and start streaming newly discovered pairs.

        Existing configured/live symbols use the latest WebSocket snapshot.
        Unknown symbols are checked against Binance's public ticker endpoint;
        unsupported pairs return ``None`` instead of creating a reconnect loop.
        """

        key = symbol.lower()
        current = self.get(key)
        if current and key in self.symbols:
            return current

        try:
            response = await self.client.get(
                '/api/v3/ticker/price',
                params={'symbol': symbol.upper()},
            )
            if response.status_code in {400, 404}:
                log.info('Binance pair unavailable for signal: %s', symbol.upper())
                return None
            response.raise_for_status()
            payload = response.json()
            price = float(payload['price'])
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            log.exception('Public Binance ticker lookup failed for %s', symbol.upper())
            return None

        snap = MarketSnapshot(
            symbol=symbol.upper(),
            price=price,
            event_time=datetime.now(timezone.utc),
        )
        self.latest[key] = snap
        self.symbols.add(key)
        if self._running:
            self._start_listener(key)
        return snap

    async def _listen(self, symbol: str) -> None:
        url = f'{self.ws_base}/{symbol}@trade'
        retry_seconds = 1
        while True:
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                    retry_seconds = 1
                    async for raw in ws:
                        payload = json.loads(raw)
                        self.latest[symbol] = MarketSnapshot(
                            symbol=symbol.upper(),
                            price=float(payload['p']),
                            event_time=datetime.fromtimestamp(payload['T'] / 1000, tz=timezone.utc),
                        )
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception('Public price feed failed for %s', symbol)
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

    async def close(self) -> None:
        await self.client.aclose()
