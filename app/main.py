import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import truststore
from fastapi import FastAPI, HTTPException, Query

truststore.inject_into_ssl()

from .ai import DeepSeekAnalyzer, build_signal_evidence, is_current_signal_candidate
from .analytics import OutcomeTracker
from .classifier import SIGNAL_CLASSES, classify_signal
from .config import get_settings
from .dashboard import dashboard_html
from .market import BinanceFuturesPriceFeed
from .models import ManualTradeUpdate, RuntimeSettingsUpdate, Signal, SignalStatusUpdate, SocialPost
from .paper_trader import PaperTradingEngine
from .social import ThreadsCliProvider, ThreadsOfficialProvider
from .store import Store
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
outcomes = OutcomeTracker(store, market)


def _normalize_watchlist(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        username = str(value or '').strip().lstrip('@')
        if not username or username.lower() in seen:
            continue
        seen.add(username.lower())
        result.append(username)
    return result


runtime_values = {
    'threads_poll_seconds': int(settings.threads_poll_seconds),
    'threads_poll_concurrency': int(settings.threads_poll_concurrency),
    'threads_fetch_limit': int(settings.threads_fetch_limit),
    'threads_max_post_age_seconds': int(settings.threads_max_post_age_seconds),
    'threads_watchlist': list(settings.watchlist),
    'paper_trading_enabled': True,
    'paper_initial_balance': 20.0,
    'paper_margin_pct': 5.0,
    'paper_max_exposure_pct': 50.0,
    'paper_leverage': 5,
    'paper_max_open': 10,
    'paper_fee_rate_pct': 0.05,  # Binance Futures taker fee (0.05% per side)
    'paper_force_tp_enabled': False,
    'paper_force_tp_pct': 10.0,
    'paper_force_tp_mode': 'roe',
}

paper_trader = PaperTradingEngine(store, market, runtime_values)


if settings.threads_provider.strip().lower() == 'official':
    social = ThreadsOfficialProvider(
        access_token=settings.threads_access_token,
        watchlist=list(runtime_values['threads_watchlist']),
        api_base=settings.threads_api_base,
        poll_seconds=runtime_values['threads_poll_seconds'],
        poll_concurrency=runtime_values['threads_poll_concurrency'],
        max_post_age_seconds=runtime_values['threads_max_post_age_seconds'],
    )
else:
    social = ThreadsCliProvider(
        cli_path=settings.threads_cli_path,
        watchlist=list(runtime_values['threads_watchlist']),
        poll_seconds=runtime_values['threads_poll_seconds'],
        poll_concurrency=runtime_values['threads_poll_concurrency'],
        fetch_limit=runtime_values['threads_fetch_limit'],
        max_post_age_seconds=runtime_values['threads_max_post_age_seconds'],
    )


def _apply_runtime_settings(values: dict) -> None:
    if 'threads_watchlist' in values:
        values = {**values, 'threads_watchlist': _normalize_watchlist(values['threads_watchlist'])}
    runtime_values.update(values)
    social.watchlist = list(runtime_values['threads_watchlist'])
    social.poll_seconds = max(5, int(runtime_values['threads_poll_seconds']))
    social.poll_concurrency = max(1, min(int(runtime_values['threads_poll_concurrency']), 12))
    if hasattr(social, 'fetch_limit'):
        social.fetch_limit = max(1, min(int(runtime_values['threads_fetch_limit']), 50))
    if hasattr(social, 'max_post_age_seconds'):
        social.max_post_age_seconds = max(0, int(runtime_values['threads_max_post_age_seconds']))


def _asset_symbol(asset: str) -> str | None:
    value = str(asset or '').strip().upper().lstrip('$#')
    value = value.replace('/USDT', '').replace('-USDT', '').replace('_USDT', '')
    if value.endswith('USDT') and len(value) > 4:
        value = value[:-4]
    value = ''.join(char for char in value if char.isalnum())
    if not value or value == 'USDT':
        return None
    return f'{value}USDT'


def _side(direction: str) -> str:
    return 'LONG' if direction == 'bullish' else 'SHORT' if direction == 'bearish' else 'NONE'


def _post_is_fresh(post: SocialPost) -> bool:
    max_age = max(0, int(runtime_values['threads_max_post_age_seconds']))
    if max_age == 0:
        return True
    created = post.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - created.astimezone(timezone.utc)).total_seconds() <= max_age


