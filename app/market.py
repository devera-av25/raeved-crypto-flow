import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
import websockets

from .models import MarketSnapshot
from .open_market_symbols import tracked_market_symbols

log = logging.getLogger(__name__)


class BinanceFuturesPriceFeed:
    """Read-only Binance USD-M Futures market data with dynamic discovery.

    Configured symbols stream continuously over the public mark-price WebSocket.
    Dynamic contracts are verified through the public premium-index endpoint.
    Outcome sampling can explicitly refresh a mark price through REST so a
    stalled WebSocket cannot silently turn every reaction into 0.00%.

    Historical source-time references use the nearest public USD-M aggregate
    trade at or immediately before the Threads timestamp, with a one-minute
    mark-price kline open as a conservative fallback when no nearby trade is
    available. Historical references are research metadata; they are never
    treated as an executable fill obtained by Raeved.

    Recent one-minute mark-price history is cached briefly per symbol so the
    signal-viability layer can evaluate path, TP/SL touches and recent momentum
    without issuing one Binance request per dashboard row every refresh.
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
        self._kline_cache: dict[str, dict] = {}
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

    async def historical_price(
        self,
        symbol: str,
        at: datetime,
    ) -> tuple[MarketSnapshot | None, str | None]:
        """Return a source-time USD-M futures price reference.

        Preference order:
        1. latest aggregate trade at/before the requested timestamp within a
           short lookback window (closest practical public execution reference);
        2. open of the containing one-minute mark-price kline, which avoids
           looking ahead beyond the post timestamp.

        The returned method string is persisted so the UI/research layer can be
        explicit about how the historical reference was obtained.
        """

        target = at
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        target = target.astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        if target > now:
            target = now
        target_ms = int(target.timestamp() * 1000)

        try:
            response = await self.client.get(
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
            if isinstance(payload, list):
                for item in payload:
                    try:
                        trade_ms = int(item['T'])
                        price = float(item['p'])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if price > 0 and trade_ms <= target_ms:
                        candidates.append((trade_ms, price))
            if candidates:
                trade_ms, price = max(candidates, key=lambda item: item[0])
                return (
                    MarketSnapshot(
                        symbol=symbol.upper(),
                        price=price,
                        event_time=datetime.fromtimestamp(trade_ms / 1000, tz=timezone.utc),
                    ),
                    'agg_trade_at_or_before_post',
                )

            minute_start_ms = (target_ms // 60000) * 60000
            response = await self.client.get(
                '/fapi/v1/markPriceKlines',
                params={
                    'symbol': symbol.upper(),
                    'interval': '1m',
                    'startTime': minute_start_ms,
                    'endTime': minute_start_ms + 59999,
                    'limit': 1,
                },
            )
            if response.status_code in {400, 404}:
                return None, None
            response.raise_for_status()
            klines = response.json()
            if not isinstance(klines, list) or not klines:
                return None, None
            row = klines[0]
            open_ms = int(row[0])
            open_price = float(row[1])
            if open_price <= 0:
                return None, None
            return (
                MarketSnapshot(
                    symbol=symbol.upper(),
                    price=open_price,
                    event_time=datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc),
                ),
                'mark_1m_open',
            )
        except (httpx.HTTPError, IndexError, TypeError, ValueError):
            log.exception('Historical Binance USD-M price lookup failed for %s', symbol.upper())
            return None, None

    async def mark_price_klines(
        self,
        symbol: str,
        start: datetime,
        end: datetime | None = None,
        *,
        interval: str = '1m',
        cache_ttl_seconds: float = 10.0,
        max_history_minutes: int = 1440,
    ) -> tuple[list[dict], bool]:
        """Return recent USD-M mark-price bars for viability analysis.

        Binance allows at most 1500 rows on this endpoint. The caller controls
        the lookback cap; 1m path reconstruction normally remains at 24 hours.
        ``history_truncated`` tells callers not to overstate TP/SL path certainty
        if an older dashboard signal exceeds that reconstruction window.
        """

        now = datetime.now(timezone.utc)
        start_dt = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        start_dt = start_dt.astimezone(timezone.utc)
        end_dt = end or now
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
        end_dt = min(end_dt.astimezone(timezone.utc), now)
        if start_dt > end_dt:
            start_dt = end_dt

        interval_minutes = {'1m': 1, '3m': 3, '5m': 5, '15m': 15, '30m': 30, '1h': 60}.get(interval)
        if interval_minutes is None:
            raise ValueError(f'Unsupported mark-price kline interval: {interval}')
        history_floor = end_dt - timedelta(minutes=max(1, min(int(max_history_minutes), 1490 * interval_minutes)))
        history_truncated = start_dt < history_floor
        effective_start = max(start_dt, history_floor)
        start_ms = int(effective_start.timestamp() * 1000)
        end_ms = int(end_dt.timestamp() * 1000)
        span_bars = max(1, int((end_dt - effective_start).total_seconds() / (60.0 * interval_minutes)) + 2)
        request_limit = min(1500, span_bars)
        key = f'{symbol.lower()}:{interval}'

        loop = asyncio.get_running_loop()
        cached = self._kline_cache.get(key)
        if cached:
            age = loop.time() - float(cached.get('fetched_at', 0.0))
            cached_start_ms = int(cached.get('start_ms', start_ms + 1))
            if age <= max(0.0, float(cache_ttl_seconds)) and cached_start_ms <= start_ms:
                bars = [
                    bar for bar in cached.get('bars', [])
                    if isinstance(bar.get('open_time'), datetime)
                    and bar['open_time'] >= effective_start
                    and bar['open_time'] <= end_dt
                ]
                return bars, history_truncated

        try:
            response = await self.client.get(
                '/fapi/v1/markPriceKlines',
                params={
                    'symbol': symbol.upper(),
                    'interval': interval,
                    'startTime': start_ms,
                    'endTime': end_ms,
                    'limit': request_limit,
                },
            )
            if response.status_code in {400, 404}:
                return [], history_truncated
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError:
            log.exception('Recent Binance USD-M mark-price history failed for %s', symbol.upper())
            return [], history_truncated

        bars: list[dict] = []
        if isinstance(payload, list):
            for row in payload:
                try:
                    open_ms = int(row[0])
                    open_price = float(row[1])
                    high = float(row[2])
                    low = float(row[3])
                    close_price = float(row[4])
                    close_ms = int(row[6])
                except (IndexError, TypeError, ValueError):
                    continue
                if min(open_price, high, low, close_price) <= 0:
                    continue
                bars.append({
                    'open_time': datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc),
                    'open': open_price,
                    'high': high,
                    'low': low,
                    'close': close_price,
                    'close_time': datetime.fromtimestamp(close_ms / 1000, tz=timezone.utc),
                })

        self._kline_cache[key] = {
            'fetched_at': loop.time(),
            'start_ms': start_ms,
            'bars': bars,
        }
        return bars, history_truncated

    async def funding_rates(
        self,
        symbol: str,
        start: datetime,
        end: datetime | None = None,
    ) -> list[tuple[datetime, float]]:
        """Fetch published USD-M funding settlements for paper accounting."""
        end = end or datetime.now(timezone.utc)
        start = start.astimezone(timezone.utc) if start.tzinfo else start.replace(tzinfo=timezone.utc)
        end = end.astimezone(timezone.utc) if end.tzinfo else end.replace(tzinfo=timezone.utc)
        try:
            response = await self.client.get(
                '/fapi/v1/fundingRate',
                params={
                    'symbol': symbol.upper(),
                    'startTime': int(start.timestamp() * 1000),
                    'endTime': int(end.timestamp() * 1000),
                    'limit': 100,
                },
            )
            if response.status_code in {400, 404}:
                return []
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError:
            log.exception('Funding-rate lookup failed for %s', symbol.upper())
            return []
        rates: list[tuple[datetime, float]] = []
        if isinstance(payload, list):
            for item in payload:
                try:
                    rate = float(item['fundingRate'])
                    at = datetime.fromtimestamp(int(item['fundingTime']) / 1000, tz=timezone.utc)
                except (KeyError, TypeError, ValueError):
                    continue
                rates.append((at, rate))
        return rates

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

    async def reconcile_tracked_symbols(self) -> int:
        """Recover live mark coverage for every contract backing an open paper lot.

        Restored paper state can contain dynamic contracts that were discovered
        by a previous process and are therefore absent from the configured symbol
        list. The registry is rebuilt while the paper account is restored. This
        reconciliation performs an immediate REST refresh and, while the feed is
        running, restores a missing WebSocket listener. It also refreshes stale
        marks during transient WebSocket outages instead of leaving an open lot
        unpriced indefinitely.
        """

        tracked = sorted(tracked_market_symbols())
        if not tracked:
            return 0

        semaphore = asyncio.Semaphore(6)

        async def recover(symbol: str) -> bool:
            key = symbol.lower()
            current = self.get(key)
            task = self._tasks.get(key)
            listener_missing = self._running and (task is None or task.done())
            if (
                key in self.symbols
                and current is not None
                and self._is_fresh(current)
                and not listener_missing
            ):
                return False
            async with semaphore:
                return await self.ensure_price(symbol) is not None

        results = await asyncio.gather(*(recover(symbol) for symbol in tracked))
        return sum(1 for recovered in results if recovered)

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
            while True:
                try:
                    await self.reconcile_tracked_symbols()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception('Open-paper mark-price reconciliation failed')
                await asyncio.sleep(5)
        finally:
            self._running = False
            for task in self._tasks.values():
                task.cancel()
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
            self._tasks.clear()
            self.connected_streams.clear()

    async def close(self) -> None:
        await self.client.aclose()