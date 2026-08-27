import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import truststore
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

truststore.inject_into_ssl()

from .ai import DeepSeekAnalyzer, is_current_signal_candidate, should_cancel_prior_signal
from .analytics import OutcomeTracker
from .config import get_settings
from .dashboard import dashboard_html
from .derived_plan import derive_raeved_plan
from .dynamic_signal import CANDIDATE_EVENT_TYPES, evaluate_dynamic_signal
from .market import BinanceFuturesPriceFeed
from .models import RuntimeSettingsUpdate, SocialPost
from .paper import FuturesPaperExecutor, SignalEngine
from .social import ThreadsCliProvider, ThreadsOfficialProvider
from .store import Store
from .viability import LIFECYCLE_TYPES
from .viability_ui import viability_ui_injection

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)
settings = get_settings()
store = Store(settings.database_path)
market = BinanceFuturesPriceFeed(
    settings.binance_futures_ws_base,
    settings.symbols,
    rest_base=settings.binance_futures_rest_base,
)
ai = DeepSeekAnalyzer(settings.deepseek_api_key, settings.deepseek_base_url, settings.deepseek_model)
# The SignalEngine threshold is only a semantic source-quality floor. Live
# tradeability is decided separately by deterministic market viability.
signals = SignalEngine(settings.min_source_score)
paper = FuturesPaperExecutor(
    settings.starting_cash_usdt,
    settings.max_position_pct,
    settings.max_asset_exposure_pct,
    fee_rate=settings.paper_fee_rate,
    slippage_rate=settings.paper_slippage_rate,
    leverage=settings.paper_leverage,
)

if settings.threads_provider.strip().lower() == 'official':
    social = ThreadsOfficialProvider(
        access_token=settings.threads_access_token,
        watchlist=settings.watchlist,
        api_base=settings.threads_api_base,
        poll_seconds=settings.threads_poll_seconds,
    )
else:
    social = ThreadsCliProvider(
        cli_path=settings.threads_cli_path,
        watchlist=settings.watchlist,
        poll_seconds=settings.threads_poll_seconds,
        fetch_limit=settings.threads_fetch_limit,
        max_post_age_seconds=settings.threads_max_post_age_seconds,
    )

outcomes = OutcomeTracker(store, market)
# In-memory candidates are intentionally cheap and deterministic: DeepSeek is
# called once per post; this registry only re-evaluates Binance market movement.
active_candidates: dict[int, dict] = {}


def _normalize_watchlist(values: list[str]) -> list[str]:
    result = []
    seen = set()
    for value in values:
        username = str(value).strip().lstrip('@')
        if not username or username.lower() in seen:
            continue
        seen.add(username.lower())
        result.append(username)
    return result


def _base_runtime_settings() -> dict:
    return {
        'min_source_score': float(settings.min_source_score),
        # Backwards-compatible name: this is the market viability threshold.
        'min_signal_score': float(settings.min_signal_score),
        'max_position_pct': float(settings.max_position_pct),
        'max_asset_exposure_pct': float(settings.max_asset_exposure_pct),
        'paper_fee_rate': float(settings.paper_fee_rate),
        'paper_slippage_rate': float(settings.paper_slippage_rate),
        'paper_leverage': float(settings.paper_leverage),
        'threads_poll_seconds': int(settings.threads_poll_seconds),
        'threads_fetch_limit': int(settings.threads_fetch_limit),
        'threads_max_post_age_seconds': int(settings.threads_max_post_age_seconds),
        'threads_watchlist': list(settings.watchlist),
        'analytics_snapshot_seconds': int(settings.analytics_snapshot_seconds),
        'entry_max_deviation_pct': float(settings.entry_max_deviation_pct),
        'no_entry_max_age_seconds': int(settings.no_entry_max_age_seconds),
    }


runtime_values = _base_runtime_settings()


def _apply_runtime_settings(values: dict) -> None:
    if 'threads_watchlist' in values:
        values = dict(values)
        values['threads_watchlist'] = _normalize_watchlist(values['threads_watchlist'])

    runtime_values.update(values)
    signals.min_score = float(runtime_values['min_source_score'])
    paper.max_position_pct = float(runtime_values['max_position_pct'])
    paper.max_asset_exposure_pct = float(runtime_values['max_asset_exposure_pct'])
    paper.fee_rate = float(runtime_values['paper_fee_rate'])
    paper.slippage_rate = float(runtime_values['paper_slippage_rate'])
    paper.leverage = float(runtime_values['paper_leverage'])

    social.watchlist = list(runtime_values['threads_watchlist'])
    social.poll_seconds = max(5, int(runtime_values['threads_poll_seconds']))
    if hasattr(social, 'fetch_limit'):
        social.fetch_limit = max(1, min(int(runtime_values['threads_fetch_limit']), 50))
    if hasattr(social, 'max_post_age_seconds'):
        social.max_post_age_seconds = max(0, int(runtime_values['threads_max_post_age_seconds']))


