import asyncio
from datetime import datetime, timedelta, timezone

from .models import MarketSnapshot, Signal, SocialPost
from .store import Store


OUTCOME_WINDOWS = (
    (30, '30s'),
    (60, '1m'),
    (300, '5m'),
    (900, '15m'),
    (1800, '30m'),
)


class OutcomeTracker:
    """Measure source-time context and what happens after Raeved detects a signal.

    Two market references are deliberately kept separate:
    - source-time price: historical Binance USD-M futures price nearest the
      original Threads timestamp; useful for judging the original caller;
    - detection baseline: live mark price available when Raeved processed the
      signal; this remains the baseline for 30s/1m/5m/15m/30m reaction analytics and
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
            self._sample_windows(signal_id, signal.symbol, signal.analysis.direction, snapshot.price, baseline_at),
            name=f'outcome-{signal_id}-{signal.symbol.lower()}',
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
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                raise

            snapshot = None
            # After a restart, use a source-time historical reference for elapsed
            # horizons instead of incorrectly recording the current price as 15m.
            if recovering and target_at <= datetime.now(timezone.utc):
                historical_price = getattr(self.market, 'historical_price', None)
                if historical_price is not None:
                    try:
                        snapshot, _ = await historical_price(symbol, target_at)
                    except Exception:
                        snapshot = None
            if snapshot is None:
                snapshot = await self.market.refresh_price(symbol)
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

    async def resume_pending(self) -> int:
        """Resume unfinished outcome horizons after an application restart."""
        pending = await self.store.pending_outcome_samples()
        resumed = 0
        for row in pending:
            baseline_at = _utc_datetime(row.get('baseline_at'))
            baseline_price = row.get('baseline_price')
            if baseline_at is None or baseline_price is None:
                continue
            # Database columns use price_30s, price_1m, etc.; retain the mapping
            # explicitly so changes to display labels cannot silently break recovery.
            labels = {
                label for label, column in {'30s': 'price_30s', '1m': 'price_1m', '5m': 'price_5m', '15m': 'price_15m'}.items()
                if row.get(column) is None
            }
            task = asyncio.create_task(
                self._sample_windows(
                    int(row['signal_id']), str(row['symbol']), str(row['direction']),
                    float(baseline_price), baseline_at, labels, recovering=True,
                ),
                name=f"outcome-resume-{row['signal_id']}-{str(row['symbol']).lower()}",
            )
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            resumed += 1
        return resumed

    async def close(self) -> None:
        # Let work that is already due finish first. This makes zero-delay test
        # windows deterministic and preserves samples that completed just as the
        # application began shutdown, without waiting for future 30s/15m windows.
        pending = set(self._tasks)
        if pending:
            _done, pending = await asyncio.wait(pending, timeout=1.0)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()


def _utc_datetime(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
