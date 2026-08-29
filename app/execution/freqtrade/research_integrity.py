from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import aiosqlite

from .dryrun_store import FreqtradeDryRunStore
from .shadow_research import FreqtradeResearchSummary, FreqtradeShadowResearch


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        out = value
    elif value:
        try:
            out = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except ValueError:
            return None
    else:
        return None
    return out.replace(tzinfo=timezone.utc) if out.tzinfo is None else out.astimezone(timezone.utc)


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def _actual_close_confirms_trigger(execution: dict[str, Any], close: float, trigger: str) -> bool:
    side = str(execution.get('side') or '').upper()
    stop = _num(execution.get('stop_loss'))
    targets = execution.get('targets') if isinstance(execution.get('targets'), list) else []
    target = _num(targets[-1]) if targets else None
    if side not in {'LONG', 'SHORT'}:
        return False
    if trigger == 'TP' and target is not None:
        return close >= target if side == 'LONG' else close <= target
    if trigger == 'SL' and stop is not None:
        return close <= stop if side == 'LONG' else close >= stop
    return False


def install_research_integrity_guards() -> None:
    """Preserve research provenance and exclude clearly suspect outcomes.

    The guards are deliberately Raeved-side only. They do not alter Freqtrade's
    strategy or mutation API and are migration-safe for the existing shared DB.
    """
    original_init = FreqtradeDryRunStore.init
    if getattr(original_init, '_raeved_research_integrity', False):
        return

    async def init_with_integrity(self: FreqtradeDryRunStore) -> None:
        await original_init(self)
        if getattr(self, '_research_integrity_ready', False):
            return
        async with aiosqlite.connect(self.path, timeout=15) as db:
            columns = {
                str(row[1]) for row in await (await db.execute(
                    'PRAGMA table_info(freqtrade_dryrun_executions)'
                )).fetchall()
            }
            additions = {
                'research_exit_trigger': 'TEXT',
                'exit_triggered_at': 'TEXT',
                'venue_exit_reason': 'TEXT',
                'research_scored': 'INTEGER NOT NULL DEFAULT 1',
                'research_exclusion_reason': 'TEXT',
            }
            for name, declaration in additions.items():
                if name not in columns:
                    await db.execute(
                        f'ALTER TABLE freqtrade_dryrun_executions ADD COLUMN {name} {declaration}'
                    )
            # Before trigger provenance was persisted, a sub-5-second force-exit
            # cannot be reconstructed reliably. Keep the raw R/PnL, but prevent it
            # from influencing formula discovery. This is intentionally conservative.
            await db.execute('''
                UPDATE freqtrade_dryrun_executions
                SET research_scored=0,
                    research_exclusion_reason=COALESCE(
                        research_exclusion_reason,
                        'legacy-immediate-force-exit-without-trigger-provenance'
                    ),
                    venue_exit_reason=COALESCE(venue_exit_reason, exit_reason)
                WHERE status='closed'
                  AND holding_seconds IS NOT NULL
                  AND holding_seconds < 5.0
                  AND COALESCE(research_exit_trigger, '') = ''
                  AND COALESCE(exit_reason, '') = 'force_exit'
            ''')
            await db.commit()
        self._research_integrity_ready = True

    async def exit_pending_with_trigger(self: FreqtradeDryRunStore, intent_id: str, reason: str) -> None:
        await self.init()
        now = _now()
        trigger = str(reason)
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                status='exit_pending',exit_reason=?,research_exit_trigger=?,
                exit_triggered_at=?,updated_at=? WHERE intent_id=?''',
                (trigger, trigger, now, now, str(intent_id)))
            await db.commit()

    async def closed_with_provenance(
        self: FreqtradeDryRunStore,
        intent_id: str,
        *,
        close_price: float | None,
        reason: str,
        pnl_abs: float | None = None,
        pnl_ratio: float | None = None,
        closed_at: datetime | str | None = None,
    ) -> None:
        await self.init()
        execution = await self.get(intent_id) or {}
        closed_dt = _dt(closed_at) or datetime.now(timezone.utc)
        close = _num(close_price)
        fill = _num(execution.get('fill_price'))
        stop = _num(execution.get('stop_loss'))
        realized_r = None
        if fill is not None and stop is not None and close is not None:
            risk = abs(fill - stop)
            if risk > 1e-12:
                directional = (close - fill) * (1.0 if execution.get('side') == 'LONG' else -1.0)
                realized_r = directional / risk

        filled_dt = _dt(execution.get('filled_at'))
        holding_seconds = max(0.0, (closed_dt - filled_dt).total_seconds()) if filled_dt else None
        existing_trigger = str(execution.get('research_exit_trigger') or '').upper()
        legacy_display = str(execution.get('exit_reason') or '').upper()
        research_trigger = existing_trigger if existing_trigger in {'TP', 'SL'} else (
            legacy_display if legacy_display in {'TP', 'SL'} else None
        )
        venue_reason = str(reason or '').strip() or None
        display_reason = research_trigger or venue_reason or 'freqtrade-position-no-longer-open'

        research_scored = int(execution.get('research_scored') if execution.get('research_scored') is not None else 1)
        exclusion_reason = execution.get('research_exclusion_reason')
        if (
            research_scored != 0
            and research_trigger in {'TP', 'SL'}
            and holding_seconds is not None
            and holding_seconds < 5.0
            and close is not None
            and not _actual_close_confirms_trigger(execution, close, research_trigger)
        ):
            research_scored = 0
            exclusion_reason = 'native-immediate-exit-fill-did-not-confirm-trigger'

        now = _now()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''UPDATE freqtrade_dryrun_executions SET
                status='closed',close_price=?,closed_at=?,exit_reason=?,venue_exit_reason=?,
                research_exit_trigger=COALESCE(research_exit_trigger,?),last_error=NULL,
                close_pnl_abs=?,close_pnl_ratio=?,realized_r=?,holding_seconds=?,
                research_scored=?,research_exclusion_reason=?,updated_at=?
                WHERE intent_id=?''', (
                    close, closed_dt.isoformat(), display_reason, venue_reason, research_trigger,
                    _num(pnl_abs), _num(pnl_ratio), realized_r, holding_seconds,
                    research_scored, exclusion_reason, now, str(intent_id),
                ))
            await db.commit()

    original_shadow_score = FreqtradeShadowResearch._score_pair_rows

    async def score_shadow_without_preentry_extrema(
        self: FreqtradeShadowResearch,
        rows: list[dict[str, Any]],
        frame,
    ) -> None:
        latest = frame.latest or {}
        candle_at = _dt(latest.get('date'))
        high = _num(latest.get('high'))
        low = _num(latest.get('low'))
        close = _num(latest.get('close'))
        if close is None:
            return

        for row in rows:
            opened_at = _dt(row.get('opened_at'))
            # Candle timestamps are candle *start* times. High/low is safe only
            # when the whole candle began at/after the frozen shadow entry.
            can_use_extrema = candle_at is not None and opened_at is not None and candle_at >= opened_at
            stop = float(row['stop_loss'])
            target = float(row['target_price'])
            long = row['side'] == 'LONG'
            if can_use_extrema and high is not None and low is not None:
                stop_hit = low <= stop if long else high >= stop
                target_hit = high >= target if long else low <= target
                if stop_hit and target_hit:
                    await self._close_shadow(
                        row,
                        close_price=None,
                        reason='SHADOW_AMBIGUOUS_BOTH_TOUCHED_SAME_CANDLE',
                        scored=False,
                    )
                    continue
                if stop_hit:
                    await self._close_shadow(row, close_price=stop, reason='SHADOW_SL', scored=True)
                    continue
                if target_hit:
                    await self._close_shadow(row, close_price=target, reason='SHADOW_TP', scored=True)
                    continue
            else:
                # The current close is observed after entry and is safe; extrema
                # from a candle which started before entry are not.
                stop_hit = close <= stop if long else close >= stop
                target_hit = close >= target if long else close <= target
                if stop_hit:
                    await self._close_shadow(row, close_price=stop, reason='SHADOW_SL_CLOSE_ONLY', scored=True)
                    continue
                if target_hit:
                    await self._close_shadow(row, close_price=target, reason='SHADOW_TP_CLOSE_ONLY', scored=True)
                    continue
            await self._touch(row['intent_id'], close)

    original_outcome = FreqtradeResearchSummary._outcome
    original_metrics = FreqtradeResearchSummary._metrics

    def outcome_with_integrity(
        item: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        origin: str,
        execution_mode: str,
    ) -> dict[str, Any]:
        outcome = original_outcome(item, snapshot, origin=origin, execution_mode=execution_mode)
        if execution_mode == 'native':
            outcome['research_scored'] = bool(int(item.get('research_scored') if item.get('research_scored') is not None else 1))
            outcome['research_exclusion_reason'] = item.get('research_exclusion_reason')
            outcome['research_exit_trigger'] = item.get('research_exit_trigger')
            outcome['venue_exit_reason'] = item.get('venue_exit_reason')
        else:
            outcome['research_scored'] = outcome.get('realized_r') is not None
            outcome['research_exclusion_reason'] = None
            outcome['research_exit_trigger'] = item.get('exit_reason')
            outcome['venue_exit_reason'] = None
        return outcome

    def metrics_with_integrity(rows: list[dict[str, Any]]) -> dict[str, Any]:
        excluded = [row for row in rows if row.get('research_scored') is False]
        scored = [
            row for row in rows
            if row.get('research_scored') is not False and _num(row.get('realized_r')) is not None
        ]
        values = [float(row['realized_r']) for row in scored]
        wins = [value for value in values if value > 0]
        losses = [value for value in values if value < 0]
        holds = [float(row['holding_seconds']) for row in rows if _num(row.get('holding_seconds')) is not None]
        positive = sum(wins)
        negative = abs(sum(losses))
        return {
            'closed': len(rows),
            'scored': len(scored),
            'excluded': len(excluded),
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': len(wins) / len(scored) if scored else None,
            'expectancy_r': sum(values) / len(values) if values else None,
            'avg_win_r': sum(wins) / len(wins) if wins else None,
            'avg_loss_r': sum(losses) / len(losses) if losses else None,
            'profit_factor_r': positive / negative if negative > 1e-12 else None,
            'avg_holding_seconds': sum(holds) / len(holds) if holds else None,
        }

    init_with_integrity._raeved_research_integrity = True  # type: ignore[attr-defined]
    init_with_integrity._raeved_research_integrity_original = original_init  # type: ignore[attr-defined]
    FreqtradeDryRunStore.init = init_with_integrity  # type: ignore[assignment]
    FreqtradeDryRunStore.exit_pending = exit_pending_with_trigger  # type: ignore[assignment]
    FreqtradeDryRunStore.closed = closed_with_provenance  # type: ignore[assignment]
    FreqtradeShadowResearch._score_pair_rows = score_shadow_without_preentry_extrema  # type: ignore[assignment]
    FreqtradeResearchSummary._outcome = staticmethod(outcome_with_integrity)  # type: ignore[assignment]
    FreqtradeResearchSummary._metrics = staticmethod(metrics_with_integrity)  # type: ignore[assignment]


install_research_integrity_guards()
