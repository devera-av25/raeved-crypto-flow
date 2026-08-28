import asyncio
import copy
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import truststore
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

truststore.inject_into_ssl()

from .ai import DeepSeekAnalyzer, build_signal_evidence, is_current_signal_candidate, should_cancel_prior_signal
from .analytics import OutcomeTracker
from .config import get_settings
from .dashboard import dashboard_html
from .derived_plan import derive_raeved_plan
from .dynamic_signal import CANDIDATE_EVENT_TYPES, evaluate_dynamic_signal
from .execution import ExecutionContext, ExecutionPolicy, ExecutionRouter, PaperExecutionAdapter, ShadowExecutionAdapter
from .execution.freqtrade import FreqtradeClient, FreqtradeObservationService
from .execution_plan import build_execution_plan
from .market import BinanceFuturesPriceFeed
from .models import RuntimeSettingsUpdate, SocialPost
from .paper import FuturesPaperExecutor, SignalEngine
from .social import ThreadsCliProvider, ThreadsOfficialProvider
from .source_performance import evaluate_source_pre_detection
from .store import Store
from .viability import LIFECYCLE_TYPES
from .viability_ui import viability_ui_injection
from .vision import GeminiImageExtractor, image_evidence_text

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
vision = GeminiImageExtractor(settings.gemini_api_key, settings.gemini_model, settings.image_analysis_enabled)
signals = SignalEngine(settings.min_source_score)
paper = FuturesPaperExecutor(
    settings.starting_cash_usdt,
    settings.max_position_pct,
    settings.max_asset_exposure_pct,
    fee_rate=settings.paper_fee_rate,
    slippage_rate=settings.paper_slippage_rate,
    leverage=settings.paper_leverage,
    maintenance_margin_rate=settings.paper_maintenance_margin_rate,
)
execution_policy = ExecutionPolicy(
    store,
    paper,
    starting_cash_usdt=settings.starting_cash_usdt,
    max_daily_loss_pct=settings.max_daily_loss_pct,
    image_execution_enabled=settings.image_execution_enabled,
)
execution_router = ExecutionRouter(
    PaperExecutionAdapter(paper, store),
    ShadowExecutionAdapter(store),
)
freqtrade = FreqtradeObservationService(
    FreqtradeClient(
        settings.freqtrade_api_base,
        settings.freqtrade_username,
        settings.freqtrade_password,
        enabled=settings.freqtrade_observation_enabled,
    ),
    paper,
    timeframe=settings.freqtrade_timeframe,
    concurrency=settings.freqtrade_poll_concurrency,
    minimum_stop_atr_multiple=settings.freqtrade_min_stop_atr_multiple,
)

if settings.threads_provider.strip().lower() == 'official':
    social = ThreadsOfficialProvider(
        access_token=settings.threads_access_token,
        watchlist=settings.watchlist,
        api_base=settings.threads_api_base,
        poll_seconds=settings.threads_poll_seconds,
        poll_concurrency=settings.threads_poll_concurrency,
        max_post_age_seconds=settings.threads_max_post_age_seconds,
    )
else:
    social = ThreadsCliProvider(
        cli_path=settings.threads_cli_path,
        watchlist=settings.watchlist,
        poll_seconds=settings.threads_poll_seconds,
        poll_concurrency=settings.threads_poll_concurrency,
        fetch_limit=settings.threads_fetch_limit,
        max_post_age_seconds=settings.threads_max_post_age_seconds,
    )

