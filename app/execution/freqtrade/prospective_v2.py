import asyncio
import json
from datetime import datetime, timezone
from typing import Any

import aiosqlite

from .client import FreqtradeClient, FreqtradeClientError
from .journal import FreqtradeJournal
from .models import FreqtradeOpportunity, FreqtradePairFrame


V2_RESEARCH_VERSION = 'v2-short-tc-rsi44-ema058'
V2_RULE = {
    'side': 'SHORT',
    'signal_class': 'trend_continuation',
    'technical_strength_min': 80.0,
    'rsi_min': 44.0,
    'rsi_max': 48.0,
    'ema_distance_atr_max': 0.58,
    'stop_atr_multiple': 1.0,
    'take_profit_rr': 2.0,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).astimezone(timezone.utc).isoformat()


def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif value:
        try:
            parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def evaluate_v2_candidate(opportunity: FreqtradeOpportunity) -> tuple[bool, str]:
    """Evaluate the frozen prospective V2 rule without changing V1 behavior."""
    if opportunity.side != V2_RULE['side']:
        return False, 'side_not_short'
    if str(opportunity.signal_class or '').lower() != V2_RULE['signal_class']:
        return False, 'not_trend_continuation'

    strength = _num(opportunity.technical_strength)
    rsi = _num((opportunity.indicators or {}).get('rsi'))
    distance = _num((opportunity.indicators or {}).get('ema_distance_atr'))
    atr = _num((opportunity.indicators or {}).get('atr'))

    if strength is None or strength < float(V2_RULE['technical_strength_min']):
        return False, 'technical_strength_below_80'
    if rsi is None:
        return False, 'rsi_missing'
    if not (float(V2_RULE['rsi_min']) <= rsi <= float(V2_RULE['rsi_max'])):
        return False, 'rsi_outside_44_48'
    if distance is None:
        return False, 'ema_distance_missing'
    if distance > float(V2_RULE['ema_distance_atr_max']):
        return False, 'ema_distance_above_0_58_atr'
    if atr is None or atr <= 0:
        return False, 'atr_missing_or_invalid'
    if opportunity.close_price is None or float(opportunity.close_price) <= 0:
        return False, 'entry_price_missing_or_invalid'
    if opportunity.candle_at is None:
        return False, 'signal_candle_timestamp_missing'
    return True, 'matched'


