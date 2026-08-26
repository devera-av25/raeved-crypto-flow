import asyncio
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import truststore
from fastapi import FastAPI, HTTPException, Query

truststore.inject_into_ssl()

from .ai import DeepSeekAnalyzer
from .analytics import OutcomeTracker
from .config import get_settings
from .dashboard import dashboard_html
from .entry import validate_entry_gate
from .market import BinanceFuturesPriceFeed
from .models import RuntimeSettingsUpdate, SocialPost
from .paper import FuturesPaperExecutor, SignalEngine
from .social import ThreadsCliProvider, ThreadsOfficialProvider
from .store import Store

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)
settings = get_settings()
store = Store(settings.database_path)
market = BinanceFuturesPriceFeed(
    settings.binance_ws_base,
    settings.symbols,
    rest_base=settings.binance_rest_base,
)
ai = DeepSeekAnalyzer(settings.deepseek_api_key, settings.deepseek_base_url, settings.deepseek_model)
signals = SignalEngine(settings.min_signal_score)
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

CRYPTO_TERMS = {
    'btc', 'bitcoin', 'eth', 'ethereum', 'sol', 'solana', 'bnb', 'xrp', 'doge', 'dogecoin', 'crypto',
    'token', 'blockchain', 'etf', 'stablecoin', 'binance', 'exchange', 'wallet', 'airdrop', 'listing',
    'delisting', 'hack', 'exploit', 'usdt', 'futures', 'perp', 'perpetual', 'long', 'short', 'buy', 'sell',
    'entry', 'target', 'targets', 'take-profit', 'profit', 'stop', 'loss', 'bullish', 'bearish', 'leverage',
}
TICKER_PATTERN = re.compile(r'(?<!\w)[$#]([A-Za-z][A-Za-z0-9]{1,9})(?=\b|/)', re.IGNORECASE)
PAIR_PATTERN = re.compile(r'\b[A-Za-z][A-Za-z0-9]{1,9}\s*/\s*USDT\b', re.IGNORECASE)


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
    signals.min_score = float(runtime_values['min_signal_score'])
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


def is_candidate(post: SocialPost) -> bool:
    words = {w.strip('.,!?()[]{}:#$').lower() for w in post.text.split()}
    if words & CRYPTO_TERMS:
        return True
    return bool(TICKER_PATTERN.search(post.text) or PAIR_PATTERN.search(post.text))


async def process_post(post: SocialPost) -> None:
    if not await store.save_post_if_new(post):
        return
    if not is_candidate(post):
        return

    ai_started_at = datetime.now(timezone.utc)
    try:
        analysis = await ai.analyze(post)
    except Exception:
        log.exception('AI analysis failed for post %s', post.id)
        return
    ai_completed_at = datetime.now(timezone.utc)

    for signal in signals.build(post.id, post.username, analysis):
        signal_id = await store.save_signal(signal)

        # Every signal is researched against Binance USD-M Futures mark price,
        # even when it is below the paper-execution threshold.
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
        if signal.side == 'NONE':
            continue

        entry_gate = validate_entry_gate(
            post.text,
            post.created_at,
            snap.price,
            max_entry_deviation_pct=float(runtime_values['entry_max_deviation_pct']),
            no_entry_max_age_seconds=int(runtime_values['no_entry_max_age_seconds']),
        )
        if not entry_gate.passed:
            zone = (
                f'{entry_gate.entry_low:g}-{entry_gate.entry_high:g}'
                if entry_gate.has_explicit_entry
                else 'none'
            )
            distance = (
                f'{entry_gate.distance_pct:.2f}%'
                if entry_gate.distance_pct is not None
                else 'n/a'
            )
            log.info(
                'FUTURES PAPER SKIP %s %s score=%s entry_gate=%s age=%.1fs entry=%s distance=%s mark=%s',
                signal.side,
                signal.symbol,
                signal.score,
                entry_gate.reason,
                entry_gate.post_age_seconds,
                zone,
                distance,
                snap.price,
            )
            continue

        prices = {k.upper(): v.price for k, v in market.latest.items()}
        trade = paper.simulate(signal, snap.price, prices)
        if trade:
            await store.save_trade(trade)
            log.info(
                'FUTURES PAPER %s %s score=%s leverage=%sx fill=%s',
                signal.side,
                signal.symbol,
                signal.score,
                paper.leverage,
                trade.fill_price,
            )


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
        positions.append({
            'symbol': symbol,
            'side': 'LONG' if quantity > 0 else 'SHORT',
            'quantity': abs(quantity),
            'signed_quantity': quantity,
            'current_price': current_price,
            # Compatibility keys retained for the current dashboard while its
            # labels are migrated from spot terminology.
            'avg_cost': avg_entry,
            'avg_entry': avg_entry,
            'market_value_usdt': notional,
            'notional_usdt': notional,
            'margin_usdt': margin,
            'leverage': leverage,
            'unrealized_pnl_usdt': unrealized,
            'unrealized_pnl_pct': (unrealized / margin) * 100 if margin > 0 else None,
            'roe_pct': (unrealized / margin) * 100 if margin > 0 else None,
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    await store.init()
    persisted = await store.get_runtime_settings()
    _apply_runtime_settings(persisted)

    market_task = asyncio.create_task(market.run(), name='futures-market-feed')
    social_task = asyncio.create_task(social.run(process_post), name='threads-poller')
    equity_task = asyncio.create_task(_record_equity_loop(), name='equity-recorder')
    app.state.tasks = [market_task, social_task, equity_task]
    yield
    for task in app.state.tasks:
        task.cancel()
    await asyncio.gather(*app.state.tasks, return_exceptions=True)
    await outcomes.close()
    await social.close()
    await market.close()
    await ai.close()


app = FastAPI(title='Raeved Crypto Futures Flow', version='0.3.0', lifespan=lifespan)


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
        'signal_threshold': signals.min_score,
        'paper_leverage': paper.leverage,
        'research_post_age_seconds': int(runtime_values['threads_max_post_age_seconds']),
        'entry_max_deviation_pct': float(runtime_values['entry_max_deviation_pct']),
        'no_entry_max_age_seconds': int(runtime_values['no_entry_max_age_seconds']),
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
        'activity': activity,
    }


@app.get('/api/analytics')
async def analytics(
    window_hours: int = Query(default=24, ge=1, le=24 * 90),
    source: str | None = Query(default=None),
    min_score: float = Query(default=0, ge=0, le=100),
) -> dict:
    data = await store.analytics(window_hours=window_hours, source=source, min_score=min_score)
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
            'binance_rest_base': settings.binance_rest_base,
            'binance_ws_base': settings.binance_ws_base,
        },
        'not_yet_enforced': {
            'max_daily_loss_pct': settings.max_daily_loss_pct,
            'liquidation_model': 'not implemented',
            'funding_payments': 'not implemented',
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
    return dashboard_html()