outcomes = OutcomeTracker(store, market)
active_candidates: dict[int, dict] = {}
candidate_locks: dict[int, asyncio.Lock] = {}
last_funding_poll_at: datetime | None = None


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
        'min_signal_score': float(settings.min_signal_score),
        'min_execution_rr': float(settings.min_execution_rr),
        'max_position_pct': float(settings.max_position_pct),
        'max_asset_exposure_pct': float(settings.max_asset_exposure_pct),
        'paper_fee_rate': float(settings.paper_fee_rate),
        'paper_slippage_rate': float(settings.paper_slippage_rate),
        'paper_leverage': float(settings.paper_leverage),
        'execution_mode': settings.execution_mode if settings.execution_mode in {'paper', 'shadow'} else 'paper',
        'threads_poll_seconds': int(settings.threads_poll_seconds),
        'threads_poll_concurrency': int(settings.threads_poll_concurrency),
        'contract_aliases': settings.contract_alias_map,
        'threads_fetch_limit': int(settings.threads_fetch_limit),
        'threads_max_post_age_seconds': int(settings.threads_max_post_age_seconds),
        'entry_watch_seconds': int(settings.entry_watch_seconds),
        'threads_watchlist': list(settings.watchlist),
        'analytics_snapshot_seconds': int(settings.analytics_snapshot_seconds),
        'entry_max_deviation_pct': float(settings.entry_max_deviation_pct),
    }


runtime_values = _base_runtime_settings()


def _apply_runtime_settings(values: dict) -> None:
    values = dict(values)
    values.pop('no_entry_max_age_seconds', None)
    if 'threads_watchlist' in values:
        values['threads_watchlist'] = _normalize_watchlist(values['threads_watchlist'])
    if 'contract_aliases' in values:
        values['contract_aliases'] = _normalize_contract_aliases(values['contract_aliases'])

    runtime_values.update(values)
    signals.min_score = float(runtime_values['min_source_score'])
    paper.max_position_pct = float(runtime_values['max_position_pct'])
    paper.max_asset_exposure_pct = float(runtime_values['max_asset_exposure_pct'])
    paper.fee_rate = float(runtime_values['paper_fee_rate'])
    paper.slippage_rate = float(runtime_values['paper_slippage_rate'])
    paper.leverage = float(runtime_values['paper_leverage'])

    social.watchlist = list(runtime_values['threads_watchlist'])
    social.poll_seconds = max(5, int(runtime_values['threads_poll_seconds']))
    social.poll_concurrency = max(1, min(int(runtime_values['threads_poll_concurrency']), 12))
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


