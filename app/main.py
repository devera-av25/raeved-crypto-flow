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
}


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

    market_task = asyncio.create_task(market.run(), name='binance-market-feed')
    social_task = asyncio.create_task(social.run(process_post), name='threads-ingestion')
    try:
        yield
    finally:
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
    hours: int = Query(default=24, ge=0, le=24 * 365),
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
        signal_class=signal_class,
        source=source,
        status=status,
        side=side,
    )
    return {'items': await _enrich_market(rows), 'count': len(rows)}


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
    hours: int = Query(default=720, ge=0, le=24 * 3650),
    state: str | None = None,
    source: str | None = None,
) -> dict:
    if state and state not in {'open', 'closed'}:
        raise HTTPException(400, 'state must be open or closed')
    rows = await store.list_trades(hours=None if hours == 0 else hours, state=state, source=source)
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


@app.get('/api/statistics')
async def statistics_api(
    hours: int = Query(default=720, ge=0, le=24 * 3650),
    source: str | None = None,
) -> dict:
    return await store.statistics(None if hours == 0 else hours, source=source)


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
    return dict(runtime_values)
