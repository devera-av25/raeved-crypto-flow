import asyncio
from datetime import datetime, timedelta, timezone

from .models import MarketSnapshot
from .store import Store


OUTCOME_WINDOWS = (
    (30, '30s'),
    (60, '1m'),
    (300, '5m'),
    (900, '15m'),
    (1800, '30m'),
)


class OutcomeTracker:
    """Measure Binance movement after signal detection without executing trades."""

    def __init__(self, store: Store, market):
        self.store = store
        self.market = market
        self._tasks: set[asyncio.Task] = set()

    async def register(
        self,
        signal_id: int,
        symbol: str,
        direction: str,
        snapshot: MarketSnapshot | None,
    ) -> None:
        if not snapshot:
            return
        baseline_at = datetime.now(timezone.utc)
        await self.store.create_outcome(signal_id, symbol, direction, snapshot.price, baseline_at)
        task = asyncio.create_task(
            self._sample_windows(signal_id, symbol, direction, snapshot.price, baseline_at),
            name=f'outcome-{signal_id}-{symbol.lower()}',
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _sample_windows(
        self,
        signal_id: int,
        symbol: str,
        direction: str,
        baseline_price: float,
        baseline_at: datetime,
        pending_labels: set[str] | None = None,
        recovering: bool = False,
    ) -> None:
        multiplier = 1.0 if direction == 'bullish' else -1.0 if direction == 'bearish' else 0.0
        for seconds, label in OUTCOME_WINDOWS:
            if pending_labels is not None and label not in pending_labels:
                continue
            target_at = baseline_at + timedelta(seconds=seconds)
            delay = max(0.0, (target_at - datetime.now(timezone.utc)).total_seconds())
            await asyncio.sleep(delay)

            snapshot = None
            if recovering and target_at <= datetime.now(timezone.utc):
                historical_price = getattr(self.market, 'historical_price', None)
                if historical_price:
                    snapshot, _ = await historical_price(symbol, target_at)
            if snapshot is None:
                snapshot = await self.market.refresh_price(symbol)
            if snapshot is None or baseline_price <= 0:
                continue

            raw_return = ((snapshot.price / baseline_price) - 1.0) * 100.0
            directional_return = raw_return * multiplier
            await self.store.update_outcome(
                signal_id,
                label,
                snapshot.price,
                round(raw_return, 6),
                round(directional_return, 6),
            )

    async def resume_pending(self) -> int:
        rows = await self.store.pending_outcomes()
        resumed = 0
        for row in rows:
            try:
                baseline_at = datetime.fromisoformat(str(row['baseline_at']).replace('Z', '+00:00'))
                if baseline_at.tzinfo is None:
                    baseline_at = baseline_at.replace(tzinfo=timezone.utc)
                baseline_price = float(row['baseline_price'])
            except (KeyError, TypeError, ValueError):
                continue

            pending = {
                label
                for _seconds, label in OUTCOME_WINDOWS
                if row.get(f'price_{label}') is None
            }
            if not pending:
                continue

            task = asyncio.create_task(
                self._sample_windows(
                    int(row['signal_id']),
                    str(row['symbol']),
                    str(row['direction']),
                    baseline_price,
                    baseline_at,
                    pending,
                    recovering=True,
                ),
                name=f"outcome-resume-{row['signal_id']}",
            )
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            resumed += 1
        return resumed

    async def close(self) -> None:
        tasks = set(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
