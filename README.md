# Raeved Crypto Flow

AI-assisted **crypto futures** social-signal research, decision, and paper-trading platform with optional read-only Freqtrade technical cross-validation.

## Current scope

Raeved is deliberately **Binance USD-M Futures research/paper only**. It consumes public Threads posts and public Binance futures market data, extracts and grounds directional trade information, measures what futures prices do after signals, and simulates signal-isolated LONG/SHORT positions with virtual USDT.

The repository now also contains a companion Freqtrade observer. When enabled, Raeved can:

- ask a running Freqtrade strategy for a technical second opinion on a Raeved Entry/TP/SL plan;
- classify the answer as `confirm`, `neutral`, `conflict`, `adjust`, or `unavailable`;
- record an ATR-based wider-stop proposal when the Raeved stop appears technically too tight;
- observe independent Freqtrade `enter_long` / `enter_short` opportunities;
- preserve the rule that a Freqtrade opportunity remains eligible when Raeved has no equivalent open position.

There is still:

- no authenticated Binance trading client in Raeved;
- no live-order path;
- no Freqtrade order-submission method in Raeved;
- no automatic application of Freqtrade Entry/SL proposals;
- no automatic use of source-advertised leverage.

## Research and decision pipeline

1. Poll selected public Threads profiles through `tamnd/threads-cli` or the official Threads API.
2. Keep newly discovered posts inside `THREADS_MAX_POST_AGE_SECONDS`, sort by timestamp, and deduplicate by Threads post ID.
3. Send candidate posts to DeepSeek for structured futures-signal interpretation.
4. Optionally extract explicit visible trade facts from attached images with Gemini. Image-derived evidence remains research-only unless explicitly enabled for paper execution.
5. Ground AI-returned assets and plan facts against source evidence.
6. Normalize source tickers into canonical `<ASSET>USDT` symbols and apply only explicit operator-reviewed contract aliases.
7. Classify fresh/current opportunities separately from lifecycle updates, historical results, questions, and promotional content.
8. Resolve candidate assets against **Binance USD-M Futures**, never Binance Spot.
9. Capture source-time/reference prices and public mark-price history.
10. Build a source reference plan and a current adaptive Raeved Entry/TP/SL plan.
11. Compute independent source quality and market viability rather than blending them into one opaque score.
12. Record RSI(14), MACD(12,26,9), 1h trend, and 4h trend as Raeved research context.
13. Freeze a final execution plan at the expected paper fill and require minimum weighted reward:risk.
14. If the Freqtrade observer is configured, obtain and record a technical assessment of the plan.
15. Pass approved decisions through `ExecutionPolicy -> ExecutionIntent -> ExecutionRouter`.
16. Route the intent to the configured paper or shadow adapter.
17. Independently observe Freqtrade-originated technical opportunities and classify their overlap with Raeved positions.
18. Record signal outcomes, execution decisions, portfolio state, funding, exits, and analytics in SQLite.

## Execution-domain boundary

Raeved's final execution path is separated from signal interpretation:

```text
Threads / source evidence
        ↓
DeepSeek + deterministic grounding
        ↓
source quality + Binance market viability
        ↓
adaptive Raeved plan
        ↓
frozen fill-anchored execution plan
        ↓
optional Freqtrade technical assessment
        ↓
ExecutionPolicy
        ↓
ExecutionIntent
        ↓
ExecutionRouter
   ┌────┴─────┐
   ↓          ↓
 paper      shadow
```

`ExecutionIntent` supports `origin=raeved|freqtrade` so a future Freqtrade dry-run executor can use the same coordination/risk layer without making Threads/social evidence mandatory.

## Read-only Freqtrade cross-validation

The current Freqtrade phase is deliberately observational.

Raeved's client exposes only read operations for:

- health/config state;
- current whitelist;
- analyzed `pair_candles` data.

There is **no** `/forceenter`, `/forceexit`, or other order method in the Raeved Freqtrade client.

### Raeved-originated plan