def _parse_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _call_side(direction: str) -> str:
    return 'LONG' if direction == 'bullish' else 'SHORT' if direction == 'bearish' else 'NONE'


def _cancel_source_candidates(username: str, symbol: str) -> None:
    for signal_id, candidate in list(active_candidates.items()):
        signal = candidate.get('signal')
        if signal and signal.username == username and signal.symbol == symbol:
            active_candidates.pop(signal_id, None)


def _asset_symbol(asset: str) -> str | None:
    value = str(asset or '').strip().upper().lstrip('$#')
    value = value.replace('/USDT', '').replace('-USDT', '').replace('_USDT', '')
    if value.endswith('USDT') and len(value) > 4:
        value = value[:-4]
    value = ''.join(char for char in value if char.isalnum())
    if not value or value == 'USDT':
        return None
    return f'{value}USDT'


async def _assess_candidate(candidate: dict, current_snapshot=None):
    signal = candidate['signal']
    post = candidate['post']
    side = candidate['call_side']
    now = datetime.now(timezone.utc)
    snapshot = current_snapshot or await market.ensure_price(signal.symbol)
    if not snapshot:
        return None

    baseline_at = candidate['baseline_at']
    history_start = min(
        _parse_datetime(post.created_at) or now,
        baseline_at - timedelta(minutes=20),
        now - timedelta(minutes=16),
    )
    bars, history_truncated = await market.mark_price_klines(signal.symbol, history_start, now)
    source_plan = signal.analysis.trade_plan
    raeved_plan = derive_raeved_plan(
        side=side,
        baseline_price=candidate['baseline_price'],
        baseline_at=baseline_at,
        bars=bars,
        entry_low=source_plan.entry_low,
        entry_high=source_plan.entry_high,
        entry_kind=source_plan.entry_kind,
        targets=source_plan.targets,
        stop_loss=source_plan.stop_loss,
    )
    return evaluate_dynamic_signal(
        source_score=signal.score,
        source_score_floor=float(runtime_values['min_source_score']),
        viability_threshold=float(runtime_values['min_signal_score']),
        event_type=signal.analysis.event_type,
        side=side,
        current_price=snapshot.price,
        post_created_at=post.created_at,
        plan_start_at=baseline_at,
        source_time_price=candidate.get('source_time_price'),
        source_entry_kind=source_plan.entry_kind,
        raeved_plan=raeved_plan,
        bars=bars,
        max_chase_pct=float(runtime_values['entry_max_deviation_pct']) * 100.0,
        no_entry_max_age_seconds=int(runtime_values['no_entry_max_age_seconds']),
        now=now,
        history_truncated=history_truncated,
    )


async def _evaluate_candidate(signal_id: int) -> None:
    candidate = active_candidates.get(signal_id)
    if not candidate or candidate.get('executed'):
        return

    post = candidate['post']
    now = datetime.now(timezone.utc)
    post_time = _parse_datetime(post.created_at) or now
    max_age = max(60, int(runtime_values['threads_max_post_age_seconds']))
    if (now - post_time).total_seconds() > max_age:
        active_candidates.pop(signal_id, None)
        return

    signal = candidate['signal']
    snapshot = await market.ensure_price(signal.symbol)
    if not snapshot:
        return
    assessment = await _assess_candidate(candidate, snapshot)
    if assessment is None:
        return
    candidate['last_assessment'] = assessment

    viability = assessment.viability
    terminal = {'invalidated', 'targets_complete', 'stale_market_call', 'update_only'}
    if viability.status in terminal:
        active_candidates.pop(signal_id, None)
        return

    if not assessment.execution_ok:
        return

    execution_signal = signal.model_copy(update={'side': candidate['call_side']})
    prices = {k.upper(): v.price for k, v in market.latest.items()}
    trade = paper.simulate(execution_signal, snapshot.price, prices)
    if not trade:
        return

    await store.save_trade(trade)
    candidate['executed'] = True
    active_candidates.pop(signal_id, None)
    log.info(
        'FUTURES PAPER %s %s source_quality=%s source_gate=%s market_V=%s viability=%s leverage=%sx fill=%s',
        candidate['call_side'],
        signal.symbol,
        signal.score,
        assessment.source_gate_ok,
        viability.viability_score,
        viability.status,
        paper.leverage,
        trade.fill_price,
    )


