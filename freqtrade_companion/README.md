# Raeved Freqtrade Observer

This companion is the Freqtrade side of Raeved's integration. The current stage
is intentionally **observation-only**.

Safety boundaries:

- Freqtrade runs with `dry_run=true`.
- `force_entry_enable=false`.
- `RaevedTechnicalObserver.confirm_trade_entry()` rejects every order while
  `RAEVED_FREQTRADE_OBSERVATION_ONLY=true`.
- Raeved's Freqtrade client exposes read-only GET methods only.
- Native macOS operation binds the API to `127.0.0.1`.
- Docker remains an optional fallback and publishes port 8080 on localhost only.

The purpose of this stage is to let both systems generate, compare, and durably
journal opportunities before any Freqtrade dry-run order submission is enabled.

## What it provides

The bundled `RaevedTechnicalObserver` strategy analyzes Binance USD-M futures on
5-minute candles and exposes:

- `enter_long` / `enter_short` technical opportunities;
- EMA 20 / EMA 50;
- RSI 14;
- ATR 14;
- MACD 12/26/9;
- volume context;
- 20-candle breakout levels;
- `raeved_technical_strength`;
- `raeved_trend_side`.

Raeved reads those values through Freqtrade's authenticated REST API.

For a Raeved-originated plan, the technical result is classified as:

```text
confirm      Freqtrade agrees with the side/trend
neutral      no strong supporting or opposing technical evidence
conflict     Freqtrade has meaningful opposite technical evidence
adjust       side/trend agrees, but execution geometry could be improved
unavailable  Freqtrade data could not be obtained
```

`adjust` is still research metadata only. Raeved does **not** automatically
replace its Entry/SL yet.

For Freqtrade-originated opportunities, Raeved now keeps two distinct overlap
concepts:

```text
Raeved paper/shadow overlap
    → research/advisory context only

Actual Freqtrade open trade on the pair
    → hard executable collision
```

This matters because the paper/shadow ledger is counterfactual research, while
Freqtrade's `/status` response represents the executable dry/live ledger.
Standard Freqtrade allows only one open trade per pair.

## Recommended: native macOS / Apple Silicon

Docker is not required for Raeved. If native Freqtrade is already installed and
`freqtrade --version` works, keep Freqtrade in its own virtual environment.

Example layout:

```text
~/personal-workspace/
    raeved-crypto-flow/
    freqtrade/
```

Copy the observer files from Raeved into the native Freqtrade checkout:

```bash
cd ~/personal-workspace/raeved-crypto-flow

mkdir -p ~/personal-workspace/freqtrade/user_data/strategies

cp freqtrade_companion/user_data/strategies/RaevedTechnicalObserver.py \
  ~/personal-workspace/freqtrade/user_data/strategies/

cp freqtrade_companion/user_data/config.observer.json \
  ~/personal-workspace/freqtrade/user_data/
```

The checked-in native config binds the API to:

```text
127.0.0.1:8080
```

It intentionally omits a disabled `telegram` block so current Freqtrade schema
validation does not require Telegram credentials.

Set API secrets directly in your local Freqtrade config or through supported
Freqtrade environment overrides. Keep them out of git.

Before every observer launch, keep the independent order-veto guard enabled:

```bash
cd ~/personal-workspace/freqtrade
source .venv/bin/activate
export RAEVED_FREQTRADE_OBSERVATION_ONLY=true

freqtrade trade \
  --config user_data/config.observer.json \
  --strategy RaevedTechnicalObserver
```

Verify:

```bash
curl http://127.0.0.1:8080/api/v1/ping
```

Expected:

```json
{"status":"pong"}
```

Then test one authenticated endpoint:

```bash
curl -u 'raeved-observer:YOUR_PASSWORD' \
  http://127.0.0.1:8080/api/v1/whitelist
```

## Connect Raeved

Set the connection values in the **root Raeved `.env`**:

```text
FREQTRADE_OBSERVATION_ENABLED=true
FREQTRADE_API_BASE=http://127.0.0.1:8080/api/v1
FREQTRADE_USERNAME=raeved-observer
FREQTRADE_PASSWORD=<same password configured in native Freqtrade>
FREQTRADE_TIMEFRAME=5m
FREQTRADE_POLL_SECONDS=15
FREQTRADE_POLL_CONCURRENCY=4
FREQTRADE_MIN_STOP_ATR_MULTIPLE=1.0
FREQTRADE_CONFLICT_GATE_ENABLED=false
```

Restart Raeved after changing these values.

Keep `FREQTRADE_CONFLICT_GATE_ENABLED=false` initially. In this mode Freqtrade
is a second opinion and research source; an opposite technical assessment is
recorded but does not veto a Raeved paper/shadow trade.

Inspect:

```text
GET http://127.0.0.1:8000/api/freqtrade
```

The payload includes current opportunities, executable collision metadata,
separate observer errors, and durable journal counts.

## Durable observation journal

Each active Freqtrade entry opportunity is persisted using the stable key:

```text
pair | side | candle
```

Repeated polling of the same signal candle updates the same opportunity rather
than creating duplicates.

A corresponding `observed` external execution intent is also created
idempotently. The intent is only a durable future-work record at this stage; no
code path submits it to Freqtrade.

The journal keeps:

```text
freqtrade_opportunities
external_execution_intents
external_execution_events
```

Intent state transitions use compare-and-swap semantics so a stale retry cannot
blindly advance an intent twice.

## Current decision behavior

### Raeved originates

```text
Threads signal
    ↓
Raeved source + market viability
    ↓
Raeved Entry / TP / SL
    ↓
Freqtrade technical assessment
    ↓
confirm / neutral / conflict / adjust
    ↓
Raeved paper or shadow path
```

If ATR indicates the Raeved stop is too tight, the observer can propose a wider
SL. That proposal remains stored/logged research metadata.

### Freqtrade originates

```text
Freqtrade enter_long / enter_short
    ↓
read actual Freqtrade /status ledger
    ↓
read Raeved paper/shadow overlap
    ↓
persist opportunity + observed intent
    ↓
actual Freqtrade trade already open on pair?
    yes → eligible_external=false
    no  → eligible_external=true
```

A same-side, opposite-side, or mixed Raeved paper position remains visible as
research overlap, but it does not by itself hard-block the independent
Freqtrade opportunity.

No Threads signal is required for a Freqtrade-originated opportunity.

## Optional Docker fallback

Native operation is the recommended path for the current Apple Silicon setup,
but Docker Compose remains available as a fallback:

```bash
cp .env.example .env
docker compose pull
docker compose up -d
```

The native config binds to `127.0.0.1`; Compose explicitly overrides the
container's API listener to `0.0.0.0` so host-to-container forwarding works.
The published host port is still restricted to:

```text
127.0.0.1:8080:8080
```

## Do not promote yet

Do **not** change:

```text
RAEVED_FREQTRADE_OBSERVATION_ONLY=true
```

There is still no order-submission method in Raeved's Freqtrade client.

The next phase is explicit Freqtrade **dry-run execution + reconciliation**:
submit an already-authorized durable intent, reconcile ambiguous submissions
against Freqtrade state, re-anchor the plan to the actual fill, and enforce
risk-to-stop sizing before any later live-execution discussion.