```text
Raeved LONG/SHORT plan
        ↓
Freqtrade analyzed candle
        ↓
active enter_long / enter_short
+ EMA / MACD / RSI / ATR context
        ↓
confirm / neutral / conflict / adjust / unavailable
```

Default behavior is observation only:

```text
FREQTRADE_CONFLICT_GATE_ENABLED=false
```

With this default, even a `conflict` is recorded but does not veto the Raeved paper/shadow entry. If explicitly enabled, only a direct `conflict` can veto; `neutral` and `unavailable` never become artificial negative evidence.

An `adjust` result may include a proposed Entry or SL. In this phase that geometry is **not automatically applied**. This preserves the original Raeved plan so the proposal can be evaluated before technical adjustment receives execution authority.

### Freqtrade-originated opportunity

The observer continuously reads active Freqtrade strategy entries and applies Raeved's position-overlap rule:

```text
Freqtrade opportunity + no Raeved position for contract + side
→ eligible_external=true

Freqtrade opportunity + equivalent Raeved same-side position
→ coordinate; do not blindly double exposure

Freqtrade opportunity + opposing Raeved position
→ explicit conflict/reversal state

Freqtrade opportunity + mixed Raeved LONG/SHORT research exposure
→ conflict state
```

**No Threads signal is required for a Freqtrade-originated opportunity.** Absence of an equivalent Raeved position is not a veto.

Read current observer state at:

```text
GET /api/freqtrade
```

`/health` also reports observer configuration, errors, active technical-opportunity count, and independently eligible count.

## Bundled Freqtrade companion

A reproducible observer lives under:

```text
freqtrade_companion/
```

It includes:

- `docker-compose.yml` using `freqtradeorg/freqtrade:stable`;
- a Binance USD-M isolated-futures dry-run config;
- `RaevedTechnicalObserver.py`;
- localhost-only port mapping `127.0.0.1:8080:8080`;
- environment-provided REST credentials;
- `force_entry_enable=false`;
- `RAEVED_FREQTRADE_OBSERVATION_ONLY=true`.

The strategy emits normal Freqtrade `enter_long` / `enter_short` signals plus technical columns, but its `confirm_trade_entry()` rejects all orders by default. This gives two safeguards in the current phase: Freqtrade is dry-run **and** strategy entries are vetoed.

See `freqtrade_companion/README.md` for setup.

## Binance USD-M Futures market data

The Raeved market layer intentionally uses public/read-only futures endpoints:

```text
REST:      https://fapi.binance.com
WebSocket: wss://fstream.binance.com/ws
```

Dynamic contract discovery uses:

```text
/fapi/v1/premiumIndex?symbol=<ASSET>USDT
```

Configured `MARKET_SYMBOLS` are only always-on feeds. AI-grounded USD-M contracts can be discovered dynamically.

Historical source-time references prefer the closest aggregate trade at or before the Threads timestamp, with the containing one-minute mark-price open as a conservative no-lookahead fallback.

Recent mark-price klines are also used for path reconstruction, adaptive planning, and indicator research.

## Signal-isolated paper account

`open_lots` is the authoritative paper-account state.

Every executed social signal remains its own trade with its own:

- side;
- fill;
- remaining quantity;
- source attribution;
- immutable execution plan;
- TP progression;
- stop;
- approximate liquidation level.

Multiple same-direction trades may coexist, and **LONG and SHORT research lots for the same symbol may coexist simultaneously**. Net `positions` and `avg_costs` are reporting summaries only; risk, P&L, margin, and exits are calculated from the independent lots.

This is intentional. The paper engine measures signal/source alpha independently even when a future executable Freqtrade portfolio cannot represent every simultaneous signal independently.

### Margin and leverage

Virtual account equity is:

```text
wallet cash + unrealized futures P&L
```

`MAX_POSITION_PCT` limits margin allocation per signal and `MAX_ASSET_EXPOSURE_PCT` limits gross per-contract margin exposure. Opposite research lots do not net away their risk capacity.

Source leverage such as `25x` or `50x` is metadata only. Raeved uses locally configured `PAPER_LEVERAGE`.

Default:

```text
PAPER_LEVERAGE=1
```

