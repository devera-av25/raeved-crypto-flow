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
6. Validate the model response with Pydantic.
7. Convert analysis into a deterministic signal score.
8. Read the latest price from Binance public WebSocket streams.
9. Simulate a paper trade with position limits, fees and slippage.
10. Persist posts, signals and trades in SQLite.
11. Show current paper portfolio and activity at `/`.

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
  "threads_last_error": null
}
```

## Tests

```bash
pytest -q
```

## Current safeguards

- Paper mode only; no live execution adapter exists.
- Binance integration is public/read-only WebSocket market data.
- Model output is schema validated before use.
- AI never determines position size directly.
- Deterministic minimum signal threshold.
- Maximum per-trade and per-asset exposure limits.
- Simulated fees and slippage.
- Spot-only simulated sells; no leverage or synthetic shorts.
- Threads post IDs are deduplicated before analysis/trading.
- Stale/pinned Threads posts are filtered by age before entering the pipeline.

## Known MVP limitations

- Public-profile monitoring is polling based; it is not a guaranteed push/streaming feed.
- The anonymous crawler surface can change if Threads changes its public/server-rendered pages.
- `threads-cli` only sees content exposed publicly; private/login-walled content is unavailable.
- The current Binance feed subscribes only to `MARKET_SYMBOLS`. Signals for other assets are stored but cannot paper-trade until their market symbol is available in the feed.
- The portfolio is kept in memory while trades/posts are persisted; restart-safe portfolio reconstruction is a planned next step.
- The first signal formula is an experiment baseline, not a validated profitable strategy.
- Historical replay, source reputation scoring, market-reaction windows, drawdown gates and richer analytics remain to be added.

## Docker

The Dockerfile builds and includes `threads-cli` v0.1.1 in a separate Go build stage, so the runtime image does not need a Go toolchain.

## Promotion path

The intended progression is:

`paper -> shadow -> micro-live -> limited-live -> production`

Live execution should only be introduced after measurable profitability, drawdown, signal-quality and operational-reliability gates are defined and met.
