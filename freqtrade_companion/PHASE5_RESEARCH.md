# Phase 5: Freqtrade-originated research cohort

Phase 5 lets Freqtrade create independent technical opportunities without any Threads/social signal. Raeved remains the risk and execution authority: Freqtrade exposes the analyzed signal, Raeved validates capacity/freshness/strength/ATR, and only Raeved can submit a trusted dry-run force-enter.

## Signal classes

`RaevedTechnicalObserver` exposes two 5-minute research classes:

- `breakout`: 20-candle breakout with technical strength >= 80, directional EMA/MACD/RSI alignment, and above-average volume.
- `trend_continuation`: established EMA/MACD trend with strength >= 80, positive/negative EMA20 slope, controlled RSI, >= 0.75x average volume, and price no more than 0.75 ATR away from EMA20.

The strategy still rejects its own normal Freqtrade entries. Only `raeved-intent:<uuid>` force-enter requests are accepted in explicit Raeved dry-run mode.

## Research universe and capacity

The dry-run config analyzes 24 liquid Binance USD-M perpetuals and allows 20 simultaneous Freqtrade positions.

Raeved defaults to:

```text
FREQTRADE_DRYRUN_MAX_CONCURRENT_TRADES=20
FREQTRADE_DRYRUN_RESERVED_FREQTRADE_SLOTS=10
```

The reservation means Raeved-social mirroring may consume at most 10 open Freqtrade slots. Freqtrade-origin opportunities can use any remaining capacity up to the total 20, so the social cohort cannot starve the FT-origin research cohort.

## Technical snapshot

Every authorized Freqtrade-origin execution persists the entry-time research snapshot, including:

- signal class
- technical strength
- EMA20 / EMA50
- EMA20 slope
- RSI
- MACD / signal
- ATR / ATR percent
- price distance from EMA20 in ATR units
- volume / 20-period volume mean / volume ratio
- breakout high / low
- planned entry, ATR stop, target and R:R

The actual Freqtrade fill then re-anchors the planned stop/target geometry.

## Outcome scoring

Closed tracked executions record:

- close price
- P&L when Freqtrade exposes it
- holding time
- exit reason
- realized R-multiple

Realized R is directional price P&L divided by the original fill-to-stop risk distance. This makes outcomes comparable across pairs and position sizes.

The Raeved dashboard aggregates Freqtrade-origin outcomes by:

- signal class
- technical-strength bucket
- side
- origin

The primary research statistics are closed/scored sample size, win rate, expectancy in R, average winner/loser R and profit factor in R.

## Native rollout

Pull Raeved first:

```bash
cd ~/personal-workspace/raeved-crypto-flow
git checkout feat/paper-trading-mvp
git pull
```

Preserve the API credentials in your local native Freqtrade config. Copy only the updated strategy directly:

```bash
cp freqtrade_companion/user_data/strategies/RaevedTechnicalObserver.py \
  ~/personal-workspace/freqtrade/user_data/strategies/
```

Then update the local `config.dryrun.json` from the checked-in Phase-5 config while preserving the four local API credential fields (`username`, `password`, `jwt_secret_key`, `ws_token`).

The Raeved root `.env` should contain:

```text
FREQTRADE_OBSERVATION_ENABLED=true
FREQTRADE_DRYRUN_EXECUTION_ENABLED=true
FREQTRADE_DRYRUN_AUTO_AUTHORIZE=true
FREQTRADE_DRYRUN_MIN_STRENGTH=80
FREQTRADE_DRYRUN_MAX_CONCURRENT_TRADES=20
FREQTRADE_DRYRUN_RESERVED_FREQTRADE_SLOTS=10
```

Restart both Freqtrade and Raeved after the strategy/config rollout.

## Research interpretation

Twenty concurrent trades is capacity, not a sufficient sample. Do not infer a winning formula from a handful of outcomes. Use closed/scored samples and compare expectancy/profit factor as well as win rate. Signal-class and strength-bucket results should remain exploratory until each cohort has accumulated a meaningful number of independent closed trades.