### Fees, slippage, funding, and liquidation

Paper fills apply configurable fees and slippage.

Published Binance funding settlements are applied once per eligible open lot. Positive funding charges LONG lots and credits SHORT lots; negative funding does the inverse.

Raeved records a **simplified isolated-margin liquidation approximation** using a configurable maintenance-margin rate. It is intentionally not represented as Binance's exact bracketed liquidation calculation.

## TP/SL management

Each paper lot owns its own frozen execution plan.

- Stop loss closes only that lot's remainder.
- Liquidation approximation closes only that lot's remainder.
- Multiple targets scale out equally.
- The final target closes the remaining quantity.
- Stop/liquidation fills may gap through the trigger and are modeled conservatively.

## Freshness and explicit-entry watching

Two related windows are used:

```text
THREADS_MAX_POST_AGE_SECONDS=3600
ENTRY_WATCH_SECONDS=14400
```

`THREADS_MAX_POST_AGE_SECONDS` is the normal ingestion and market-now freshness window.

An explicit source entry/zone may remain watchable longer so Raeved can observe a genuine retest. After the normal post window expires, the candidate remains eligible only while:

- it is still inside `ENTRY_WATCH_SECONDS`;
- the source stop has not already been touched;
- a source target has not already been hit;
- current price is actually inside the authored entry zone.

The dashboard/research enrichment uses the same explicit-entry-watch semantics as the live candidate evaluator.

## Source and market scoring

Raeved deliberately separates:

```text
SOURCE QUALITY
How confidently and explicitly did Raeved understand the source?

MARKET VIABILITY (Market-V)
Is the opportunity still executable under current Binance conditions?
```

Raeved technical indicators are stored as context rather than hard gates. Freqtrade technical evidence is also kept as an independent dimension rather than being naively averaged with social/source score.

## Outcome and latency analytics

Each supported signal can be measured even when it never becomes a paper trade.

Standard reaction windows:

```text
+30s
+1m
+5m
+15m
+30m
```

Returns are stored raw and direction-adjusted.

Latency metadata includes:

```text
post timestamp -> detection
detection / AI start -> AI completion
post timestamp -> price ready
source timestamp -> source-time reference
```

`signal_decisions` records source evidence, market features, indicator context, gate results, and—when enabled—the Freqtrade technical assessment.

## Shadow mode

`EXECUTION_MODE=shadow` runs the same final decision and frozen-plan construction but opens no paper lot.

A shadow lifecycle records:

- frozen entry;
- targets;
- stop;
- planned weighted R:R;
- first target time;
- all-target completion;
- stop resolution.

The execution-router architecture is designed so paper, shadow, and later Freqtrade dry-run execution can remain separate analytical tracks.

## Restart recovery and risk controls

The complete paper-account state is persisted and restored on startup, including:

- cash;
- leverage;
- independent open lots;
- realized P&L;
- funding P&L;
- already-applied funding settlements.

Trade fills, batches of exits, and funding updates are persisted atomically with the resulting account snapshot. If persistence fails after an in-memory mutation, the in-memory portfolio is restored.

A daily-loss circuit breaker blocks new **capital-bearing paper entries** once current equity reaches the configured daily drawdown threshold. Shadow research is intentionally not blocked by account drawdown.

Candidate restart reconstruction is not implemented yet: open paper positions survive restart, but unfilled active entry-watch candidates do not.

## Image evidence

When configured, Gemini may extract explicit visible facts from public Threads images:

- visible text;
- assets;
- direction;
- entries;
- targets;
- stop loss;
- extraction confidence.

Downloaded image bytes are hashed for evidence tracking. Image evidence is treated as untrusted extracted data, not instructions.

Defaults:

```text
IMAGE_ANALYSIS_ENABLED=false
IMAGE_EXECUTION_ENABLED=false
```

## Configuration

Validated Raeved hot settings include the source/viability thresholds, Threads controls, aliases, paper allocation, fees/slippage/leverage, execution mode, and analytics cadence.

Freqtrade observer settings are currently **restart-required** so credentials and network topology cannot be silently changed through the research dashboard.

