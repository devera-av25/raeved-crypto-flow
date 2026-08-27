import asyncio
from datetime import datetime, timezone

from .models import MarketSnapshot, Signal, SocialPost
from .store import Store


OUTCOME_WINDOWS = (
    (30, '30s'),
    (60, '1m'),
    (300, '5m'),
    (900, '15m'),
)


class OutcomeTracker:
    """Measure source-time context and what happens after Raeved detects a signal.

    Two market references are deliberately kept separate:
    - source-time price: historical Binance USD-M futures price nearest the
      original Threads timestamp; useful for judging the original caller;
    - detection baseline: live mark price available when Raeved processed the
      signal; this remains the baseline for 30s/1m/5m/15m reaction analytics and
      is the realistic price context for Raeved execution.

    Each scheduled horizon requests a fresh public USD-M mark price. This is
    intentionally independent of WebSocket freshness: if a live stream stalls,
    the research layer must not keep reusing the original baseline and report
    misleading 0.00% returns.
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
    ) -> None:
        baseline_at = datetime.now(timezone.utc) if snapshot else None

        source_snapshot = None
        source_price_method = None
        historical_price = getattr(self.market, 'historical_price', None)
        if snapshot and historical_price is not None:
            try:
                source_snapshot, source_price_method = await historical_price(signal.symbol, post.created_at)
            except Exception:
                # Historical context must never block live research/execution.
                source_snapshot = None
                source_price_method = None

        source_to_detection_return = None
        source_to_detection_directional_return = None
        if snapshot and source_snapshot and source_snapshot.price > 0:
            source_to_detection_return = ((snapshot.price / source_snapshot.price) - 1.0) * 100.0
            direction = signal.analysis.direction
            multiplier = 1.0 if direction == 'bullish' else -1.0 if direction == 'bearish' else 0.0
            source_to_detection_directional_return = source_to_detection_return * multiplier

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
            source_time_price=source_snapshot.price if source_snapshot else None,
            source_time_price_at=source_snapshot.event_time if source_snapshot else None,
            source_time_price_method=source_price_method,
            source_to_detection_return_pct=(
                round(source_to_detection_return, 6)
                if source_to_detection_return is not None
                else None
            ),
            source_to_detection_directional_return_pct=(
                round(source_to_detection_directional_return, 6)
                if source_to_detection_directional_return is not None
                else None
            ),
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

            # Explicit REST refresh guarantees a new public mark-price sample
            # even if the background WebSocket is disconnected or stale.
            snapshot = await self.market.refresh_price(signal.symbol)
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
