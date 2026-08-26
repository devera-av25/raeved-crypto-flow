import asyncio
import logging
import re
from contextlib import asynccontextmanager

import truststore
from fastapi import FastAPI

# Python.org installs on macOS don't always use the same certificate store as
# the operating system. Use the native trust store so HTTPS/WSS connections
# honor certificates trusted by macOS (including managed-network CAs).
truststore.inject_into_ssl()

from .ai import DeepSeekAnalyzer
from .config import get_settings
from .dashboard import dashboard_html
from .market import BinancePublicPriceFeed
from .models import SocialPost
from .paper import PaperExecutor, SignalEngine
from .social import ThreadsCliProvider, ThreadsOfficialProvider
from .store import Store

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)
settings = get_settings()
store = Store(settings.database_path)
market = BinancePublicPriceFeed(
    settings.binance_ws_base,
    settings.symbols,
    rest_base=settings.binance_rest_base,
)
ai = DeepSeekAnalyzer(settings.deepseek_api_key, settings.deepseek_base_url, settings.deepseek_model)
signals = SignalEngine(settings.min_signal_score)
paper = PaperExecutor(settings.starting_cash_usdt, settings.max_position_pct, settings.max_asset_exposure_pct)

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

CRYPTO_TERMS = {
    'btc', 'bitcoin', 'eth', 'ethereum', 'sol', 'solana', 'bnb', 'xrp', 'doge', 'dogecoin', 'crypto',
    'token', 'blockchain', 'etf', 'stablecoin', 'binance', 'coinbase', 'exchange', 'wallet', 'airdrop',
    'listing', 'delisting', 'hack', 'exploit', 'usdt', 'spot', 'futures', 'long', 'short', 'buy', 'sell',
    'entry', 'target', 'targets', 'take-profit', 'profit', 'stop', 'loss', 'bullish', 'bearish', 'dca',
}
TICKER_PATTERN = re.compile(r'(?<!\w)[$#]([A-Za-z][A-Za-z0-9]{1,9})(?=\b|/)', re.IGNORECASE)
PAIR_PATTERN = re.compile(r'\b[A-Za-z][A-Za-z0-9]{1,9}\s*/\s*USDT\b', re.IGNORECASE)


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
    try:
        analysis = await ai.analyze(post)
    except Exception:
        log.exception('AI analysis failed for post %s', post.id)
        return

    for signal in signals.build(post.id, post.username, analysis):
        await store.save_signal(signal)
        if signal.side == 'NONE':
            continue

        # Social accounts frequently mention altcoins outside the always-on
        # watchlist. Resolve those pairs against Binance public market data on
        # demand, then keep valid pairs streaming over WebSocket.
        snap = await market.ensure_price(signal.symbol)
        if not snap:
            log.info('No Binance USDT market for signal %s; signal stored only', signal.symbol)
            continue

        prices = {k.upper(): v.price for k, v in market.latest.items()}
        trade = paper.simulate(signal, snap.price, prices)
        if trade:
            await store.save_trade(trade)
            log.info('PAPER %s %s score=%s fill=%s', signal.side, signal.symbol, signal.score, trade.fill_price)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await store.init()
    market_task = asyncio.create_task(market.run(), name='market-feed')
    social_task = asyncio.create_task(social.run(process_post), name='threads-poller')
    app.state.tasks = [market_task, social_task]
    yield
    for task in app.state.tasks:
        task.cancel()
    await asyncio.gather(*app.state.tasks, return_exceptions=True)
    await social.close()
    await market.close()
    await ai.close()


app = FastAPI(title='Raeved Crypto Flow', version='0.1.0', lifespan=lifespan)


@app.get('/health')
async def health() -> dict:
    return {
        'status': 'ok',
        'mode': 'paper-only',
        'deepseek_configured': bool(settings.deepseek_api_key),
        'threads_provider': social.name,
        'threads_configured': social.configured,
        'threads_last_error': social.last_error,
        'market_provider': 'binance-public-websocket+rest-discovery',
        'market_symbols_live': len(market.latest),
        'market_symbols_expected': len(settings.symbols),
        'market_symbols_discovered': max(0, len(market.symbols) - len(settings.symbols)),
    }


@app.get('/api/state')
async def state() -> dict:
    activity = await store.recent_activity()
    prices = {k.upper(): v.price for k, v in market.latest.items()}
    return {
        'mode': 'paper-only',
        'social_source': 'threads',
        'social_provider': social.name,
        'watchlist': settings.watchlist,
        'prices': prices,
        'portfolio': {
            'starting_cash_usdt': settings.starting_cash_usdt,
            'cash_usdt': paper.portfolio.cash_usdt,
            'equity_usdt': paper.portfolio.equity(prices),
            'positions': paper.portfolio.positions,
        },
        'activity': activity,
    }


@app.get('/')
async def dashboard():
    return dashboard_html()