async def process_post(post: SocialPost) -> None:
    """Ingest one Threads post; its text and attached screenshots form one evidence unit."""

    if not _post_is_fresh(post):
        return
    if not await store.save_post_if_new(post):
        return

    image_items = await vision.extract(post)
    image_text = image_evidence_text(image_items)
    try:
        analysis = await ai.analyze(post, image_text)
    except Exception:
        log.exception('DeepSeek analysis failed for Threads post %s', post.id)
        return

    accepted = is_current_signal_candidate(analysis)
    await store.save_analysis(post.id, analysis, image_items, accepted)
    if not accepted:
        return

    signal_class = classify_signal(analysis.trade_plan)
    call_side = _side(analysis.direction)

    for asset in analysis.assets:
        symbol = _asset_symbol(asset)
        if not symbol:
            continue

        snapshot = await market.ensure_price(symbol)
        source_snapshot = None
        source_method = None
        if snapshot is not None:
            source_snapshot, source_method = await market.historical_price(symbol, post.created_at)

        evidence_signal = Signal(
            post_id=post.id,
            username=post.username,
            symbol=symbol,
            side=call_side,
            score=round(analysis.confidence * 100.0, 2),
            reason=analysis.event_type,
            analysis=analysis,
        )
        evidence = build_signal_evidence(post, evidence_signal, image_items)

        signal_id = await store.save_signal(
            post=post,
            symbol=symbol,
            side=call_side,
            signal_class=signal_class,
            analysis=analysis,
            evidence=evidence,
            source_time_price=source_snapshot.price if source_snapshot else None,
            source_time_price_at=source_snapshot.event_time if source_snapshot else None,
            source_time_price_method=source_method,
            baseline_price=snapshot.price if snapshot else None,
            baseline_price_at=snapshot.event_time if snapshot else None,
        )
        await outcomes.register(signal_id, symbol, analysis.direction, snapshot)
        log.info(
            'Captured Class %s signal from @%s: %s %s',
            signal_class,
            post.username,
            call_side,
            symbol,
        )
        # Evaluate automatic mock paper trade
        signal_dict = await store.get_signal(signal_id)
        if signal_dict:
            asyncio.create_task(paper_trader.evaluate_signal(signal_dict))


async def _enrich_market(rows: list[dict]) -> list[dict]:
    symbols = sorted({str(row.get('symbol') or '') for row in rows if row.get('symbol')})[:100]
    if symbols:
        await asyncio.gather(*(market.ensure_price(symbol) for symbol in symbols))
    for row in rows:
        snapshot = market.get(str(row.get('symbol') or ''))
        current = snapshot.price if snapshot else None
        row['current_price'] = current
        row['current_price_at'] = snapshot.event_time.isoformat() if snapshot else None
        source_price = row.get('source_time_price')
        raw_change = None
        if current is not None and source_price not in (None, 0):
            raw_change = ((float(current) / float(source_price)) - 1.0) * 100.0
        row['since_signal_pct'] = raw_change
        multiplier = 1.0 if row.get('side') == 'LONG' else -1.0 if row.get('side') == 'SHORT' else 0.0
        row['directional_since_signal_pct'] = raw_change * multiplier if raw_change is not None else None
    return rows


@asynccontextmanager
async def lifespan(_: FastAPI):
    await store.init()
    persisted = await store.get_runtime_settings()
    if persisted:
        _apply_runtime_settings({key: value for key, value in persisted.items() if key in runtime_values})
    await outcomes.resume_pending()
    await paper_trader.start()

    market_task = asyncio.create_task(market.run(), name='binance-market-feed')
    social_task = asyncio.create_task(social.run(process_post), name='threads-ingestion')
    try:
        yield
    finally:
        await paper_trader.stop()
        social_task.cancel()
        market_task.cancel()
        await asyncio.gather(social_task, market_task, return_exceptions=True)
        await outcomes.close()
        await social.close()
        await vision.close()
        await ai.close()
        await market.close()


app = FastAPI(title='Raeved Signal Intelligence', lifespan=lifespan)


@app.get('/')
async def dashboard():
    return dashboard_html()


@app.get('/api/health')
async def health() -> dict:
    return {
        'ok': True,
        'threads_provider': getattr(social, 'name', settings.threads_provider),
        'threads_configured': bool(getattr(social, 'configured', False)),
        'threads_last_error': getattr(social, 'last_error', None),
        'watchlist_count': len(social.watchlist),
        'vision_enabled': vision.enabled,
        'deepseek_configured': bool(settings.deepseek_api_key),
        'binance_live_streams': len(market.connected_streams),
        'binance_fresh_markets': market.fresh_snapshot_count(),
    }


