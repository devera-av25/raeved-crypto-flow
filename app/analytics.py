import asyncio
from datetime import datetime, timezone

from .entry import EntryGateResult
from .models import MarketSnapshot, Signal, SocialPost
from .store import Store


OUTCOME_WINDOWS = (
    (30, '30s'),
    (60, '1m'),
    (300, '5m'),
    (900, '15m'),
)


class OutcomeTracker:
    """Measure what happens after every research signal, traded or not.

    The tracker deliberately observes signals below the execution threshold too.
    That allows the dashboard to calibrate score thresholds from evidence rather
    than assuming that only currently-actionable signals are worth measuring.
    """

    def __init__(self, store: Store, market):
        self.store = store
        self.market = market
        self._tasks: set[asyncio.Task] = set()

    async def register(
        self,
        signal_id: int,
        signal: Signal,
        post: SocialPost,
        ai_started_at: datetime,
        ai_completed_at: datetime,
        snapshot: MarketSnapshot | None,
        price_ready_at: datetime | None,
        entry_gate: EntryGateResult | None = None,
    ) -> None:
        baseline_at = datetime.now(timezone.utc) if snapshot else None
        await self.store.create_signal_outcome(
            signal_id=signal_id,
            signal=signal,
            post=post,
            ai_started_at=ai_started_at,
            ai_completed_at=ai_completed_at,
            baseline_price=snapshot.price if snapshot else None,
            baseline_at=baseline_at,
            price_ready_at=price_ready_at,
            market_supported=bool(snapshot),
            entry_gate=entry_gate,
        )
        if not snapshot or not baseline_at:
            return

        task = asyncio.create_task(
            self._sample_windows(signal_id, signal, snapshot.price),
            name=f'outcome-{signal_id}-{signal.symbol.lower()}',
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _sample_windows(self, signal_id: int, signal: Signal, baseline_price: float) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        direction = signal.analysis.direction
        multiplier = 1.0 if direction == 'bullish' else -1.0 if direction == 'bearish' else 0.0

        for seconds, label in OUTCOME_WINDOWS:
            delay = max(0.0, seconds - (loop.time() - started))
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                raise

            snapshot = self.market.get(signal.symbol.lower())
            if snapshot is None:
                snapshot = await self.market.ensure_price(signal.symbol)
            if snapshot is None or baseline_price <= 0:
                continue

            raw_return = ((snapshot.price / baseline_price) - 1.0) * 100.0
            directional_return = raw_return * multiplier
            await self.store.update_signal_outcome_sample(
                signal_id=signal_id,
                horizon=label,
                price=snapshot.price,
                raw_return_pct=round(raw_return, 6),
                directional_return_pct=round(directional_return, 6),
            )

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
