import asyncio
import json
import logging
from datetime import datetime, timezone
import websockets
from .models import MarketSnapshot

log = logging.getLogger(__name__)


class BinancePublicPriceFeed:
    """Read-only public Binance price feed. No account credentials or order APIs."""

    def __init__(self, ws_base: str, symbols: list[str]):
        self.ws_base = ws_base.rstrip('/')
        self.symbols = symbols
        self.latest: dict[str, MarketSnapshot] = {}

    def get(self, symbol: str) -> MarketSnapshot | None:
        return self.latest.get(symbol.lower())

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
            except Exception:
                log.exception('Public price feed failed for %s', symbol)
                await asyncio.sleep(retry_seconds)
                retry_seconds = min(retry_seconds * 2, 30)

    async def run(self) -> None:
        await asyncio.gather(*(self._listen(symbol) for symbol in self.symbols))