async def process_post(post: SocialPost) -> None:
    if not await store.save_post_if_new(post):
        return

    # DeepSeek is called once to interpret the source. From this point onward,
    # market-driven score changes are deterministic and use Binance only.
    ai_started_at = datetime.now(timezone.utc)
    try:
        analysis = await ai.analyze(post)
    except Exception:
        log.exception('AI analysis failed for post %s', post.id)
        return
    ai_completed_at = datetime.now(timezone.utc)

    # Terminal lifecycle posts are useful only to stop an existing monitored
    # setup. They are intentionally NOT persisted as fresh signals/outcomes.
    if should_cancel_prior_signal(analysis):
        for asset in analysis.assets:
            symbol = _asset_symbol(asset)
            if symbol:
                _cancel_source_candidates(post.username, symbol)
        log.info(
            'Dropped terminal lifecycle post %s from signal analytics: event=%s assets=%s',
            post.id,
            analysis.event_type,
            analysis.assets,
        )
        return

    # Historical results, promo/performance posts, questions, generic analysis,
    # prior-signal references and non-terminal lifecycle updates stay only in the
    # raw posts archive. If the referenced original signal is still inside the
    # research window it is already represented by its own active candidate/row;
    # this follow-up never creates a duplicate or a backdated new opportunity.
    if not is_current_signal_candidate(analysis):
        log.info(
            'Dropped non-current post %s from signal analytics: event=%s relevant=%s assets=%s direction=%s',
            post.id,
            analysis.event_type,
            analysis.relevant,
            analysis.assets,
            analysis.direction,
        )
        return

    built_signals = signals.build(post.id, post.username, analysis)
    if not built_signals:
        log.info(
            'Fresh-signal interpretation produced no grounded asset for post %s from @%s: assets=%s direction=%s',
            post.id,
            post.username,
            analysis.assets,
            analysis.direction,
        )
        return

    for signal in built_signals:
        signal_id = await store.save_signal(signal)
        snap = await market.ensure_price(signal.symbol)
        price_ready_at = datetime.now(timezone.utc) if snap else None
        await outcomes.register(
            signal_id=signal_id,
            signal=signal,
            post=post,
            ai_started_at=ai_started_at,
            ai_completed_at=ai_completed_at,
            snapshot=snap,
            price_ready_at=price_ready_at,
        )

        if not snap:
            log.info('No Binance USD-M futures contract for %s; research signal stored only', signal.symbol)
            continue

        # This should normally be unreachable because lifecycle event types are
        # filtered before persistence, but keep the guard defensive.
        if analysis.event_type in LIFECYCLE_TYPES:
            continue

        call_side = _call_side(analysis.direction)
        # A signal-like post such as "BTC ENTRY 75000" may be retained for audit
        # with neutral direction, but it cannot become tradeable until direction
        # is established explicitly or by unambiguous grounded TP/SL geometry.
        if call_side == 'NONE' or analysis.event_type not in CANDIDATE_EVENT_TYPES:
            continue

        source_time_price = None
        try:
            source_snapshot, _ = await market.historical_price(signal.symbol, post.created_at)
            if source_snapshot:
                source_time_price = source_snapshot.price
        except Exception:
            log.debug('Source-time candidate price unavailable for %s', signal.symbol, exc_info=True)

        # All clear directional candidates are monitored. A source score below the
        # semantic floor can still be researched, but market movement cannot erase
        # uncertainty about what the post meant. Conversely, missing Entry/TP/SL
        # does not block the candidate because Raeved derives a complete plan.
        active_candidates[signal_id] = {
            'signal': signal,
            'post': post,
            'call_side': call_side,
            'baseline_price': snap.price,
            'baseline_at': price_ready_at or datetime.now(timezone.utc),
            'source_time_price': source_time_price,
            'executed': False,
        }
        await _evaluate_candidate(signal_id)


