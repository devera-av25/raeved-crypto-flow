# Raeved Freqtrade Companion

Freqtrade is the technical-analysis and simulated external-execution engine underneath Raeved. Raeved remains the primary dashboard and decision surface at `http://127.0.0.1:8000`.

The recommended setup is **native Freqtrade on macOS/Linux**. Docker Compose remains only an optional fallback.

## One physical database

Raeved and Freqtrade now use the same SQLite file, normally:

```text
~/personal-workspace/raeved-crypto-flow/data/raeved-futures.db
```

The file contains two independently owned table namespaces:

```text
raeved-futures.db
├── Raeved tables
│   ├── posts / signals / signal_decisions
│   ├── paper_trades
│   ├── paper_exit_events / paper_funding_events
│   ├── external_execution_intents / external_execution_events
│   └── freqtrade_dryrun_executions
└── Freqtrade tables
    ├── trades
    ├── orders
    ├── pairlocks
    ├── KeyValueStore
    └── other Freqtrade persistence tables
```

Raeved never writes directly into Freqtrade's `trades` or `orders` tables. Freqtrade never writes into Raeved's intent or paper-trading tables.

Older Raeved databases used the generic name `trades` for Raeved paper fills. Raeved now migrates that legacy table to `paper_trades` only when its columns prove it is the old Raeved schema. A Freqtrade-shaped `trades` table is left untouched.

Both bundled Freqtrade configs deliberately contain:

```json
"db_url": "sqlite:///"
```

Freqtrade rejects that placeholder. This is intentional: starting the bundled config without the Raeved launcher must fail instead of silently creating another `tradesv3.dryrun.sqlite` database.

## One-time migration from the old standalone Freqtrade DB

If you already have `~/personal-workspace/freqtrade/tradesv3.dryrun.sqlite`, preserve its trades by merging it once into Raeved's database.

**Stop both Raeved and Freqtrade first.** Then, from the Raeved repo:

```bash
cd ~/personal-workspace/raeved-crypto-flow
python3 freqtrade_companion/unify_database.py \
  --migrate-source ~/personal-workspace/freqtrade/tradesv3.dryrun.sqlite
```

The migration utility:

- resolves the same `DATABASE_PATH` Raeved uses (including the root `.env` when present)
- backs up both source and target databases
- renames only a legacy Raeved `trades` table to `paper_trades`
- copies the standalone Freqtrade tables, rows, indexes, and triggers into Raeved's database
- verifies the Freqtrade trade count after the copy
- never deletes the old source database

Keep the old `tradesv3.dryrun.sqlite` as a backup until the shared setup is verified. It is no longer used by the launcher.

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

Copy the current companion strategy and configs into the native Freqtrade checkout:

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

You may keep API credentials in the local Freqtrade JSON files or in the Freqtrade process environment. Never commit real credentials to Raeved.

When using environment values:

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

## Start Freqtrade natively

Use the Raeved launcher instead of calling `freqtrade trade` directly. It resolves Raeved's database path, prepares the legacy paper-table migration if necessary, sets the shared `FREQTRADE__DB_URL`, and applies the strategy safety mode.

Observation mode:

```bash
cd ~/personal-workspace/raeved-crypto-flow
bash freqtrade_companion/run_native.sh observe
```

Raeved-controlled dry-run mode:

```bash
cd ~/personal-workspace/raeved-crypto-flow
bash freqtrade_companion/run_native.sh dryrun
```

The launcher assumes the native Freqtrade checkout is `~/personal-workspace/freqtrade`. If yours is elsewhere:

```bash
FREQTRADE_HOME=/path/to/freqtrade bash freqtrade_companion/run_native.sh dryrun
```

In the Raeved root `.env`, deliberately enable the executor for dry-run mode:

```text
FREQTRADE_OBSERVATION_ENABLED=true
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
