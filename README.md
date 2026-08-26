# Raeved Crypto Flow

AI-assisted crypto social-signal research and paper-trading platform.

## Current scope

This branch is deliberately **paper-only**. It consumes public market data and posts from selected public Threads profiles, classifies crypto signals with DeepSeek, measures what the market does after every signal, and simulates spot trades with virtual USDT. There is no authenticated exchange client and no live-order code.

### Research pipeline

1. Poll selected public Threads profiles through `tamnd/threads-cli` using Threads' anonymous public crawler surface.
2. Keep posts inside the configured research window (one hour by default), reject older pinned/stale posts, and sort by post timestamp.
3. Deduplicate posts in SQLite by Threads post ID.
4. Apply a cheap deterministic crypto/trading relevance pre-filter.
5. Send candidate posts to DeepSeek V4 Flash in non-thinking JSON mode.
6. Validate model output, verify that returned assets are actually mentioned in the post, and normalize labels such as `$BMT`, `BMT/USDT`, or `BMTUSDT` into one canonical symbol.
7. Convert analysis into a deterministic signal score.
8. Resolve every signal against Binance public market data, including signals below the execution threshold.
9. Record the market price when the signal becomes observable, then measure direction-adjusted reactions at `+30s`, `+1m`, `+5m`, and `+15m`.
10. Record social-detection latency, AI latency, and end-to-end price-ready latency.
11. Only signals above the configured execution threshold may enter the paper executor.
12. Before execution, apply a stale-entry guard: explicit entry/entry-zone posts must still be close to current market, while posts with no explicit entry must still be very fresh.
13. Simulate spot trades with position/exposure limits, fees, slippage, average cost basis, realized P&L, and no synthetic shorts.
14. Persist posts, signals, trades, outcomes, equity snapshots, and runtime setting overrides in SQLite.
15. Explore the experiment through the interactive research terminal at `/`.

## Interactive research terminal

The root page is now an interactive dashboard rather than a static activity list. It refreshes from the analytics API and includes:

- Paper equity, cash, total/realized/unrealized P&L and max drawdown.
- Signal counts, actionable signals, paper fills and market coverage.
- `30s / 1m / 5m / 15m` direction-adjusted return statistics.
- Win rates, averages, medians, best/worst reactions and sample counts.
- Signal-volume trends.
- Score-vs-5-minute-return scatter analysis for score calibration.
- Source leaderboards and detailed account-by-account performance.
- Event-type performance (for example trade signals vs technical analysis vs price moves).
- Score-band analysis (`0-39`, `40-59`, `60-74`, `75-84`, `85+`).
- Open-position value, cost basis, current price, unrealized return and portfolio weight.
- Time-window, source and minimum-score filters.
- A Settings workspace for validated runtime configuration.

The terminal uses only local HTML/CSS/JavaScript and the app's own APIs; it does not require a front-end build tool or third-party chart library.

## Runtime-configurable settings

The following paper/research settings can be changed while the service is running:

- Threads watchlist
- Threads polling interval
- Threads fetch limit
- Maximum accepted post age / research window
- Minimum signal score
- Maximum position percentage
- Maximum per-asset exposure percentage
- Simulated trading fee
- Simulated slippage
- Equity snapshot interval
- Maximum distance from an explicit entry zone before execution is blocked
- Maximum execution age for posts that do not provide an explicit entry

Runtime changes are validated by Pydantic, persisted in SQLite, and restored after restart. `DELETE /api/settings` clears those overrides.

Provider/model/database/start-cash settings remain restart-required because they construct long-lived services or portfolio state.

`MAX_DAILY_LOSS_PCT` remains in configuration but is explicitly shown as **not yet enforced** rather than pretending that guard is active.

## One-hour research window and stale-entry protection

Raeved keeps public posts for up to one hour by default:

```text
THREADS_MAX_POST_AGE_SECONDS=3600
```

That wider window is for **research coverage**, not permission to blindly chase old entries.

When a post includes an explicitly labelled entry or entry zone, Raeved parses only numbers attached to `ENTRY` lines and compares the current Binance price with that zone. The default tolerance is 3%:

```text
ENTRY_MAX_DEVIATION_PCT=0.03
```

Examples:

```text
ENTRY PRICE: 0.02480
2nd ENTRY: 0.02410
```

becomes an entry zone of `0.02410–0.02480`.

```text
ENTRY Zone: 0.08700/0.08200
```

becomes `0.08200–0.08700`.

If current market is inside the zone, entry distance is 0%. If it is outside the zone, Raeved measures the percentage distance to the nearest zone boundary. An actionable signal is paper-executed only when that distance is at or below the configured tolerance.

Posts with no explicit entry are treated differently. They can still be researched for the full one-hour window, but paper execution is limited to a much shorter freshness window by default:

```text
NO_ENTRY_MAX_AGE_SECONDS=300
```

So a 40-minute-old `Buy MOVE now` post is still analyzed and measured, but is not paper-traded. A 40-minute-old post with a clearly stated entry zone may still trade only if current market remains close enough to that zone.

This keeps signal coverage broad while separating **research freshness** from **execution freshness**.

## Threads ingestion

The default MVP provider is `threads-cli`, an Apache-2.0-licensed third-party project that reads public Threads pages anonymously. It does not require a Meta login, Threads access token, or Meta App Review for public content.

Install it locally with Go:

```bash
go install github.com/tamnd/threads-cli/cmd/th@v0.1.1
export PATH="$PATH:$(go env GOPATH)/bin"
th whoami
```

For local development, using an absolute binary path in `.env` avoids shell-PATH differences:

```text
THREADS_CLI_PATH=/Users/your-user/go/bin/th
```