async def _candidate_loop() -> None:
    """Continuously re-score active signals from Binance; never calls DeepSeek."""

    semaphore = asyncio.Semaphore(6)
    while True:
        ids = list(active_candidates)

        async def run_one(signal_id: int) -> None:
            async with semaphore:
                try:
                    await _evaluate_candidate(signal_id)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception('Active candidate evaluation failed for signal %s', signal_id)

        if ids:
            await asyncio.gather(*(run_one(signal_id) for signal_id in ids))
        await asyncio.sleep(5)


async def _record_equity_loop() -> None:
    while True:
        prices = {k.upper(): v.price for k, v in market.latest.items()}
        equity = paper.portfolio.equity(prices)
        await store.save_equity_snapshot(
            cash_usdt=paper.portfolio.cash_usdt,
            equity_usdt=equity,
            positions=paper.portfolio.positions,
        )
        await asyncio.sleep(max(5, int(runtime_values['analytics_snapshot_seconds'])))


def _portfolio_payload() -> dict:
    prices = {k.upper(): v.price for k, v in market.latest.items()}
    equity = paper.portfolio.equity(prices)
    leverage = max(paper.leverage, 1.0)
    positions = []
    for symbol, quantity in sorted(paper.portfolio.positions.items()):
        current_price = prices.get(symbol, 0.0)
        avg_entry = paper.portfolio.avg_costs.get(symbol, 0.0)
        notional = abs(quantity * current_price)
        margin = notional / leverage
        unrealized = quantity * (current_price - avg_entry)
        roe = (unrealized / margin) * 100 if margin > 0 else None
        positions.append({
            'symbol': symbol,
            'side': 'LONG' if quantity > 0 else 'SHORT',
            'quantity': abs(quantity),
            'signed_quantity': quantity,
            'current_price': current_price,
            'avg_cost': avg_entry,
            'avg_entry': avg_entry,
            'market_value_usdt': notional,
            'notional_usdt': notional,
            'margin_usdt': margin,
            'leverage': leverage,
            'unrealized_pnl_usdt': unrealized,
            'unrealized_pnl_pct': roe,
            'roe_pct': roe,
            'weight_pct': (margin / equity) * 100 if equity > 0 else 0,
        })

    unrealized = paper.portfolio.unrealized_pnl(prices)
    used_margin = paper.portfolio.used_margin(prices)
    return {
        'market_type': 'binance-usdm-futures',
        'starting_cash_usdt': settings.starting_cash_usdt,
        'cash_usdt': paper.portfolio.cash_usdt,
        'wallet_balance_usdt': paper.portfolio.cash_usdt,
        'equity_usdt': equity,
        'available_margin_usdt': paper.portfolio.available_margin(prices),
        'used_margin_usdt': used_margin,
        'gross_exposure_usdt': paper.portfolio.gross_notional(prices),
        'net_exposure_usdt': paper.portfolio.net_notional(prices),
        'leverage': leverage,
        'pnl_usdt': equity - settings.starting_cash_usdt,
        'pnl_pct': ((equity / settings.starting_cash_usdt) - 1) * 100 if settings.starting_cash_usdt else 0,
        'realized_pnl_usdt': paper.portfolio.realized_pnl_usdt,
        'unrealized_pnl_usdt': unrealized,
        'positions': positions,
    }