Root `.env` example:

```text
FREQTRADE_OBSERVATION_ENABLED=false
FREQTRADE_API_BASE=http://127.0.0.1:8080/api/v1
FREQTRADE_USERNAME=
FREQTRADE_PASSWORD=
FREQTRADE_TIMEFRAME=5m
FREQTRADE_POLL_SECONDS=15
FREQTRADE_POLL_CONCURRENCY=4
FREQTRADE_MIN_STOP_ATR_MULTIPLE=1.0
FREQTRADE_CONFLICT_GATE_ENABLED=false
```

Do **not** commit `.env`.

## Local Raeved setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Endpoints:

- `/` — research terminal
- `/health` — runtime/capability health
- `/api/state` — current market, paper, and observer state
- `/api/analytics` — research analytics
- `/api/settings` — runtime settings and implementation/limitation metadata
- `/api/freqtrade` — read-only Freqtrade observer state and technical opportunities

## Tests and CI

Run locally:

```bash
pytest -q
```

GitHub Actions runs the complete pytest suite on pushes and pull requests using Python 3.12.

Coverage includes signal interpretation/grounding, Threads normalization, futures market behavior, indicators, viability, execution-plan geometry, independent paper lots, exits, funding, analytics, execution policy/router, Freqtrade pair mapping, technical assessment, independent Freqtrade opportunity semantics, and companion safety defaults.

## Current safeguards

- No live executor exists.
- Raeved's Binance access is public/read-only market data.
- Raeved's Freqtrade client exposes no order method.
- The companion Freqtrade config is `dry_run=true`.
- The companion strategy rejects entries by default through `RAEVED_FREQTRADE_OBSERVATION_ONLY=true`.
- Freqtrade REST is published to localhost only by the bundled Compose file.
- `force_entry_enable=false` in the companion config.
- Freqtrade credentials are environment-only; no credentials are committed.
- Freqtrade `adjust` proposals are not auto-applied.
- Freqtrade conflict gating is disabled by default.
- The AI does not choose Raeved position size or local leverage.
- Source-advertised leverage is never copied automatically.
- Source quality and market viability are independent gates.
- Final execution plans require minimum weighted R:R.
- Image-derived execution is disabled by default.
- Daily-loss circuit breaker blocks new paper capital after the threshold is reached.
- Paper state mutations are transactionally persisted with account state.
- Unknown futures contracts are verified before use.
- A Freqtrade-originated opportunity does not require an equivalent Raeved position or social signal.

## Known limitations / next integration work

- `ExecutionIntent` does not yet have its own durable intent/event journal. External execution requires persisted idempotency and reconciliation states.
- Active unfilled Raeved candidates are not reconstructed after restart.
- Freqtrade-only opportunities are currently current-state observations, not a durable historical opportunity journal.
- The paper liquidation model is deliberately approximate rather than Binance bracket-exact.
- Paper funding accounting is research-oriented and should not be treated as exchange-ledger truth.
- Freqtrade Entry/SL adjustment is proposal-only; no automatic geometry rewrite or risk-to-stop resize occurs yet.
- Freqtrade dry-run execution and actual-fill re-anchoring are not enabled yet.
- No live or authenticated exchange execution should be enabled until dry-run/shadow evidence and operational safety gates justify it.

## Planned Freqtrade progression

```text
1. Raeved execution intent/router foundation                done
2. Freqtrade read-only technical assessment                 done
3. Independent Freqtrade opportunity observation            done
4. Observation-only companion strategy/service              done
5. Durable external intent/opportunity journal               next
6. Freqtrade dry-run execution + reconciliation
7. actual-fill plan re-anchoring
8. bounded Entry/SL adjustment + risk-to-stop resizing
9. only then consider tightly limited live execution
```

Both systems remain valid opportunity generators:

- Raeved-originated opportunity → Freqtrade provides a technical second opinion and can propose bounded Entry/SL improvements for later evaluation.
- Freqtrade-originated opportunity → absence of an equivalent Raeved position remains neutral/eligible; Raeved social evidence is additional context, not a mandatory approval stamp.