def _metric(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [
        row for row in rows
        if int(row.get('research_scored') or 0) == 1
        and _num(row.get('realized_r')) is not None
    ]
    values = [float(row['realized_r']) for row in scored]
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    positive = sum(wins)
    negative = abs(sum(losses))
    # Keep API JSON standards-compliant: no Infinity when the early cohort has
    # winners but no losses yet. The dashboard renders None as unavailable.
    profit_factor = (positive / negative) if negative > 0 else None
    return {
        'closed': sum(1 for row in rows if row.get('status') == 'closed'),
        'scored': len(values),
        'excluded': sum(
            1 for row in rows
            if row.get('status') == 'closed' and int(row.get('research_scored') or 0) == 0
        ),
        'win_rate': (len(wins) / len(values)) if values else None,
        'expectancy_r': (sum(values) / len(values)) if values else None,
        'profit_factor_r': profit_factor,
        'avg_win_r': (sum(wins) / len(wins)) if wins else None,
        'avg_loss_r': (sum(losses) / len(losses)) if losses else None,
    }


class FreqtradeProspectiveV2Research:
    """Prospective, research-only V2 cohort independent of V1 native/shadow state.

    Every matching opportunity is frozen immediately with the same 1 ATR stop and
    2R target used by the Phase-5 Freqtrade research plan. This class never mutates
    Freqtrade and never changes the V1 intent state machine.
    """

    def __init__(
        self,
        client: FreqtradeClient,
        journal: FreqtradeJournal,
        database_path: str,
        *,
        enabled: bool = True,
        universe_symbols: list[str] | set[str] | tuple[str, ...] = (),
        timeframe: str = '5m',
        concurrency: int = 4,
    ) -> None:
        self.client = client
        self.journal = journal
        self.path = str(database_path)
        self.enabled = bool(enabled)
        self.timeframe = str(timeframe or '5m')
        self.universe = {str(value).upper() for value in universe_symbols if str(value).strip()}
        self.concurrency = max(1, min(int(concurrency), 12))
        self._ready = False
        self.last_error: str | None = None
        self.last_run_at: datetime | None = None

    async def init(self) -> None:
        if self._ready:
            return
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('PRAGMA busy_timeout=15000')
            await db.executescript('''
                CREATE TABLE IF NOT EXISTS freqtrade_v2_research (
                    research_key TEXT PRIMARY KEY,
                    research_version TEXT NOT NULL,
                    opportunity_key TEXT NOT NULL,
                    source_intent_id TEXT,
                    pair TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    signal_class TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    signal_candle_at TEXT NOT NULL,
                    technical_snapshot_json TEXT NOT NULL DEFAULT '{}',
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_price REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    opened_at TEXT NOT NULL,
                    last_price REAL,
                    close_price REAL,
                    exit_reason TEXT,
                    research_scored INTEGER,
                    research_exclusion_reason TEXT,
                    realized_r REAL,
                    holding_seconds REAL,
                    closed_at TEXT,
                    updated_at TEXT NOT NULL,
                    UNIQUE(research_version, opportunity_key)
                );
                CREATE INDEX IF NOT EXISTS idx_freqtrade_v2_status
                    ON freqtrade_v2_research(research_version, status, updated_at);
                CREATE INDEX IF NOT EXISTS idx_freqtrade_v2_pair
                    ON freqtrade_v2_research(pair, status);
            ''')
            await db.commit()
        self._ready = True

    async def capture(self, opportunities: list[FreqtradeOpportunity]) -> int:
        if not self.enabled:
            return 0
        await self.init()
        captured = 0
        now = _iso()
        for opportunity in opportunities:
            if self.universe and opportunity.symbol.upper() not in self.universe:
                continue
            matched, _ = evaluate_v2_candidate(opportunity)
            if not matched:
                continue
            entry = float(opportunity.close_price)
            atr = float(opportunity.indicators['atr'])
            risk = atr * float(V2_RULE['stop_atr_multiple'])
            stop = entry + risk
            target = entry - (risk * float(V2_RULE['take_profit_rr']))
            intent = await self.journal.get_intent_by_idempotency_key(
                f'freqtrade-opportunity:{opportunity.key}'
            )
            source_intent_id = str(intent['id']) if intent and intent.get('id') else None
            snapshot = {
                'research_version': V2_RESEARCH_VERSION,
                'rule': dict(V2_RULE),
                'strategy': opportunity.strategy,
                'timeframe': opportunity.timeframe,
                'signal_class': opportunity.signal_class,
                'technical_strength': opportunity.technical_strength,
                'signal_candle_at': opportunity.candle_at.isoformat(),
                'close_price': entry,
                'indicators': dict(opportunity.indicators or {}),
                'planned_stop_loss': stop,
                'planned_target': target,
                'planned_rr': float(V2_RULE['take_profit_rr']),
                'universe_member': True,
            }
            research_key = f'{V2_RESEARCH_VERSION}|{opportunity.key}'
            async with aiosqlite.connect(self.path, timeout=15) as db:
                cur = await db.execute('''
                    INSERT OR IGNORE INTO freqtrade_v2_research (
                        research_key,research_version,opportunity_key,source_intent_id,
                        pair,symbol,side,signal_class,timeframe,signal_candle_at,
                        technical_snapshot_json,entry_price,stop_loss,target_price,
                        status,opened_at,last_price,updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ''', (
                    research_key, V2_RESEARCH_VERSION, opportunity.key, source_intent_id,
                    opportunity.pair, opportunity.symbol, opportunity.side,
                    opportunity.signal_class, opportunity.timeframe,
                    opportunity.candle_at.isoformat(), json.dumps(snapshot),
                    entry, stop, target, 'open', now, entry, now,
                ))
                await db.commit()
            captured += max(0, int(cur.rowcount or 0))
        return captured

    async def list_open(self, limit: int = 1000) -> list[dict[str, Any]]:
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                '''SELECT * FROM freqtrade_v2_research
                   WHERE research_version=? AND status='open'
                   ORDER BY opened_at ASC LIMIT ?''',
                (V2_RESEARCH_VERSION, max(1, int(limit))),
            )
            return [dict(row) for row in await cur.fetchall()]

    async def manage_open(self) -> None:
        if not self.enabled:
            return
        await self.init()
        self.last_run_at = _now()
        rows = await self.list_open()
        if not rows:
            self.last_error = None
            return

        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(str(row['pair']), []).append(row)
        semaphore = asyncio.Semaphore(self.concurrency)

        async def fetch(pair: str) -> tuple[str, FreqtradePairFrame | None, str | None]:
            async with semaphore:
                try:
                    frame = await self.client.pair_candles(pair, self.timeframe, limit=100)
                    return pair, frame, None
                except FreqtradeClientError as exc:
                    return pair, None, str(exc)

        fetched = await asyncio.gather(*(fetch(pair) for pair in grouped))
        errors: list[str] = []
        for pair, frame, error in fetched:
            if error or frame is None:
                errors.append(f'{pair}: {error or "no frame"}')
                continue
            await self._score_pair(grouped[pair], frame)
        self.last_error = '; '.join(errors[:5]) if errors else None

    async def _score_pair(self, rows: list[dict[str, Any]], frame: FreqtradePairFrame) -> None:
        candles: list[tuple[datetime, float | None, float | None, float | None]] = []
        for raw in frame.rows:
            at = _dt(raw.get('date'))
            close = _num(raw.get('close'))
            if at is None or close is None:
                continue
            candles.append((at, _num(raw.get('high')), _num(raw.get('low')), close))
        candles.sort(key=lambda item: item[0])
        if not candles:
            return

        for row in rows:
            signal_at = _dt(row.get('signal_candle_at'))
            if signal_at is None:
                await self._close(
                    row,
                    close_price=None,
                    reason='V2_SIGNAL_CANDLE_TIMESTAMP_MISSING',
                    scored=False,
                    exclusion='Cannot prove post-entry candle ordering.',
                )
                continue
            stop = float(row['stop_loss'])
            target = float(row['target_price'])
            closed = False
            last_close = None
            for candle_at, high, low, close in candles:
                if candle_at <= signal_at:
                    continue
                last_close = close
                if high is None or low is None:
                    continue
                stop_hit = high >= stop
                target_hit = low <= target
                if stop_hit and target_hit:
                    await self._close(
                        row,
                        close_price=None,
                        reason='V2_AMBIGUOUS_BOTH_TOUCHED_SAME_CANDLE',
                        scored=False,
                        exclusion='Both 1-ATR stop and 2R target were inside the same 5m candle.',
                        closed_at=candle_at,
                    )
                    closed = True
                    break
                if stop_hit:
                    await self._close(row, close_price=stop, reason='V2_SL', scored=True, closed_at=candle_at)
                    closed = True
                    break
                if target_hit:
                    await self._close(row, close_price=target, reason='V2_TP', scored=True, closed_at=candle_at)
                    closed = True
                    break
            if not closed and last_close is not None:
                await self._touch(row['research_key'], last_close)

    async def _touch(self, research_key: str, price: float) -> None:
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute(
                '''UPDATE freqtrade_v2_research SET last_price=?,updated_at=?
                   WHERE research_key=? AND status='open' ''',
                (float(price), _iso(), str(research_key)),
            )
            await db.commit()

    async def _close(
        self,
        row: dict[str, Any],
        *,
        close_price: float | None,
        reason: str,
        scored: bool,
        exclusion: str | None = None,
        closed_at: datetime | None = None,
    ) -> None:
        entry = float(row['entry_price'])
        stop = float(row['stop_loss'])
        close = _num(close_price)
        realized_r = None
        if scored and close is not None:
            risk = max(abs(stop - entry), 1e-12)
            realized_r = (entry - close) / risk  # V2 is frozen SHORT-only.
        close_dt = closed_at or _now()
        opened = _dt(row.get('opened_at')) or close_dt
        holding = max(0.0, (close_dt - opened).total_seconds())
        async with aiosqlite.connect(self.path, timeout=15) as db:
            await db.execute('''
                UPDATE freqtrade_v2_research
                SET status='closed',last_price=?,close_price=?,exit_reason=?,
                    research_scored=?,research_exclusion_reason=?,realized_r=?,
                    holding_seconds=?,closed_at=?,updated_at=?
                WHERE research_key=? AND status='open'
            ''', (
                close, close, reason, 1 if scored else 0, exclusion, realized_r,
                holding, close_dt.isoformat(), _iso(), str(row['research_key']),
            ))
            await db.commit()

    async def _all_rows(self) -> list[dict[str, Any]]:
        """Return V2 rows and classify the corresponding V1 representation safely."""
        await self.init()
        async with aiosqlite.connect(self.path, timeout=15) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                '''SELECT * FROM freqtrade_v2_research
                   WHERE research_version=? ORDER BY opened_at DESC''',
                (V2_RESEARCH_VERSION,),
            )
            rows = [dict(row) for row in await cur.fetchall()]

            table_cur = await db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?)",
                ('freqtrade_shadow_executions', 'freqtrade_dryrun_executions'),
            )
            existing = {str(row['name']) for row in await table_cur.fetchall()}
            shadow_ids: set[str] = set()
            native_ids: set[str] = set()
            if 'freqtrade_shadow_executions' in existing:
                ids_cur = await db.execute('SELECT intent_id FROM freqtrade_shadow_executions')
                shadow_ids = {str(row['intent_id']) for row in await ids_cur.fetchall()}
            if 'freqtrade_dryrun_executions' in existing:
                ids_cur = await db.execute('SELECT intent_id FROM freqtrade_dryrun_executions')
                native_ids = {str(row['intent_id']) for row in await ids_cur.fetchall()}

        for row in rows:
            intent_id = str(row.get('source_intent_id') or '')
            if intent_id and intent_id in shadow_ids:
                row['underlying_mode'] = 'shadow'
            elif intent_id and intent_id in native_ids:
                row['underlying_mode'] = 'native'
            else:
                row['underlying_mode'] = 'unresolved'
        return rows

    async def payload(self, recent_limit: int = 50) -> dict[str, Any]:
        if not self.enabled:
            return {
                'enabled': False,
                'version': V2_RESEARCH_VERSION,
                'rule': dict(V2_RULE),
                'summary': {},
                'by_underlying_mode': [],
                'recent': [],
                'last_error': self.last_error,
            }
        try:
            rows = await self._all_rows()
            summary = _metric(rows)
            summary.update({
                'open': sum(1 for row in rows if row.get('status') == 'open'),
                'captured': len(rows),
                'distinct_pairs': len({row.get('pair') for row in rows if row.get('pair')}),
                'distinct_signal_candles': len({
                    row.get('signal_candle_at') for row in rows if row.get('signal_candle_at')
                }),
            })
            by_mode = []
            for mode in ('native', 'shadow', 'unresolved'):
                subset = [row for row in rows if row.get('underlying_mode') == mode]
                if not subset:
                    continue
                metric = _metric(subset)
                metric['key'] = mode
                metric['captured'] = len(subset)
                by_mode.append(metric)
            recent = []
            for row in rows[:max(1, int(recent_limit))]:
                item = dict(row)
                try:
                    item['technical_snapshot'] = json.loads(item.pop('technical_snapshot_json') or '{}')
                except (TypeError, json.JSONDecodeError):
                    item['technical_snapshot'] = {}
                    item.pop('technical_snapshot_json', None)
                recent.append(item)
            return {
                'enabled': True,
                'version': V2_RESEARCH_VERSION,
                'rule': dict(V2_RULE),
                'universe_symbols': sorted(self.universe),
                'summary': summary,
                'by_underlying_mode': by_mode,
                'recent': recent,
                'last_run_at': self.last_run_at.isoformat() if self.last_run_at else None,
                'last_error': self.last_error,
            }
        except Exception as exc:
            self.last_error = f'Prospective V2 research payload failed: {exc}'
            return {
                'enabled': True,
                'version': V2_RESEARCH_VERSION,
                'rule': dict(V2_RULE),
                'summary': {},
                'by_underlying_mode': [],
                'recent': [],
                'last_error': self.last_error,
            }