@app.get('/api/signals')
async def signals_api(
    hours: int = Query(default=0, ge=0, le=24 * 3650),
    start_date: str | None = None,
    end_date: str | None = None,
    signal_class: str | None = Query(default=None, alias='class'),
    source: str | None = None,
    status: str | None = None,
    side: str | None = None,
) -> dict:
    if signal_class and signal_class.upper() not in SIGNAL_CLASSES:
        raise HTTPException(400, 'class must be A, B, C, D or E')
    if status and status not in {'unreviewed', 'traded', 'ignored'}:
        raise HTTPException(400, 'invalid status')
    rows = await store.list_signals(
        hours=None if hours == 0 else hours,
        start_date=start_date,
        end_date=end_date,
        signal_class=signal_class,
        source=source,
        status=status,
        side=side,
    )
    return {'items': await _enrich_market(rows), 'count': len(rows)}


@app.get('/api/signals/{signal_id}')
async def get_signal_api(signal_id: int) -> dict:
    signal = await store.get_signal(signal_id)
    if not signal:
        raise HTTPException(404, 'signal not found')
    enriched = await _enrich_market([signal])
    sig = enriched[0]
    paper_trades = await store.get_paper_trades_by_signal_id(signal_id)
    sig['paper_trades'] = paper_trades
    return sig


@app.patch('/api/signals/{signal_id}/status')
async def update_signal_status(signal_id: int, body: SignalStatusUpdate) -> dict:
    signal = await store.get_signal(signal_id)
    if not signal:
        raise HTTPException(404, 'signal not found')

    if body.status == 'traded':
        snapshot = await market.ensure_price(signal['symbol'])
        await store.ensure_manual_trade(signal_id, snapshot.price if snapshot else None)
    else:
        removable = await store.remove_open_manual_trade(signal_id)
        if not removable:
            raise HTTPException(409, 'closed trades cannot be changed to ignored/unreviewed')

    await store.set_signal_status(signal_id, body.status)
    return {'ok': True, 'status': body.status}


@app.get('/api/trades')
async def trades_api(
    hours: int = Query(default=0, ge=0, le=24 * 3650),
    start_date: str | None = None,
    end_date: str | None = None,
    state: str | None = None,
    source: str | None = None,
) -> dict:
    if state and state not in {'open', 'closed'}:
        raise HTTPException(400, 'state must be open or closed')
    rows = await store.list_trades(
        hours=None if hours == 0 else hours,
        start_date=start_date,
        end_date=end_date,
        state=state,
        source=source,
    )
    return {'items': await _enrich_market(rows), 'count': len(rows)}


@app.patch('/api/trades/{signal_id}')
async def update_trade(signal_id: int, body: ManualTradeUpdate) -> dict:
    if body.state == 'closed' and not body.close_reason:
        raise HTTPException(400, 'close_reason is required when closing a trade')

    signal = await store.get_signal(signal_id)
    if not signal:
        raise HTTPException(404, 'signal not found')

    snapshot = None
    if body.state == 'closed':
        snapshot = await market.ensure_price(signal['symbol'])

    result = await store.update_manual_trade(
        signal_id,
        state=body.state,
        close_reason=body.close_reason if body.state == 'closed' else None,
        close_price=snapshot.price if snapshot else None,
    )
    if result is None:
        raise HTTPException(404, 'manual trade not found')
    return {'ok': True, 'trade': result}


