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
FREQTRADE_SHADOW_DUPLICATE_RESEARCH_ENABLED=true
```

The reservation means Raeved-social mirroring may consume at most 10 open Freqtrade slots. Freqtrade-origin opportunities can use any remaining capacity up to the total 20, so the social cohort cannot starve the FT-origin research cohort.

Twenty is only the native Freqtrade simultaneous-position limit. A qualifying FT-origin signal which cannot be represented natively because the pair is already open/pending or native research capacity is full is frozen immediately as an independent Raeved shadow observation. Shadow observations never call Freqtrade mutation endpoints, never consume native Freqtrade slots, and are never replayed later after the pair becomes free.

## Technical snapshot

Every authorized or shadowed Freqtrade-origin execution persists the signal-time research snapshot, including:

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

The actual Freqtrade fill then re-anchors the planned stop/target geometry for native executions. Shadow observations keep their signal-time geometry so later duplicate signals remain independently measurable.

## Outcome scoring

Closed tracked executions record:

- close price
- P&L when Freqtrade exposes it
- holding time
- realized R-multiple
- Raeved research exit trigger (`TP` / `SL`) when Raeved initiated the exit
- Freqtrade venue exit reason separately (for example `force_exit`)
- research scoring eligibility and any integrity-exclusion reason

Realized R is directional price P&L divided by the original fill-to-stop risk distance. This makes outcomes comparable across pairs and position sizes.

### Research-integrity guards

Native exit provenance is deliberately split. `research_exit_trigger` records why Raeved decided to exit while `venue_exit_reason` records what Freqtrade reports for the completed trade. The generic Freqtrade `force_exit` reason must not erase whether Raeved triggered TP or SL.

A native execution is retained in raw history but marked `research_scored=0` when it closes in under five seconds, Raeved has a TP/SL trigger, and the actual close fill does not confirm that trigger level. This catches implausible immediate exits without deleting evidence or rewriting realized P&L.

For pre-provenance historical rows, sub-five-second `force_exit` outcomes with no recoverable TP/SL trigger are conservatively marked unscored during the migration. Their raw R/P&L remains stored.

Shadow scoring also avoids look-ahead bias. Freqtrade candle timestamps are candle-start timestamps, so a candle's high/low is used only if that candle started at or after the shadow trade's actual `opened_at`. If the current candle began before entry, only the currently observed close may be used. If both TP and SL are touched inside one eligible post-entry candle and sequence cannot be resolved, the shadow trade closes as ambiguous and remains unscored.

The Raeved dashboard aggregates Freqtrade-origin outcomes by:

- native vs shadow execution mode
- signal class
- technical-strength bucket
- side
- origin

The primary research statistics are closed/scored sample size, integrity-excluded count, win rate, expectancy in R, average winner/loser R and profit factor in R. Excluded outcomes remain visible but do not affect strategy-quality statistics.

## Native rollout

Pull Raeved first:

```bash
cd ~/personal-workspace/raeved-crypto-flow
git checkout feat/paper-trading-mvp
git pull
```

For a strategy/config rollout, preserve the API credentials in your local native Freqtrade config and copy the updated companion strategy/config as documented in `README.md`.

The Raeved root `.env` should contain:

```text
FREQTRADE_OBSERVATION_ENABLED=true
FREQTRADE_DRYRUN_EXECUTION_ENABLED=true
FREQTRADE_DRYRUN_AUTO_AUTHORIZE=true
FREQTRADE_DRYRUN_MIN_STRENGTH=80
FREQTRADE_DRYRUN_MAX_CONCURRENT_TRADES=20
FREQTRADE_DRYRUN_RESERVED_FREQTRADE_SLOTS=10
FREQTRADE_SHADOW_DUPLICATE_RESEARCH_ENABLED=true
```

The research-integrity patch itself is Raeved-only: after pulling it, restart Raeved. It does not require a Freqtrade restart, strategy copy, config change, or database reset. SQLite columns are added migration-safely to the existing shared database.

## Research interpretation

Twenty concurrent trades is capacity, not a sufficient sample. Do not infer a winning formula from a handful of outcomes. Use closed/scored samples and compare expectancy/profit factor as well as win rate. Signal-class and strength-bucket results should remain exploratory until each cohort has accumulated a meaningful number of independent closed trades.

If the scored count decreases immediately after installing an integrity migration, do not reset the database. That means one or more historical outcomes were preserved but excluded from strategy statistics because their exit provenance could not be trusted sufficiently.