Raeved invokes the binary with an argument array and consumes JSON output equivalent to:

```bash
th profile <handle> --posts -n 10 -o json --no-cache
```

Pinned posts can appear ahead of newer posts on Threads' crawler surface, so Raeved parses timestamps, sorts posts, applies a configurable age gate, and then relies on persistent SQLite post-ID deduplication.

The official Meta Threads API provider is retained as an optional fallback. Set `THREADS_PROVIDER=official` and provide `THREADS_ACCESS_TOKEN` with the required Meta permissions if you want to use it.

## Dynamic Binance market data

`MARKET_SYMBOLS` defines always-on public Binance WebSocket streams (BTC, ETH, SOL, BNB, XRP and DOGE by default). Social accounts often mention smaller assets, so Raeved is not restricted to that static list.

For every normalized signal, Raeved checks `<ASSET>USDT` through Binance's public ticker endpoint when a live price is not already available. If the pair exists, the response provides an immediate research baseline and Raeved starts a WebSocket listener for that pair. Unsupported/non-Binance assets remain stored as research signals but are never paper-traded.

This is public/read-only market access; no Binance account or API key is used.

## Outcome and latency analytics

Each market-supported signal gets an outcome record even when `side=NONE`. This is intentional: a score of 60 that does not pass a threshold of 75 still needs a measured market outcome if we want to determine whether 75 is a sensible threshold.

The standard reaction windows are:

```text
baseline -> +30 seconds -> +1 minute -> +5 minutes -> +15 minutes
```

Returns are stored both as raw market movement and as direction-adjusted research movement. A bearish signal therefore treats a falling market as a positive directional outcome.

Latency metrics include:

```text
post timestamp -> scraper detection
AI request start -> AI result
scraper detection -> market price ready
post timestamp -> market price ready
```

These measurements are necessary because a social signal can look predictive at the original post timestamp while being untradeable by the time an automated system detects and processes it.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Example local configuration:

```text
DEEPSEEK_API_KEY=...
THREADS_PROVIDER=cli
THREADS_CLI_PATH=/Users/your-user/go/bin/th
THREADS_WATCHLIST=incomes_sharks,gorillacryptox,alexandrosnguyen.real
THREADS_POLL_SECONDS=15
THREADS_FETCH_LIMIT=10
THREADS_MAX_POST_AGE_SECONDS=3600
MIN_SIGNAL_SCORE=75
ENTRY_MAX_DEVIATION_PCT=0.03
NO_ENTRY_MAX_AGE_SECONDS=300
PAPER_FEE_RATE=0.001
PAPER_SLIPPAGE_RATE=0.0005
ANALYTICS_SNAPSHOT_SECONDS=15
BINANCE_REST_BASE=https://api.binance.com
```

Do **not** commit `.env`.

Run:

```bash
uvicorn app.main:app --reload
```

Open:

- `http://localhost:8000/` — interactive research terminal
- `http://localhost:8000/health` — runtime health
- `http://localhost:8000/api/state` — current state/activity
- `http://localhost:8000/api/analytics` — analytics payload
- `http://localhost:8000/api/settings` — runtime settings metadata

Analytics filters are available as query parameters, for example:

```text
/api/analytics?window_hours=168&source=gorillacryptox&min_score=60
```

## Tests

```bash
pytest -q
```

The suite covers paper execution safeguards, asset-symbol normalization and hallucination guards, Threads payload normalization, anonymous CLI stale/pinned-post filtering, dynamic Binance pair discovery, stale-entry validation, outcome analytics, latency calculations, and runtime-settings persistence.

## Current safeguards

- Paper mode only; no live execution adapter exists.
- Binance integration is public/read-only market data.
- Model output is schema validated before use.
- AI-returned assets must be explicitly present in the source post before they can become signals.
- AI never determines position size directly.
- Deterministic minimum signal threshold.
- Maximum per-trade and per-asset exposure limits.
- Configurable simulated fees and slippage.
- Spot-only simulated sells; no leverage or synthetic shorts.
- Threads post IDs are deduplicated before analysis/trading.
- One-hour default research window captures more potentially useful posts.
- Explicit-entry signals are blocked when current market has moved too far from the stated entry zone.
- Older posts with no explicit entry remain research-only instead of being blindly executed.
- Unknown Binance pairs are verified before dynamic WebSocket monitoring.
- Low-score signals are measured for research but cannot execute.

## Known limitations / next research work

- Entry extraction currently focuses on explicitly labelled `ENTRY` lines. More complex chart-only/image-only entries require future media analysis.
- The fixed entry-distance percentage is a first guardrail; volatility/ATR-aware tolerances should be evaluated from collected evidence later.
- The anonymous Threads crawler surface can change if Threads changes its public/server-rendered pages.
- `threads-cli` only sees public content; private/login-walled content is unavailable.
- Portfolio state is still in memory; restart-safe portfolio reconstruction is the next reliability milestone.
- Daily-loss runtime enforcement and stronger drawdown gates are not implemented yet.
- Current reaction windows are fixed to 30s/1m/5m/15m for experiment comparability.
- Source reputation weighting and event-specific thresholds should be derived from collected evidence rather than hard-coded prematurely.
- Historical replay/backtesting remains a future research milestone.

## Docker

The Dockerfile builds and includes `threads-cli` v0.1.1 in a separate Go build stage, so the runtime image does not need a Go toolchain.

## Promotion path

The intended progression remains:

`paper -> shadow -> micro-live -> limited-live -> production`

No live execution should be introduced until measurable profitability, drawdown, signal-quality, latency, source-quality and operational-reliability gates are defined and met.
