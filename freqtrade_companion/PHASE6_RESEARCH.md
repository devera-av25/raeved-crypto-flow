# Phase 6 — Freqtrade backtest + prospective V2 validation

Phase 6 stays strictly inside the Freqtrade-origin technical research cohort.
It does not change Raeved social-signal scoring and it does not grant any live
exchange authority.

## Goals

1. Keep the Phase-5/V1 5m strategy running unchanged as the forward baseline.
2. Prospectively score one frozen V2 candidate on unseen market data.
3. Record completed 15m and 1h Freqtrade context beside every 5m opportunity.
4. Backtest V1/V2 across substantially longer historical windows.
5. Compare independent-signal research behavior with executable one-trade-per-pair behavior.

## Frozen prospective V2

Research version: `v2-short-tc-rsi44-ema058`

The rule is intentionally code-versioned, not runtime-tunable:

- side: `SHORT`
- 5m signal class: `trend_continuation`
- technical strength: `>= 80`
- RSI14: `44 <= RSI <= 48`
- absolute distance from EMA20: `<= 0.58 ATR14`
- frozen research stop: `1 ATR`
- frozen research target: `2R`

The 24-pair controlled universe is the same intended Phase-5 universe. A V2
match is stored in `freqtrade_v2_research` even if the corresponding V1 signal
is later represented as a native dry-run trade or as duplicate shadow research.
V2 itself never calls `/forceenter` or `/forceexit` and never transitions a V1
intent state.

## Multi-timeframe context

`RaevedTechnicalObserver` still generates entries from 5m candles only. Its V1
entry formula has not changed.

Freqtrade informative frames now add completed 15m and 1h context to the 5m
analyzed dataframe:

- EMA20 / EMA50
- EMA20 slope
- RSI14
- MACD / signal
- ATR14 / ATR%
- volume ratio
- price distance from EMA20 in ATR
- a simple context side (`LONG`, `SHORT`, `NONE`)

Freqtrade's informative merge is used so higher-timeframe values are aligned to
the 5m dataframe without using a higher-timeframe candle before it is complete.
The frozen live V2 rule does **not** require 15m/1h alignment yet. Those fields
are collected prospectively so later rules can be evaluated without retroactive
feature reconstruction.

## Historical backtest variants

`RaevedTechnicalBacktest.py` exposes:

- `RaevedTechnicalBacktestV1` — unchanged 5m breakout + trend-continuation entries.
- `RaevedTechnicalBacktestV2` — frozen V2 filter.
- `RaevedTechnicalBacktestV2M15` — exploratory V2 + bearish 15m context.
- `RaevedTechnicalBacktestV2M15H1` — exploratory V2 + bearish 15m and 1h context.

The backtest adapter replaces the observer's placeholder native ROI/stop values
with the Phase-5 research geometry: entry-time ATR is frozen, stop is 1 ATR, and
target is 2R. Leverage is fixed at 1x for R-comparability.

Backtest fills are still historical simulations. Raeved's live dry-run path
submits `/forceenter` shortly after a completed analyzed signal while Freqtrade's
backtest engine has its own candle/fill assumptions. The runner requests the
analyzed signal close as custom entry price and uses 1m timeframe detail, but the
result should be treated as a historical robustness test rather than a byte-for-byte
replay of live fills.

## Running locally

The native runner assumes the existing Freqtrade checkout at
`~/personal-workspace/freqtrade` unless `FREQTRADE_HOME` is set.

Example six-month-ish run:

```bash
cd ~/personal-workspace/raeved-crypto-flow
bash freqtrade_companion/run_backtest_native.sh 20260301-20260829 both
```

The runner downloads Binance USD-M `1m`, `5m`, `15m`, and `1h` candles first.

`research` mode enables position stacking and a very high open-trade ceiling.
This is intentional: it approximates the independent signal population produced
by V1 native + duplicate-shadow research and prevents one open pair from censoring
later technical signals.

`execution` mode runs only V1 with normal same-pair Freqtrade semantics and
`max_open_trades=20`. This is the better approximation of what one executable
Freqtrade bot can actually represent.

Examples:

```bash
# Data only
bash freqtrade_companion/run_backtest_native.sh 20260301-20260829 download

# Independent-signal V1/V2 comparison
bash freqtrade_companion/run_backtest_native.sh 20260301-20260829 research

# Executable V1 constraints only
bash freqtrade_companion/run_backtest_native.sh 20260301-20260829 execution
```

## Validation discipline

Do not select a rule from one giant optimized historical period and report the
same period as validation. Prefer chronological discovery / validation / holdout
or walk-forward windows. For example, use older months to discover, the next
months to narrow candidates, and the newest untouched period as holdout.

The prospective V2 cohort remains the strongest final check because those market
observations were genuinely unseen when the rule was frozen.

Suggested prospective checkpoints:

- 30 scored V2 outcomes: integrity check only.
- 50: exploratory review.
- 100: serious prospective validation.
- 150–200 across several days/regimes: promotion decision territory.

A candidate should not be promoted merely because its cumulative expectancy is
positive. Require reasonable sample breadth across pairs/time, positive expectancy
and profit factor, and no dependence on one tiny market interval.

## Strategy audit before trusting historical results

Run Freqtrade's `lookahead-analysis` and `recursive-analysis` against the Phase-6
backtest strategies before treating large historical results as evidence. These
are separate from the main runner because they are diagnostic tools with their
own execution assumptions. Keep the final holdout period untouched until the
strategy definitions are frozen.
