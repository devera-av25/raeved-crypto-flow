# Raeved Freqtrade Companion

Freqtrade is the technical-analysis and simulated external-execution engine underneath Raeved. Raeved remains the primary dashboard and decision surface at `http://127.0.0.1:8000`.

The recommended setup is **native Freqtrade on macOS/Linux**. Docker Compose remains only an optional fallback.

## Safety model

There are two distinct Freqtrade modes.

### Observation mode

Use `user_data/config.observer.json` with:

- `dry_run=true`
- `force_entry_enable=false`
- API bound to `127.0.0.1`
- `RAEVED_FREQTRADE_OBSERVATION_ONLY=true`

Freqtrade analyzes candles and exposes technical opportunities, but cannot open positions.

### Raeved-controlled dry-run mode

Use `user_data/config.dryrun.json` with:

- `dry_run=true`
- Binance USD-M futures
- isolated margin
- `force_entry_enable=true`
- API bound to `127.0.0.1`

The strategy still rejects ordinary Freqtrade strategy entries. It accepts an entry only when all of these are true:

- `RAEVED_FREQTRADE_OBSERVATION_ONLY=false`
- `RAEVED_FREQTRADE_EXECUTION_MODE=dryrun`
- Freqtrade itself reports `dry_run=true`
- `force_entry_enable=true`
- the entry tag starts with `raeved-intent:`

Raeved also re-checks `/show_config` immediately before every force-enter or force-exit. It refuses mutation if the running Freqtrade instance is not Binance futures, isolated margin, and dry-run.

No Binance API key or secret is used by these bundled dry-run configs.

## Native installation layout

A typical layout is:

```text
~/personal-workspace/
├── raeved-crypto-flow/
└── freqtrade/
```

Copy the current companion strategy and the mode you want into the native Freqtrade checkout:

```bash
cd ~/personal-workspace/raeved-crypto-flow
cp freqtrade_companion/user_data/strategies/RaevedTechnicalObserver.py \
  ~/personal-workspace/freqtrade/user_data/strategies/
cp freqtrade_companion/user_data/config.observer.json \
  ~/personal-workspace/freqtrade/user_data/
cp freqtrade_companion/user_data/config.dryrun.json \
  ~/personal-workspace/freqtrade/user_data/
```

## API credentials

Keep API credentials in the Freqtrade process environment rather than committing them into JSON:

```bash
export FREQTRADE__API_SERVER__USERNAME='raeved-observer'
export FREQTRADE__API_SERVER__PASSWORD='<private-password>'
export FREQTRADE__API_SERVER__JWT_SECRET_KEY='<private-random-secret>'
export FREQTRADE__API_SERVER__WS_TOKEN='<private-random-secret>'
```

The Raeved root `.env` must use the same API username/password:

```text
FREQTRADE_OBSERVATION_ENABLED=true
FREQTRADE_API_BASE=http://127.0.0.1:8080/api/v1
FREQTRADE_USERNAME=raeved-observer
FREQTRADE_PASSWORD=<same-password>
```

## Start observation mode

```bash
cd ~/personal-workspace/freqtrade
source .venv/bin/activate
export RAEVED_FREQTRADE_OBSERVATION_ONLY=true
export RAEVED_FREQTRADE_EXECUTION_MODE=observe
freqtrade trade \
  --config user_data/config.observer.json \
  --strategy RaevedTechnicalObserver
```

## Start Raeved-controlled dry-run mode

Stop the observation process first. Then:

```bash
cd ~/personal-workspace/freqtrade
source .venv/bin/activate
export RAEVED_FREQTRADE_OBSERVATION_ONLY=false
export RAEVED_FREQTRADE_EXECUTION_MODE=dryrun
freqtrade trade \
  --config user_data/config.dryrun.json \
  --strategy RaevedTechnicalObserver
```

In the Raeved root `.env`, deliberately enable the executor:

```text
FREQTRADE_DRYRUN_EXECUTION_ENABLED=true
FREQTRADE_DRYRUN_AUTO_AUTHORIZE=true
FREQTRADE_DRYRUN_MIN_STRENGTH=80
FREQTRADE_DRYRUN_RISK_BUDGET_USDT=10
FREQTRADE_DRYRUN_MAX_STAKE_USDT=100
FREQTRADE_DRYRUN_LEVERAGE=1
FREQTRADE_DRYRUN_STOP_ATR_MULTIPLE=1.0
FREQTRADE_DRYRUN_TAKE_PROFIT_RR=2.0
FREQTRADE_DRYRUN_RETRY_DELAY_SECONDS=30
FREQTRADE_DRYRUN_MAX_SUBMIT_ATTEMPTS=2
FREQTRADE_DRYRUN_INTENT_MAX_AGE_SECONDS=300
FREQTRADE_DRYRUN_MAX_CONCURRENT_TRADES=3
```

Restart Raeved after changing the root `.env`.

## What Raeved controls

For Freqtrade-originated opportunities, Raeved requires a verified empty Freqtrade pair ledger, fresh intent, minimum technical strength, and usable ATR before auto-authorization. It sizes stake from a fixed USDT risk budget and a maximum stake cap.

For Raeved-originated social opportunities, the normal Raeved source/market/risk policy and paper execution still run first. Successful capital-gated paper authorization is mirrored into the external dry-run intent journal.

Every submitted entry uses a unique `raeved-intent:<uuid>` tag. If a POST response is ambiguous, Raeved reconciles `/status` by that tag before any retry, preventing blind duplicate submission.

Actual Freqtrade fill price re-anchors the stop and target geometry before Raeved monitors the simulated position. Final TP or SL causes a full Freqtrade dry-run force-exit.

## Dashboard

Use Raeved as the primary UI:

```text
http://127.0.0.1:8000
```

The Futures tab contains the **Freqtrade dry-run execution** panel with runtime readiness, simulated open positions, P&L, risk/stake values, Raeved SL/TP geometry, and recent execution intents.

Freqtrade's `127.0.0.1:8080` API remains an implementation/backend surface rather than the normal user interface.

## Docker fallback

`docker-compose.yml` is retained only as an optional observer-mode fallback. Native Freqtrade is preferred when Docker overhead is undesirable.
