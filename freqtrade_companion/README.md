# Raeved Freqtrade Observer

This companion service is the first Freqtrade integration stage for Raeved.

It is intentionally **observation-only**:

- Freqtrade runs with `dry_run=true`.
- `force_entry_enable=false`.
- `RaevedTechnicalObserver.confirm_trade_entry()` rejects every order while `RAEVED_FREQTRADE_OBSERVATION_ONLY=true`.
- Raeved's Freqtrade client has no order-submission method.
- The Docker port is published on `127.0.0.1` only.

The purpose of this stage is to let both systems generate and compare opportunities without allowing Freqtrade to place positions yet.

## What it provides

The bundled `RaevedTechnicalObserver` strategy analyzes Binance USD-M futures on 5-minute candles and exposes:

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

For a Raeved-originated plan, the result is classified as:

```text
confirm      Freqtrade agrees with the side/trend
neutral      no strong supporting or opposing technical evidence
conflict     Freqtrade has meaningful opposite technical evidence
adjust       side/trend agrees, but execution geometry could be improved
unavailable  Freqtrade data could not be obtained
```

`adjust` is currently research metadata only. Raeved does **not** automatically replace its Entry/SL yet.

Freqtrade-originated opportunities are also observed independently. If Raeved has no equivalent open research position for the same contract + side, the opportunity remains `eligible_external=true`.

## 1. Create companion credentials

From this directory:

```bash
cp .env.example .env
```

Generate unique random values, for example:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Use separate generated values for:

```text
FREQTRADE_PASSWORD
FREQTRADE_JWT_SECRET_KEY
FREQTRADE_WS_TOKEN
```

Keep `freqtrade_companion/.env` private. It is ignored by git.

## 2. Start the observer

Docker Desktop / Docker Engine with Compose is required.

```bash
docker compose pull
docker compose up -d
```

Follow logs:

```bash
docker compose logs -f freqtrade
```

The API is reachable only from the local host at:

```text
http://127.0.0.1:8080/api/v1
```

The bot runs the bundled static USD-M universe:

```text
BTC/USDT:USDT
ETH/USDT:USDT
SOL/USDT:USDT
BNB/USDT:USDT
XRP/USDT:USDT
DOGE/USDT:USDT
```

The configuration is futures + isolated margin, but because this is dry-run and the strategy vetoes entries, this stage does not create exchange positions.

## 3. Connect Raeved

Copy the same API username/password into the root Raeved `.env`:

```text
FREQTRADE_OBSERVATION_ENABLED=true
FREQTRADE_API_BASE=http://127.0.0.1:8080/api/v1
FREQTRADE_USERNAME=raeved-observer
FREQTRADE_PASSWORD=<same password from freqtrade_companion/.env>
FREQTRADE_TIMEFRAME=5m
FREQTRADE_POLL_SECONDS=15
FREQTRADE_POLL_CONCURRENCY=4
FREQTRADE_MIN_STOP_ATR_MULTIPLE=1.0
FREQTRADE_CONFLICT_GATE_ENABLED=false
```

Restart Raeved after changing these values.

Keep `FREQTRADE_CONFLICT_GATE_ENABLED=false` initially. In this mode Freqtrade is a second opinion and research source only; an opposite assessment is recorded but does not veto a Raeved paper/shadow trade.

## 4. Verify the connection

Raeved health should report:

```text
freqtrade_observation_configured: true
```

Inspect the read-only observer payload:

```text
GET http://127.0.0.1:8000/api/freqtrade
```

The payload includes:

- sanitized Freqtrade runtime/config state;
- last observation error/time;
- active `enter_long` / `enter_short` opportunities;
- technical strength;
- Raeved position-overlap classification;
- `eligible_external` for Freqtrade-only opportunities.

You can also test Freqtrade directly:

```bash
curl http://127.0.0.1:8080/api/v1/ping
```

Authenticated example:

```bash
curl -u "$FREQTRADE_USERNAME:$FREQTRADE_PASSWORD" \
  http://127.0.0.1:8080/api/v1/whitelist
```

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

If ATR indicates the Raeved stop is too tight, the observer can propose a wider SL. That proposal is stored/logged only in this phase.

### Freqtrade originates

```text
Freqtrade enter_long / enter_short
    ↓
Raeved overlap check
    ↓
no equivalent Raeved position
    → eligible_external=true

same-side Raeved position
    → coordinate, do not blindly double

opposite/mixed Raeved exposure
    → conflict
```

No Threads signal is required for a Freqtrade-originated opportunity.

## Do not promote yet

Do **not** change this in the current phase:

```text
RAEVED_FREQTRADE_OBSERVATION_ONLY=true
```

The next planned phase is Freqtrade **dry-run execution**, with durable execution intents, reconciliation/idempotency, actual-fill plan freezing, and risk-to-stop sizing. Only that phase should deliberately allow Freqtrade's dry-run engine to open simulated positions.