async def _enrich_recent_viability(data: dict, limit: int = 30) -> None:
    """Attach fresh market-derived viability and a stable Raeved fallback plan."""

    rows = list(data.get('recent_outcomes') or [])
    if not rows:
        return

    now = datetime.now(timezone.utc)
    selected = [row for row in rows[:max(1, limit)] if row.get('market_supported')]
    starts: dict[str, datetime] = {}
    for row in selected:
        post_time = _parse_datetime(row.get('post_created_at') or row.get('created_at'))
        baseline_at = _parse_datetime(row.get('baseline_at')) or now
        if not post_time:
            continue
        wanted = min(post_time, baseline_at - timedelta(minutes=20), now - timedelta(minutes=16))
        symbol = str(row.get('symbol') or '').upper()
        if not symbol:
            continue
        previous = starts.get(symbol)
        starts[symbol] = wanted if previous is None else min(previous, wanted)

    histories: dict[str, tuple[list[dict], bool]] = {}
    snapshots = {}
    semaphore = asyncio.Semaphore(6)

    async def fetch_history(symbol: str, start: datetime) -> None:
        async with semaphore:
            snapshots[symbol] = await market.ensure_price(symbol)
            histories[symbol] = await market.mark_price_klines(symbol, start, now)

    await asyncio.gather(*(fetch_history(symbol, start) for symbol, start in starts.items()))

    for row in selected:
        symbol = str(row.get('symbol') or '').upper()
        post_time = _parse_datetime(row.get('post_created_at') or row.get('created_at'))
        baseline_at = _parse_datetime(row.get('baseline_at')) or now
        baseline_price = row.get('baseline_price')
        snapshot = snapshots.get(symbol) or market.get(symbol)
        if not symbol or not post_time or not snapshot or not baseline_price:
            continue

        bars, truncated = histories.get(symbol, ([], False))
        event_type = row.get('event_type') or str(row.get('reason') or 'other').split(':', 1)[0]
        call_side = str(row.get('call_side') or '').upper()
        source_entry_kind = row.get('entry_kind') or 'none'
        raeved_plan = derive_raeved_plan(
            side=call_side,
            baseline_price=float(baseline_price),
            baseline_at=baseline_at,
            bars=bars,
            entry_low=row.get('entry_low'),
            entry_high=row.get('entry_high'),
            entry_kind=source_entry_kind,
            targets=row.get('targets') or [],
            stop_loss=row.get('stop_loss'),
        )
        assessment = evaluate_dynamic_signal(
            source_score=float(row.get('score') or 0),
            source_score_floor=float(runtime_values['min_source_score']),
            viability_threshold=float(runtime_values['min_signal_score']),
            event_type=event_type,
            side=call_side,
            current_price=snapshot.price,
            post_created_at=post_time,
            plan_start_at=baseline_at,
            source_time_price=row.get('source_time_price'),
            source_entry_kind=source_entry_kind,
            raeved_plan=raeved_plan,
            bars=bars,
            max_chase_pct=float(runtime_values['entry_max_deviation_pct']) * 100.0,
            no_entry_max_age_seconds=int(runtime_values['no_entry_max_age_seconds']),
            now=now,
            history_truncated=truncated,
        )
        row['current_price'] = snapshot.price
        row['current_price_at'] = snapshot.event_time.isoformat()
        row['viability'] = assessment.model_dump()
        row['raeved_plan'] = raeved_plan.model_dump() if raeved_plan else None
        if int(row.get('trades') or 0) > 0:
            row['execution_status'] = 'executed'
        elif assessment.execution_ok:
            row['execution_status'] = 'eligible'
        else:
            row['execution_status'] = 'research'

    data['viability_generated_at'] = now.isoformat()
    data['active_candidates'] = len(active_candidates)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await store.init()
    persisted = await store.get_runtime_settings()
    _apply_runtime_settings(persisted)

    market_task = asyncio.create_task(market.run(), name='futures-market-feed')
    social_task = asyncio.create_task(social.run(process_post), name='threads-poller')
    equity_task = asyncio.create_task(_record_equity_loop(), name='equity-recorder')
    candidate_task = asyncio.create_task(_candidate_loop(), name='signal-candidate-monitor')
    app.state.tasks = [market_task, social_task, equity_task, candidate_task]
    yield
    for task in app.state.tasks:
        task.cancel()
    await asyncio.gather(*app.state.tasks, return_exceptions=True)
    active_candidates.clear()
    await outcomes.close()
    await social.close()
    await market.close()
    await ai.close()


app = FastAPI(title='Raeved Crypto Futures Flow', version='0.7.0', lifespan=lifespan)


@app.get('/health')
async def health() -> dict:
    return {
        'status': 'ok',
        'mode': 'futures-paper-only',
        'deepseek_configured': bool(settings.deepseek_api_key),
        'threads_provider': social.name,
        'threads_configured': social.configured,
        'threads_last_error': social.last_error,
        'market_provider': 'binance-usdm-futures-mark-price',
        'market_symbols_live': len(market.latest),
        'market_symbols_expected': len(settings.symbols),
        'market_symbols_discovered': max(0, len(market.symbols) - len(settings.symbols)),
        'source_score_floor': float(runtime_values['min_source_score']),
        'viability_threshold': float(runtime_values['min_signal_score']),
        # Compatibility key for older clients; it now means viability threshold.
        'signal_threshold': float(runtime_values['min_signal_score']),
        'paper_leverage': paper.leverage,
        'research_post_age_seconds': int(runtime_values['threads_max_post_age_seconds']),
        'entry_max_deviation_pct': float(runtime_values['entry_max_deviation_pct']),
        'no_entry_max_age_seconds': int(runtime_values['no_entry_max_age_seconds']),
        'viability_engine': 'semantic-source-gate+independent-derived-plan-market-V',
        'signal_filter': 'fresh-current-signals-only',
        'active_candidates': len(active_candidates),
        'derived_plan_policy': 'detection-baseline+pre-detection-ATR',
    }