@app.get('/api/paper-trades')
async def list_paper_trades_api(
    state: str | None = None,
    hours: int = Query(default=0, ge=0, le=24 * 3650),
    start_date: str | None = None,
    end_date: str | None = None,
    source: str | None = None,
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict:
    if state and state not in {'open', 'closed'}:
        raise HTTPException(400, 'state must be open or closed')
    trades = await store.list_paper_trades(
        state=state,
        limit=limit,
        hours=None if hours == 0 else hours,
        start_date=start_date,
        end_date=end_date,
        source=source,
    )
    # Enrich open trades with live market prices and unrealized PnL
    open_symbols = list({t['symbol'] for t in trades if t.get('state') == 'open'})
    if open_symbols:
        await asyncio.gather(*(market.ensure_price(sym) for sym in open_symbols))

    fee_rate = paper_trader.fee_rate_pct / 100.0
    for t in trades:
        if t.get('state') == 'open':
            symbol = t['symbol']
            snapshot = market.get(symbol)
            if snapshot and snapshot.price > 0:
                current_price = snapshot.price
                entry_price = t['entry_price']
                side = t['side']
                multiplier = 1.0 if side == 'LONG' else -1.0
                margin = t['margin_usdt']
                lev = t['leverage']
                notional_entry = margin * lev
                notional_current = notional_entry * (current_price / entry_price)
                est_fees = (notional_entry + notional_current) * fee_rate

                gross_pnl = notional_entry * (((current_price / entry_price) - 1.0) * multiplier)
                net_live_pnl = gross_pnl - est_fees
                net_live_return = (net_live_pnl / margin) * 100.0

                t['current_price'] = current_price
                t['live_return_pct'] = round(net_live_return, 2)
                t['live_pnl_usdt'] = round(net_live_pnl, 4)
                t['fees_usdt'] = round(est_fees, 4)
            else:
                t['current_price'] = t.get('entry_price')
                t['live_return_pct'] = 0.0
                t['live_pnl_usdt'] = 0.0
                t['fees_usdt'] = 0.0
    return {'items': trades, 'count': len(trades)}


@app.get('/api/paper-account')
async def paper_account_api() -> dict:
    summary = await store.get_paper_account_summary(
        initial_balance=paper_trader.initial_balance,
        margin_pct=paper_trader.margin_pct,
        max_exposure_pct=paper_trader.max_exposure_pct,
    )
    summary['enabled'] = paper_trader.enabled
    summary['leverage'] = paper_trader.leverage
    summary['margin_pct'] = paper_trader.margin_pct
    summary['max_exposure_pct'] = paper_trader.max_exposure_pct
    return summary


@app.get('/api/paper-analytics')
async def paper_analytics_api(
    hours: int = Query(default=0, ge=0, le=24 * 3650),
    start_date: str | None = None,
    end_date: str | None = None,
    source: str | None = None,
) -> dict:
    sources = await store.get_paper_source_analytics(
        hours=None if hours == 0 else hours,
        start_date=start_date,
        end_date=end_date,
        source=source,
    )
    open_trades = await store.list_paper_trades(
        state='open',
        limit=1000,
        hours=None if hours == 0 else hours,
        start_date=start_date,
        end_date=end_date,
        source=source,
    )
    fee_rate = paper_trader.fee_rate_pct / 100.0
    author_unrealized: dict[str, float] = {}
    for t in open_trades:
        sym = t.get('symbol')
        snapshot = market.get(sym) if sym else None
        cur_price = snapshot.price if snapshot and snapshot.price > 0 else None
        entry_price = t.get('entry_price')
        if cur_price and entry_price and entry_price > 0:
            multiplier = 1.0 if t.get('side') == 'LONG' else -1.0
            margin = t['margin_usdt']
            lev = t['leverage']
            notional_entry = margin * lev
            notional_current = notional_entry * (cur_price / entry_price)
            est_fees = (notional_entry + notional_current) * fee_rate
            gross_pnl = notional_entry * (((cur_price / entry_price) - 1.0) * multiplier)
            net_live_pnl = gross_pnl - est_fees
            u = (t.get('username') or '').lower()
            author_unrealized[u] = author_unrealized.get(u, 0.0) + net_live_pnl

    for s in sources:
        u = (s.get('username') or '').lower()
        s['unrealized_pnl'] = round(author_unrealized.get(u, 0.0), 4)
    return {'sources': sources, 'count': len(sources)}


@app.post('/api/paper-trades/{trade_id}/close')
async def close_paper_trade_api(trade_id: int) -> dict:
    closed = await paper_trader.close_trade(trade_id, reason='manual')
    if not closed:
        raise HTTPException(404, 'open paper trade not found or failed to close')
    return {'ok': True, 'trade': closed}


@app.get('/api/statistics')
async def statistics_api(
    hours: int = Query(default=0, ge=0, le=24 * 3650),
    start_date: str | None = None,
    end_date: str | None = None,
    source: str | None = None,
) -> dict:
    return await store.statistics(
        None if hours == 0 else hours,
        source=source,
        start_date=start_date,
        end_date=end_date,
    )


@app.get('/api/settings')
async def get_runtime_settings_api() -> dict:
    return {
        **runtime_values,
        'threads_provider': getattr(social, 'name', settings.threads_provider),
        'image_analysis_enabled': vision.enabled,
        'deepseek_model': settings.deepseek_model,
        'gemini_model': settings.gemini_model,
    }


@app.put('/api/settings')
async def update_runtime_settings_api(body: RuntimeSettingsUpdate) -> dict:
    updates = body.model_dump(exclude_none=True)
    if 'threads_watchlist' in updates:
        updates['threads_watchlist'] = _normalize_watchlist(updates['threads_watchlist'])
    if not updates:
        return dict(runtime_values)
    _apply_runtime_settings(updates)
    await store.save_runtime_settings(updates)
    if 'paper_force_tp_enabled' in updates or 'paper_force_tp_pct' in updates or 'paper_force_tp_mode' in updates:
        asyncio.create_task(paper_trader.check_open_trades())
    if 'paper_max_open' in updates or 'paper_trading_enabled' in updates or 'paper_max_exposure_pct' in updates:
        asyncio.create_task(paper_trader.scan_candidate_signals())
    return dict(runtime_values)
