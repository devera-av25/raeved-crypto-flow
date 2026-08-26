# Raeved Crypto Flow

AI-assisted crypto signal research and paper-trading platform.

## MVP scope

This branch is deliberately **paper-only**. It consumes public market data and posts from selected public Threads profiles, classifies potentially relevant crypto events with DeepSeek, and simulates spot trades with virtual USDT. There is no authenticated exchange client and no live-order code.

### Pipeline

1. Poll selected public Threads profiles through `tamnd/threads-cli` using Threads' anonymous public crawler surface.
2. Ignore stale/pinned posts older than the configured freshness window and sort by post timestamp.
3. Deduplicate posts in SQLite by Threads post ID.
4. Apply a cheap deterministic crypto/trading relevance pre-filter.
5. Send candidate posts to DeepSeek V4 Flash in non-thinking JSON mode.
6. Validate the model response with Pydantic and normalize asset labels such as `$BMT`, `BMT/USDT`, or `BMTUSDT` into one canonical symbol.
7. Convert analysis into a deterministic signal score.
8. Read always-on prices from Binance public WebSocket streams.
9. For AI-detected assets outside the always-on list, verify the USDT pair with Binance's public REST ticker and start a WebSocket listener dynamically.
10. Simulate a paper trade with position limits, fees and slippage.
11. Persist posts, signals and trades in SQLite.
12. Show current paper portfolio and activity at `/`.

## Threads ingestion

The default MVP provider is `threads-cli`, an Apache-2.0-licensed third-party project that reads public Threads pages anonymously. It does not require a Meta login, Threads access token, or Meta App Review for public content.

Install it locally with Go:

```bash
go install github.com/tamnd/threads-cli/cmd/th@v0.1.1
export PATH="$PATH:$(go env GOPATH)/bin"
th whoami
```

Raeved invokes the `th` binary as a subprocess and consumes its JSON output. The provider requests recent posts with a command equivalent to:

```bash
th profile <handle> --posts -n 10 -o json --no-cache
```

Pinned posts can appear ahead of newer posts on Threads' crawler surface, so Raeved does not trust response order. It parses timestamps, sorts posts, filters stale items, and then relies on SQLite post-ID deduplication before analysis.

The official Meta Threads API provider is still available as an optional fallback. Set `THREADS_PROVIDER=official` and provide `THREADS_ACCESS_TOKEN` with the required Meta permissions if you want to use it.

## Dynamic Binance market data

`MARKET_SYMBOLS` defines the always-on public Binance WebSocket streams (BTC, ETH, SOL, BNB, XRP and DOGE by default). Social accounts often mention smaller assets such as BMT, BTR, KAITO, MOVE, LTC or ZEC, so Raeved is not restricted to that static list.

When DeepSeek produces a signal for a new asset, Raeved checks `<ASSET>USDT` against Binance's public `/api/v3/ticker/price` endpoint. If the pair exists, that response provides the immediate paper-trading price and Raeved starts a WebSocket listener for the newly discovered pair. Unsupported/non-Binance assets are kept as signals but are not paper-traded.

This remains completely public/read-only market access; no Binance account or API key is used.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Add your local credentials/configuration to `.env`:

```text
DEEPSEEK_API_KEY=...
THREADS_PROVIDER=cli
THREADS_CLI_PATH=th
THREADS_WATCHLIST=incomes_sharks,gorillacryptox,alexandrosnguyen.real
THREADS_POLL_SECONDS=15
THREADS_FETCH_LIMIT=10
THREADS_MAX_POST_AGE_SECONDS=300
BINANCE_REST_BASE=https://api.binance.com
```

Do **not** commit `.env`.

Run:

```bash
uvicorn app.main:app --reload
```

Open `http://localhost:8000` for the dashboard and `http://localhost:8000/health` for runtime status.

Expected health metadata when the CLI provider is available:

```json
{
  "threads_provider": "threads-cli-anonymous",
  "threads_configured": true,
  "threads_last_error": null,
  "market_provider": "binance-public-websocket+rest-discovery"
}
```

## Tests

```bash
pytest -q
```

The test suite covers paper execution safeguards, AI asset-symbol normalization, official Threads payload normalization, anonymous CLI stale/pinned-post filtering, and dynamic Binance pair discovery.

## Current safeguards

- Paper mode only; no live execution adapter exists.
- Binance integration is public/read-only market data.
- Model output is schema validated before use.
- AI never determines position size directly.
- Deterministic minimum signal threshold.
- Maximum per-trade and per-asset exposure limits.
- Simulated fees and slippage.
- Spot-only simulated sells; no leverage or synthetic shorts.
- Threads post IDs are deduplicated before analysis/trading.
- Stale/pinned Threads posts are filtered by age before entering the pipeline.
- AI asset labels are normalized/deduplicated before market lookup.
- Unknown Binance pairs are verified before a dynamic WebSocket listener is started.

## Known MVP limitations

- Public-profile monitoring is polling based; it is not a guaranteed push/streaming feed.
- The anonymous crawler surface can change if Threads changes its public/server-rendered pages.
- `threads-cli` only sees content exposed publicly; private/login-walled content is unavailable.
- Assets without a Binance USDT spot pair can be analyzed/stored but cannot be paper-traded by the current executor.
- The portfolio is kept in memory while trades/posts are persisted; restart-safe portfolio reconstruction is a planned next step.
- The first signal formula is an experiment baseline, not a validated profitable strategy.
- Historical replay, source reputation scoring, market-reaction windows, drawdown gates and richer analytics remain to be added.

## Docker

The Dockerfile builds and includes `threads-cli` v0.1.1 in a separate Go build stage, so the runtime image does not need a Go toolchain.

## Promotion path

The intended progression is:

`paper -> shadow -> micro-live -> limited-live -> production`

Live execution should only be introduced after measurable profitability, drawdown, signal-quality and operational-reliability gates are defined and met.