def _normalize_contract_aliases(values: dict[str, str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for source, target in values.items():
        source_symbol = _asset_symbol(source)
        target_symbol = _asset_symbol(target)
        if source_symbol and target_symbol and source_symbol != target_symbol:
            result[source_symbol] = target_symbol
    return result


def _within_threads_age_window(post_time: datetime, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    max_age = max(0, int(runtime_values['threads_max_post_age_seconds']))
    if max_age == 0:
        return True
    return (now - post_time).total_seconds() <= max_age


def _is_watchable_entry_values(entry_kind: str, entry_low, entry_high) -> bool:
    return str(entry_kind or 'none') != 'market_now' and (entry_low is not None or entry_high is not None)


def _is_watchable_entry_plan(signal) -> bool:
    plan = signal.analysis.trade_plan
    return _is_watchable_entry_values(plan.entry_kind, plan.entry_low, plan.entry_high)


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
    indicator_bars, _ = await market.mark_price_klines(
        signal.symbol, now - timedelta(hours=12), now, interval='15m', max_history_minutes=12 * 60,
    )
    source_plan = signal.analysis.trade_plan
    source_reference_plan = derive_raeved_plan(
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

    if candidate.get('source_pre_detection') is None:
        candidate['source_pre_detection'] = evaluate_source_pre_detection(
            side=side,
            post_created_at=post.created_at,
            seen_at=baseline_at,
            post_price=candidate.get('source_time_price'),
            seen_price=candidate['baseline_price'],
            entry_low=source_plan.entry_low,
            entry_high=source_plan.entry_high,
            entry_kind=source_plan.entry_kind,
            targets=source_plan.targets,
            stop_loss=source_plan.stop_loss,
            bars=bars,
        )

    assessment = evaluate_dynamic_signal(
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
        raeved_plan=source_reference_plan,
        bars=bars,
        indicator_bars=indicator_bars,
        max_chase_pct=float(runtime_values['entry_max_deviation_pct']) * 100.0,
        now=now,
        history_truncated=history_truncated,
    )
    candidate['adaptive_plan'] = assessment.raeved_plan
    candidate['latest_bars'] = bars
    return assessment


async def _evaluate_candidate(signal_id: int) -> None:
    """Evaluate one signal at a time, even when ingestion and the monitor overlap."""
    lock = candidate_locks.setdefault(signal_id, asyncio.Lock())
    async with lock:
        await _evaluate_candidate_locked(signal_id)


async def _evaluate_candidate_locked(signal_id: int) -> None:
    candidate = active_candidates.get(signal_id)
    if not candidate or candidate.get('executed'):
        return

    post = candidate['post']
    now = datetime.now(timezone.utc)
    post_time = _parse_datetime(post.created_at) or now
    within_post_window = _within_threads_age_window(post_time, now)
    extended_watch = _is_watchable_entry_plan(candidate['signal']) and (
        (now - post_time).total_seconds() <= int(runtime_values['entry_watch_seconds'])
    )
    if not within_post_window and not extended_watch:
        active_candidates.pop(signal_id, None)
        return

    signal = candidate['signal']
    snapshot = await market.ensure_price(signal.symbol)
    if not snapshot:
        return
    assessment = await _assess_candidate(candidate, snapshot)
    if assessment is None:
        return
    if not within_post_window:
        plan = signal.analysis.trade_plan
        low = min(value for value in (plan.entry_low, plan.entry_high) if value is not None)
        high = max(value for value in (plan.entry_low, plan.entry_high) if value is not None)
        source_state = evaluate_source_pre_detection(
            side=candidate['call_side'], post_created_at=post.created_at, seen_at=now,
            post_price=candidate.get('source_time_price'), seen_price=snapshot.price,
            entry_low=low, entry_high=high, entry_kind=plan.entry_kind,
            targets=plan.targets, stop_loss=plan.stop_loss, bars=candidate.get('latest_bars'),
        )
        if source_state.stop_loss_touched or source_state.tp_hit_count or not (low <= snapshot.price <= high):
            active_candidates.pop(signal_id, None)
            return
    candidate['last_assessment'] = assessment
    await store.save_signal_decision(
        signal_id,
        signal.evidence.model_dump(mode='json'),
        {
            'symbol': signal.symbol,
            'mark_price': snapshot.price,
            'mark_time': snapshot.event_time.isoformat(),
            'source_time_price': candidate.get('source_time_price'),
            'baseline_price': candidate.get('baseline_price'),
            'source_score': signal.score,
            'indicators': assessment.indicators.model_dump(),
        },
        assessment.model_dump(),
        decision_version=(
            'research-v2-freqtrade-observation' if freqtrade.configured else 'research-v1'
        ),
    )

    viability = assessment.viability
    terminal = {'update_only'}
    if viability.status in terminal:
        active_candidates.pop(signal_id, None)
        return

    if not assessment.execution_ok:
        return

    expected_fill = paper.expected_fill_price(candidate['call_side'], snapshot.price)
    execution_plan = build_execution_plan(
        assessment.raeved_plan,
        side=candidate['call_side'],
        fill_price=expected_fill,
        minimum_rr=float(runtime_values['min_execution_rr']),
    )
    candidate['execution_plan_preview'] = execution_plan
    if execution_plan is None or not execution_plan.valid:
        return

    if freqtrade.configured:
        freqtrade_assessment = await freqtrade.assess_raeved_plan(
            symbol=signal.symbol,
            side=candidate['call_side'],
            planned_entry_price=execution_plan.entry_price,
            planned_stop_loss=execution_plan.stop_loss,
        )
        candidate['freqtrade_assessment'] = freqtrade_assessment
        await store.save_signal_decision(
            signal_id,
            signal.evidence.model_dump(mode='json'),
            {
                'symbol': signal.symbol,
                'mark_price': snapshot.price,
                'mark_time': snapshot.event_time.isoformat(),
                'source_time_price': candidate.get('source_time_price'),
                'baseline_price': candidate.get('baseline_price'),
                'source_score': signal.score,
                'indicators': assessment.indicators.model_dump(),
                'freqtrade_assessment': freqtrade_assessment.model_dump(mode='json'),
            },
            {
                **assessment.model_dump(),
                'freqtrade_assessment': freqtrade_assessment.model_dump(mode='json'),
            },
            decision_version='research-v2-freqtrade-observation',
        )
        if freqtrade_assessment.alignment == 'adjust':
            log.info(
                'FREQTRADE adjustment proposal %s %s entry=%s stop=%s reason=%s',
                candidate['call_side'],
                signal.symbol,
                freqtrade_assessment.proposed_entry_price,
                freqtrade_assessment.proposed_stop_loss,
                freqtrade_assessment.reason,
            )
        if settings.freqtrade_conflict_gate_enabled and freqtrade_assessment.alignment == 'conflict':
            log.warning(
                'Freqtrade conflict gate blocked Raeved %s %s for signal %s: %s',
                candidate['call_side'],
                signal.symbol,
                signal_id,
                freqtrade_assessment.reason,
            )
            return

    prices = {k.upper(): v.price for k, v in market.latest.items()}
    mode = runtime_values['execution_mode']
    authorization = await execution_policy.authorize_raeved(
        mode=mode,
        signal_id=signal_id,
        signal=signal,
        side=candidate['call_side'],
        execution_plan=execution_plan,
        reference_price=snapshot.price,
        viability_score=viability.viability_score,
        all_prices=prices,
        has_image_evidence=bool(candidate.get('has_image_evidence')),
        requested_leverage=paper.leverage,
        now=now,
    )
    if not authorization.allowed or authorization.intent is None:
        if authorization.terminal:
            candidate['executed'] = True
            active_candidates.pop(signal_id, None)
            log.info('Execution policy retained %s as research-only: %s', signal.symbol, authorization.reason)
        else:
            log.warning('Execution policy blocked %s for signal %s: %s', signal.symbol, signal_id, authorization.reason)
        return

    execution_context = ExecutionContext(
        intent=authorization.intent,
        signal=signal,
        execution_plan=execution_plan,
        market_price=snapshot.price,
        all_prices=prices,
    )
    result = await execution_router.execute(execution_context, mode)
    if result.status not in {'executed', 'shadowed'}:
        log.info('Execution adapter rejected %s for signal %s: %s', signal.symbol, signal_id, result.reason)
        return

    candidate['executed'] = True
    active_candidates.pop(signal_id, None)
    if result.status == 'shadowed':
        log.info('SHADOW decision recorded for %s; no paper lot opened', signal.symbol)
        return

    log.info(
        'FUTURES PAPER %s %s source_quality=%s market_V=%s fill=%s weighted_RR=%s TP_origin=%s SL_origin=%s intent=%s',
        candidate['call_side'],
        signal.symbol,
        signal.score,
        viability.viability_score,
        result.fill_price if result.fill_price is not None else execution_plan.entry_price,
        execution_plan.weighted_target_rr,
        execution_plan.targets_origin,
        execution_plan.stop_origin,
        authorization.intent.id,
    )


async def _manage_paper_exits() -> None:
    prices = {k.upper(): v.price for k, v in market.latest.items()}
    if not prices or not paper.portfolio.open_lots:
        return
    previous_portfolio = copy.deepcopy(paper.portfolio)
    exits = paper.manage_exit_triggers(prices)
    if not exits:
        return
    try:
        await store.save_exits_and_account_state(exits, paper.state_dump())
    except Exception:
        paper.portfolio = previous_portfolio
        raise
    for exit_event in exits:
        log.info(
            'FUTURES PAPER EXIT %s %s %s%s qty=%s trigger=%s fill=%s realized=%s',
            exit_event.position_side,
            exit_event.symbol,
            exit_event.trigger_type,
            exit_event.trigger_index or '',
            exit_event.quantity,
            exit_event.trigger_price,
            exit_event.fill_price,
            exit_event.realized_pnl_usdt,
        )


async def _manage_funding() -> None:
    """Apply published funding no more than once a minute for open contracts."""
    global last_funding_poll_at
    now = datetime.now(timezone.utc)
    if last_funding_poll_at and (now - last_funding_poll_at).total_seconds() < 60:
        return
    last_funding_poll_at = now
    prices = {key.upper(): value.price for key, value in market.latest.items()}
    for symbol in list(paper.portfolio.open_lots):
        mark = prices.get(symbol)
        if not mark or mark <= 0:
            continue
        rates = await market.funding_rates(symbol, now - timedelta(hours=9), now)
        previous_portfolio = copy.deepcopy(paper.portfolio)
        events = []
        for funding_time, rate in rates:
            events.extend(paper.apply_funding(symbol, rate, funding_time, mark))
        if not events:
            continue
        try:
            await store.save_funding_and_account_state(events, paper.state_dump())
        except Exception:
            paper.portfolio = previous_portfolio
            raise
        for event in events:
            log.info('FUTURES PAPER FUNDING %s %s rate=%s payment=%s', event.position_side, event.symbol, event.funding_rate, event.payment_usdt)


async def process_post(post: SocialPost) -> None:
    now = datetime.now(timezone.utc)
    post_time = _parse_datetime(post.created_at) or now
    if not _within_threads_age_window(post_time, now):
        log.info(
            'Dropped post %s from @%s before analysis: age %.1fs exceeds THREADS_MAX_POST_AGE_SECONDS=%s',
            post.id,
            post.username,
            max(0.0, (now - post_time).total_seconds()),
            runtime_values['threads_max_post_age_seconds'],
        )
        return

    if not await store.save_post_if_new(post):
        return

    ai_started_at = datetime.now(timezone.utc)
    try:
        image_evidence = await vision.extract(post)
        analysis = await ai.analyze(post, image_evidence_text(image_evidence))
    except Exception:
        log.exception('AI analysis failed for post %s', post.id)
        return
    ai_completed_at = datetime.now(timezone.utc)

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
        signal = signal.model_copy(update={'evidence': build_signal_evidence(post, signal, image_evidence)})
        aliased_symbol = runtime_values['contract_aliases'].get(signal.symbol, signal.symbol)
        if aliased_symbol != signal.symbol:
            log.info('Using operator-approved contract alias %s -> %s for post %s', signal.symbol, aliased_symbol, post.id)
            signal = signal.model_copy(update={'symbol': aliased_symbol})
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

        if analysis.event_type in LIFECYCLE_TYPES:
            continue

        call_side = _call_side(analysis.direction)
        if call_side == 'NONE' or analysis.event_type not in CANDIDATE_EVENT_TYPES:
            continue

        source_time_price = None
        try:
            source_snapshot, _ = await market.historical_price(signal.symbol, post.created_at)
            if source_snapshot:
                source_time_price = source_snapshot.price
        except Exception:
            log.debug('Source-time candidate price unavailable for %s', signal.symbol, exc_info=True)

        active_candidates[signal_id] = {
            'signal': signal,
            'post': post,
            'call_side': call_side,
            'baseline_price': snap.price,
            'baseline_at': price_ready_at or datetime.now(timezone.utc),
            'source_time_price': source_time_price,
            'source_pre_detection': None,
            'adaptive_plan': None,
            'executed': False,
            'has_image_evidence': bool(image_evidence),
        }
        await _evaluate_candidate(signal_id)


async def _candidate_loop() -> None:
    semaphore = asyncio.Semaphore(6)
    while True:
        try:
            await _manage_paper_exits()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('Paper TP/SL management failed')

        try:
            await store.advance_shadow_plans({key.upper(): value.price for key, value in market.latest.items()})
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('Shadow plan lifecycle management failed')

        try:
            await _manage_funding()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('Paper funding accounting failed')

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


async def _freqtrade_observation_loop() -> None:
    """Continuously observe technical opportunities without submitting orders."""
    while True:
        try:
            await freqtrade.refresh_status()
            opportunities = await freqtrade.poll_opportunities()
            eligible = sum(1 for item in opportunities if item.eligible_external)
            if opportunities:
                log.info(
                    'FREQTRADE OBSERVE active=%s independently_eligible=%s',
                    len(opportunities),
                    eligible,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('Freqtrade read-only observation failed')
        await asyncio.sleep(max(5, int(settings.freqtrade_poll_seconds)))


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

        raw_lots = list(paper.portfolio.open_lots.get(symbol, []))
        open_fills = []
        source_names: list[str] = []
        seen_sources: set[str] = set()
        for raw_lot in raw_lots:
            lot = dict(raw_lot)
            lot_qty = max(0.0, float(lot.get('quantity') or 0.0))
            fill_price = max(0.0, float(lot.get('fill_price') or 0.0))
            lot_side = str(lot.get('side') or ('LONG' if quantity > 0 else 'SHORT')).upper()
            username = str(lot.get('username') or '')
            direction = 1.0 if lot_side == 'LONG' else -1.0
            lot_unrealized = lot_qty * (current_price - fill_price) * direction
            open_fills.append({
                'trade_id': lot.get('trade_id'),
                'post_id': lot.get('post_id'),
                'username': username,
                'side': lot_side,
                'quantity': lot_qty,
                'original_quantity': lot.get('original_quantity'),
                'fill_price': fill_price,
                'source_score': lot.get('source_score'),
                'current_notional_usdt': lot_qty * current_price,
                'unrealized_pnl_usdt': lot_unrealized,
                'targets_hit': lot.get('targets_hit', 0),
                'liquidation_price': lot.get('liquidation_price'),
                'execution_plan': lot.get('execution_plan'),
            })
            key = username.lower()
            if username and key not in seen_sources:
                seen_sources.add(key)
                source_names.append(username)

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
            'open_fill_count': len(open_fills),
            'open_source_count': len(source_names),
            'open_sources': source_names,
            'open_fills': open_fills,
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
        'funding_pnl_usdt': paper.portfolio.funding_pnl_usdt,
        'unrealized_pnl_usdt': unrealized,
        'open_position_count': len(positions),
        'open_fill_count': sum(int(position['open_fill_count']) for position in positions),
        'positions': positions,
    }


async def _enrich_recent_viability(data: dict, limit: int = 30) -> None:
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
    indicator_histories: dict[str, list[dict]] = {}
    snapshots = {}
    semaphore = asyncio.Semaphore(6)

    async def fetch_history(symbol: str, start: datetime) -> None:
        async with semaphore:
            snapshots[symbol] = await market.ensure_price(symbol)
            histories[symbol] = await market.mark_price_klines(symbol, start, now)
            indicator_histories[symbol], _ = await market.mark_price_klines(
                symbol, now - timedelta(hours=12), now, interval='15m', max_history_minutes=12 * 60,
            )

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
        source_reference_plan = derive_raeved_plan(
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
        source_performance = evaluate_source_pre_detection(
            side=call_side,
            post_created_at=post_time,
            seen_at=baseline_at,
            post_price=row.get('source_time_price'),
            seen_price=float(baseline_price),
            entry_low=row.get('entry_low'),
            entry_high=row.get('entry_high'),
            entry_kind=source_entry_kind,
            targets=row.get('targets') or [],
            stop_loss=row.get('stop_loss'),
            bars=bars,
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
            raeved_plan=source_reference_plan,
            bars=bars,
            indicator_bars=indicator_histories.get(symbol),
            max_chase_pct=float(runtime_values['entry_max_deviation_pct']) * 100.0,
            now=now,
            history_truncated=truncated,
        )
        adaptive_plan = assessment.raeved_plan
        expected_fill = paper.expected_fill_price(call_side, snapshot.price) if call_side in {'LONG', 'SHORT'} else None
        execution_preview = build_execution_plan(
            adaptive_plan,
            side=call_side,
            fill_price=expected_fill,
            minimum_rr=float(runtime_values['min_execution_rr']),
        ) if expected_fill and adaptive_plan else None

        row['current_price'] = snapshot.price
        row['current_price_at'] = snapshot.event_time.isoformat()
        row['source_pre_detection'] = source_performance.model_dump()
        row['source_reference_plan'] = source_reference_plan.model_dump() if source_reference_plan else None
        row['adaptive_plan'] = adaptive_plan.model_dump() if adaptive_plan else None
        row['raeved_plan'] = row['adaptive_plan']

        viability_payload = assessment.model_dump()
        age_gate_ok = _within_threads_age_window(post_time, now)
        entry_watch_gate_ok = False
        if not age_gate_ok and _is_watchable_entry_values(
            source_entry_kind, row.get('entry_low'), row.get('entry_high')
        ):
            age_seconds = max(0.0, (now - post_time).total_seconds())
            if age_seconds <= int(runtime_values['entry_watch_seconds']):
                entry_values = [value for value in (row.get('entry_low'), row.get('entry_high')) if value is not None]
                if entry_values:
                    low = min(float(value) for value in entry_values)
                    high = max(float(value) for value in entry_values)
                    entry_watch_gate_ok = bool(
                        not source_performance.stop_loss_touched
                        and not source_performance.tp_hit_count
                        and low <= float(snapshot.price) <= high
                    )
        eligibility_window_ok = age_gate_ok or entry_watch_gate_ok
        viability_payload['age_gate_ok'] = age_gate_ok
        viability_payload['entry_watch_gate_ok'] = entry_watch_gate_ok
        viability_payload['eligibility_window'] = (
            'post_age' if age_gate_ok else 'explicit_entry_watch' if entry_watch_gate_ok else 'expired'
        )
        viability_payload['threads_max_post_age_seconds'] = int(runtime_values['threads_max_post_age_seconds'])
        viability_payload['entry_watch_seconds'] = int(runtime_values['entry_watch_seconds'])
        if not eligibility_window_ok:
            viability_payload['execution_ok'] = False
            viability_payload['status'] = 'age_window_expired'
            viability_payload['label'] = 'POST/ENTRY WATCH WINDOW EXPIRED'
            viability_payload['reason'] = (
                f"Post exceeds THREADS_MAX_POST_AGE_SECONDS={runtime_values['threads_max_post_age_seconds']} "
                f"and no valid explicit-entry retest remains inside ENTRY_WATCH_SECONDS={runtime_values['entry_watch_seconds']}."
            )
        row['viability'] = viability_payload
        row['execution_plan_preview'] = execution_preview.model_dump() if execution_preview else None
        if int(row.get('trades') or 0) > 0:
            row['execution_status'] = 'executed'
        elif eligibility_window_ok and assessment.execution_ok and execution_preview is not None and execution_preview.valid:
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
    account_state = await store.get_paper_account_state()
    if account_state is not None:
        try:
            paper.restore_state(account_state)
            log.info('Restored paper account with %s open lots', sum(
                len(lots) for lots in paper.portfolio.open_lots.values()
            ))
        except (TypeError, ValueError, KeyError):
            log.exception('Ignoring malformed persisted paper account state')
    # Runtime settings are authoritative for risk calculations after recovery.
    paper.leverage = float(runtime_values['paper_leverage'])

    market_task = asyncio.create_task(market.run(), name='futures-market-feed')
    social_task = asyncio.create_task(social.run(process_post), name='threads-poller')
    equity_task = asyncio.create_task(_record_equity_loop(), name='equity-recorder')
    candidate_task = asyncio.create_task(_candidate_loop(), name='signal-candidate-monitor')
    app.state.tasks = [market_task, social_task, equity_task, candidate_task]
    if freqtrade.configured:
        freqtrade_task = asyncio.create_task(
            _freqtrade_observation_loop(),
            name='freqtrade-readonly-observer',
        )
        app.state.tasks.append(freqtrade_task)
    resumed = await outcomes.resume_pending()
    if resumed:
        log.info('Resumed %s incomplete outcome trackers after restart', resumed)
    yield
    for task in app.state.tasks:
        task.cancel()
    await asyncio.gather(*app.state.tasks, return_exceptions=True)
    active_candidates.clear()
    candidate_locks.clear()
    global last_funding_poll_at
    last_funding_poll_at = None
    await outcomes.close()
    await social.close()
    await market.close()
    await ai.close()
    await vision.close()
    await freqtrade.close()


app = FastAPI(title='Raeved Crypto Futures Flow', version='0.14.0', lifespan=lifespan)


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
        'min_execution_rr': float(runtime_values['min_execution_rr']),
        'signal_threshold': float(runtime_values['min_signal_score']),
        'paper_leverage': paper.leverage,
        'execution_mode': runtime_values['execution_mode'],
        'execution_router': 'paper+shadow-adapters',
        'freqtrade_observation_configured': freqtrade.configured,
        'freqtrade_conflict_gate_enabled': bool(settings.freqtrade_conflict_gate_enabled),
        'freqtrade_last_error': freqtrade.last_error,
        'freqtrade_opportunity_count': len(freqtrade.latest_opportunities),
        'freqtrade_independently_eligible_count': sum(
            1 for item in freqtrade.latest_opportunities.values() if item.eligible_external
        ),
        'threads_max_post_age_seconds': int(runtime_values['threads_max_post_age_seconds']),
        'entry_watch_seconds': int(runtime_values['entry_watch_seconds']),
        'research_post_age_seconds': int(runtime_values['threads_max_post_age_seconds']),
        'entry_max_deviation_pct': float(runtime_values['entry_max_deviation_pct']),
        'viability_engine': 'threads-age-gate+source-pre-detection+adaptive-market-plan+fill-frozen-execution+market-V',
        'signal_filter': 'fresh-current-signals-only',
        'freshness_policy': 'post-age-window+explicit-entry-retest-watch',
        'position_attribution': 'open-signal-lots-with-execution-plans',
        'position_management': 'per-lot-tp-scaleout+sl-close',
        'liquidation_model': 'simplified-isolated-maintenance-margin',
        'active_candidates': len(active_candidates),
        'adaptive_plan_policy': 'current-binance-price+1m-ATR+recent-structure+1R/2R/3R',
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
        'freqtrade': freqtrade.payload(),
        'activity': activity,
    }


@app.get('/api/freqtrade')
async def freqtrade_state() -> dict:
    """Read-only Freqtrade strategy state and independent technical opportunities."""
    return freqtrade.payload()


@app.get('/api/analytics')
async def analytics(
    window_hours: int = Query(default=24, ge=1, le=24 * 90),
    source: str | None = Query(default=None),
    min_score: float = Query(default=0, ge=0, le=100),
) -> dict:
    data = await store.analytics(window_hours=window_hours, source=source, min_score=min_score)
    data['shadow_plan_lifecycle'] = await store.shadow_plan_analytics(window_hours)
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
    persisted = await store.get_runtime_settings()
    persisted.pop('no_entry_max_age_seconds', None)
    return {
        'editable': dict(runtime_values),
        'persisted_overrides': persisted,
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
            'freqtrade_observation_enabled': settings.freqtrade_observation_enabled,
            'freqtrade_api_base': settings.freqtrade_api_base,
            'freqtrade_timeframe': settings.freqtrade_timeframe,
            'freqtrade_poll_seconds': settings.freqtrade_poll_seconds,
            'freqtrade_poll_concurrency': settings.freqtrade_poll_concurrency,
            'freqtrade_min_stop_atr_multiple': settings.freqtrade_min_stop_atr_multiple,
            'freqtrade_conflict_gate_enabled': settings.freqtrade_conflict_gate_enabled,
        },
        'implemented': {
            'max_daily_loss_pct': settings.max_daily_loss_pct,
            'paper_account_restart_restore': 'paper_account_state is restored on startup',
            'funding_payments': 'published Binance funding settlements for open lots; no projected funding',
            'freqtrade_observation': 'read-only analyzed-candle assessment and opportunity discovery; no order API',
        },
        'limitations': {
            'liquidation_model': 'simplified isolated-margin approximation; not Binance bracket-exact',
            'candidate_restart_reconstruction': 'not implemented',
        },
        'not_yet_enforced': {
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
