# Raeved Crypto Flow

AI-assisted **crypto futures** social-signal research and paper-trading platform.

## Current scope

Raeved is deliberately **Binance USD-M Futures paper-only**. It consumes public Threads posts and public Binance futures market data, classifies futures-oriented crypto signals with DeepSeek, measures what futures mark prices do after every signal, and simulates LONG/SHORT positions with virtual USDT.

There is no spot-trading path, no authenticated exchange client, and no live-order code.

## Futures-first research pipeline

1. Poll selected public Threads profiles through `tamnd/threads-cli`.
2. Keep posts inside the configurable research window (1 hour by default), sort by timestamp, and deduplicate by Threads post ID.
3. Apply a cheap deterministic crypto/futures relevance pre-filter.
4. Send candidate posts to DeepSeek V4 Flash in non-thinking JSON mode.
5. Validate model output and require every AI-returned asset to be explicitly grounded in the source post.
6. Normalize `$BMT`, `BMT/USDT`, and `BMTUSDT` into canonical `BMTUSDT` futures symbols.
7. Convert bullish/bearish analysis into deterministic `LONG` / `SHORT` / `NONE` signals.
8. Resolve every signal against **Binance USD-M Futures**, never Binance Spot.
9. Use the public futures premium-index endpoint for immediate **mark price** discovery and start a public mark-price WebSocket stream for dynamically discovered contracts.
10. Record market outcomes at `+30s`, `+1m`, `+5m`, and `+15m`, including signals below the execution threshold.
11. Record social-detection latency, AI latency, and post-to-mark-price latency.
12. For actionable signals, validate that current mark price has not moved too far from an explicit source entry zone. Posts without an entry have a shorter execution-age gate.
13. Simulate USD-M futures LONG/SHORT positions with virtual margin, fees, slippage, configurable leverage, position limits, and per-asset margin limits.
14. Persist posts, signals, trades, outcomes, equity snapshots, and runtime settings in SQLite.
15. Explore the experiment through the interactive research terminal at `/`.

## Binance USD-M Futures only

The market layer intentionally uses:

```text
REST:      https://fapi.binance.com
WebSocket: wss://fstream.binance.com/ws
```

Dynamic discovery checks a Binance USD-M Futures contract through:

```text
/fapi/v1/premiumIndex?symbol=<ASSET>USDT
```

and uses `markPrice` as the research/paper baseline. Newly discovered valid contracts are streamed through:

```text
<symbol>@markPrice@1s
```

The six configured `MARKET_SYMBOLS` are only always-on futures feeds. Raeved is not restricted to those assets; any AI-grounded USD-M futures contract can be discovered dynamically.

A contract is shown as unsupported only when the current Binance USD-M Futures public API cannot resolve it.

## Futures paper account

Raeved uses a one-way signed-position model:

```text
positive quantity = LONG
negative quantity = SHORT
```

Virtual account equity is:

```text
wallet balance + unrealized futures P&L
```

Margin is reserved conceptually rather than treated like a spot purchase. `MAX_POSITION_PCT` and `MAX_ASSET_EXPOSURE_PCT` represent **margin allocation limits**. Notional exposure scales with `PAPER_LEVERAGE`.

Example:

```text
wallet equity        $100,000
MAX_POSITION_PCT     3%
PAPER_LEVERAGE       2x
```

A new signal can allocate up to roughly `$3,000` margin / `$6,000` notional before asset-exposure and available-margin limits.

Opposite signals reduce/close the current one-way position first. A single signal does not flip through zero into a new opposite position; a later signal can open the new side.

### Leverage policy

Raeved does **not** blindly mirror leverage written by a source. A post may advertise `25x`, `50x`, etc., but the simulator uses the locally configured `PAPER_LEVERAGE`.

Default:

```text
PAPER_LEVERAGE=1
```

This can be changed through runtime settings up to the current validation cap of `20x`, but conservative leverage is recommended while the strategy is still being measured.

Liquidation modeling and funding-payment accounting are not implemented yet and are explicitly reported as current limitations.

## Stale-entry protection

The research window and execution window are intentionally different.

Default:

```text
THREADS_MAX_POST_AGE_SECONDS=3600
ENTRY_MAX_DEVIATION_PCT=0.03
NO_ENTRY_MAX_AGE_SECONDS=300
```

A post may still be researched for up to one hour, but execution is stricter:

- If an explicit `ENTRY` or entry zone exists, the current futures mark price must remain within the configured deviation from that zone.
- If no explicit entry exists, the post can only execute while younger than `NO_ENTRY_MAX_AGE_SECONDS`.
- Failed entry validation never removes the research signal or its market-outcome measurements.

This prevents a one-hour research window from becoming a one-hour chase window.

## Outcome and latency analytics

Each market-supported futures signal gets an outcome record even when `side=NONE`. This lets Raeved measure whether score thresholds are actually calibrated.

Standard reaction windows:

```text
mark-price baseline -> +30s -> +1m -> +5m -> +15m
```

Returns are stored both raw and direction-adjusted. A falling futures price is therefore a positive directional outcome for a bearish/SHORT signal.

Latency metrics include:

```text
post timestamp -> scraper detection
AI request start -> AI result
scraper detection -> futures mark price ready
post timestamp -> futures mark price ready
```

## Interactive research terminal

The root page is futures-specific and includes:

- Futures paper equity, wallet balance and P&L
- Used margin and available margin
- Gross and net notional exposure
- Configured paper leverage
- LONG/SHORT paper positions
- Signals and futures paper fills
- USD-M market coverage
- 30s / 1m / 5m / 15m reaction statistics
- Win rates, averages, medians, best/worst reactions
- Signal-volume trend
- Score-vs-return calibration
- Source leaderboards
- Event-type and score-band analytics
- Runtime watchlist, signal threshold, margin limits, fees/slippage, leverage, research-window and stale-entry controls

The UI is self-contained HTML/CSS/JavaScript and requires no front-end build step.

## Runtime-configurable settings

Validated hot updates include:

- Threads watchlist
- Threads polling interval
- Threads polling concurrency (bounded at 12 profile fetches)
- Threads fetch limit
- Research post-age window
- Minimum signal score
- Maximum margin allocation per signal
- Maximum per-asset margin exposure
- Paper leverage
- Simulated trading fee
- Simulated slippage
- Maximum distance from explicit entry zone
- Maximum execution age without explicit entry
- Equity snapshot interval

Runtime settings are persisted in SQLite and restored after restart.

## Threads ingestion

Install `threads-cli` locally with Go:

```bash
go install github.com/tamnd/threads-cli/cmd/th@v0.1.1
export PATH="$PATH:$(go env GOPATH)/bin"
th whoami
```

Using an absolute path in `.env` avoids shell-PATH differences:

```text
THREADS_CLI_PATH=/Users/your-user/go/bin/th
```

Raeved invokes:

```bash
th profile <handle> --posts -n 10 -o json --no-cache
```

Pinned posts can appear ahead of newer posts, so Raeved parses timestamps and sorts them before applying the research-age gate.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

For a futures-only experiment, use a separate database from earlier spot tests:

```text
DATABASE_PATH=./data/raeved-futures.db
```

Example:

```text
DEEPSEEK_API_KEY=...
THREADS_PROVIDER=cli
THREADS_CLI_PATH=/Users/your-user/go/bin/th
THREADS_WATCHLIST=incomes_sharks,gorillacryptox,alexandrosnguyen.real
THREADS_POLL_SECONDS=15
THREADS_POLL_CONCURRENCY=6
THREADS_FETCH_LIMIT=20
THREADS_MAX_POST_AGE_SECONDS=3600
MIN_SIGNAL_SCORE=75
PAPER_LEVERAGE=1
PAPER_FEE_RATE=0.001
PAPER_SLIPPAGE_RATE=0.0005
ENTRY_MAX_DEVIATION_PCT=0.03
NO_ENTRY_MAX_AGE_SECONDS=300
BINANCE_FUTURES_REST_BASE=https://fapi.binance.com
BINANCE_FUTURES_WS_BASE=wss://fstream.binance.com/ws
```

Old `BINANCE_REST_BASE` / `BINANCE_WS_BASE` spot values are intentionally ignored by the futures-only configuration.

Do **not** commit `.env`.

Run:

```bash
uvicorn app.main:app --reload
```

Open:

- `http://localhost:8000/` — futures research terminal
- `http://localhost:8000/health` — runtime health
- `http://localhost:8000/api/state` — current futures state/activity
- `http://localhost:8000/api/analytics` — analytics payload
- `http://localhost:8000/api/settings` — runtime settings

## Tests

```bash
pytest -q
```

Coverage includes futures LONG/SHORT execution, leverage/margin behavior, fees/slippage, asset normalization, AI hallucination grounding, Threads stale/pinned handling, dynamic USD-M futures discovery, entry-zone validation, outcome analytics, latency calculations, and runtime-setting persistence.

## Current safeguards

- Futures paper mode only; no live execution adapter exists.
- Binance integration is public/read-only USD-M Futures market data.
- AI-returned assets must be explicitly present in the source post.
- AI never chooses position size or Raeved leverage.
- Deterministic signal threshold.
- Configurable margin-allocation and per-asset exposure limits.
- Configurable simulated fees and slippage.
- Explicit stale-entry validation.
- Threads post-ID deduplication.
- Unknown futures contracts are verified before dynamic streaming.
- Low-score signals are measured but cannot execute.

## Known limitations / next research work

- Portfolio state is still in memory; restart-safe reconstruction is required.
- Incomplete reaction windows are not resumed after restart.
- Daily-loss enforcement and stronger drawdown gates are not implemented yet.
- Funding payments are not modeled yet.
- Liquidation price / maintenance-margin modeling is not implemented yet.
- Source leverage, TP and SL values are not yet fully persisted as structured trade-plan metadata.
- Image/chart signal extraction is not implemented.
- Source reputation weighting should be derived from evidence rather than hard-coded prematurely.
- Scraper/runtime ingestion telemetry should be expanded.

## Promotion path

`futures paper -> futures shadow -> micro-live -> limited-live -> production`

No live futures execution should be introduced until profitability, drawdown, latency, liquidation risk, signal quality, source quality, and operational-reliability gates are defined and met.