@app.get('/api/state')
async def state() -> dict:
    activity = await store.recent_activity()
    prices = {k.upper(): v.price for k, v in market.latest.items()}
    return {
        'mode': 'futures-paper-only',
        'market_type': 'binance-usdm-futures',
        'social_source': 'threads',
        'social_provider': social.name,
        'watchlist': list(social.watchlist),
        'prices': prices,
        'portfolio': _portfolio_payload(),
        'active_candidates': len(active_candidates),
        'activity': activity,
    }


@app.get('/api/analytics')
async def analytics(
    window_hours: int = Query(default=24, ge=1, le=24 * 90),
    source: str | None = Query(default=None),
    min_score: float = Query(default=0, ge=0, le=100),
) -> dict:
    data = await store.analytics(window_hours=window_hours, source=source, min_score=min_score)
    await _enrich_recent_viability(data)
    portfolio = _portfolio_payload()
    data['portfolio'] = portfolio
    data['summary'].update({
        'equity_usdt': portfolio['equity_usdt'],
        'cash_usdt': portfolio['cash_usdt'],
        'pnl_usdt': portfolio['pnl_usdt'],
        'pnl_pct': portfolio['pnl_pct'],
        'realized_pnl_usdt': portfolio['realized_pnl_usdt'],
        'unrealized_pnl_usdt': portfolio['unrealized_pnl_usdt'],
        'used_margin_usdt': portfolio['used_margin_usdt'],
        'available_margin_usdt': portfolio['available_margin_usdt'],
        'gross_exposure_usdt': portfolio['gross_exposure_usdt'],
        'net_exposure_usdt': portfolio['net_exposure_usdt'],
    })
    data['runtime'] = dict(runtime_values)
    return data


@app.get('/api/settings')
async def get_runtime_settings_endpoint() -> dict:
    return {
        'editable': dict(runtime_values),
        'persisted_overrides': await store.get_runtime_settings(),
        'restart_required': {
            'threads_provider': settings.threads_provider,
            'threads_cli_path': settings.threads_cli_path,
            'deepseek_model': settings.deepseek_model,
            'database_path': settings.database_path,
            'starting_cash_usdt': settings.starting_cash_usdt,
            'market_type': 'binance-usdm-futures-only',
            'market_symbols': settings.symbols,
            'binance_futures_rest_base': settings.binance_futures_rest_base,
            'binance_futures_ws_base': settings.binance_futures_ws_base,
        },
        'not_yet_enforced': {
            'max_daily_loss_pct': settings.max_daily_loss_pct,
            'liquidation_model': 'not implemented',
            'funding_payments': 'not implemented',
            'candidate_restart_reconstruction': 'not implemented',
        },
    }


@app.patch('/api/settings')
async def update_runtime_settings_endpoint(update: RuntimeSettingsUpdate) -> dict:
    values = update.model_dump(exclude_none=True)
    if 'threads_watchlist' in values:
        values['threads_watchlist'] = _normalize_watchlist(values['threads_watchlist'])

    candidate = dict(runtime_values)
    candidate.update(values)
    if float(candidate['max_position_pct']) > float(candidate['max_asset_exposure_pct']):
        raise HTTPException(
            status_code=422,
            detail='Max position margin percentage cannot exceed max asset margin exposure percentage.',
        )

    await store.set_runtime_settings(values)
    _apply_runtime_settings(values)
    return {'status': 'ok', 'editable': dict(runtime_values)}


@app.delete('/api/settings')
async def reset_runtime_settings_endpoint() -> dict:
    await store.clear_runtime_settings()
    base = _base_runtime_settings()
    runtime_values.clear()
    runtime_values.update(base)
    _apply_runtime_settings(base)
    return {'status': 'ok', 'editable': dict(runtime_values)}


@app.get('/')
async def dashboard():
    response = dashboard_html()
    html = response.body.decode('utf-8')
    html = html.replace('</body>', viability_ui_injection() + '</body>')
    return HTMLResponse(html)
