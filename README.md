# Raeved Crypto Flow

AI-assisted **crypto futures** social-signal research, decision, and paper-trading platform.

## Current scope

Raeved is deliberately **Binance USD-M Futures research/paper only**. It consumes public Threads posts and public Binance futures market data, extracts and grounds directional trade information, measures what futures prices do after signals, and simulates signal-isolated LONG/SHORT positions with virtual USDT.

There is currently:

- no authenticated Binance trading client in Raeved;
- no live-order path;
- no Freqtrade adapter yet;
- no automatic use of source-advertised leverage.

The codebase now has an execution-domain boundary so an external executor such as Freqtrade can be added without replacing Raeved's independent research simulator.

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
12. Record RSI(14), MACD(12,26,9), 1h trend, and 4h trend as research context. These indicators are not currently hard execution gates.
13. Freeze a final execution plan at the expected paper fill and require minimum weighted reward:risk.
14. Pass approved decisions through `ExecutionPolicy -> ExecutionIntent -> ExecutionRouter`.
15. Route the intent to the configured paper or shadow adapter.
16. Record signal outcomes, execution decisions, portfolio state, funding, exits, and analytics in SQLite.

## Execution-domain boundary

Raeved's final execution path is now explicitly separated from signal interpretation:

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
ExecutionPolicy
        ↓
ExecutionIntent
        ↓
ExecutionRouter
   ┌────┴─────┐
   ↓          ↓
 paper      shadow
```

`ExecutionIntent` already supports `origin=raeved|freqtrade` so future technical opportunities can enter the same coordination/risk layer without making Raeved social evidence mandatory.

### Future Raeved/Freqtrade coordination rule

The branch now contains an explicit position-overlap policy for the eventual Freqtrade adapter:

```text
Freqtrade opportunity + no Raeved position for the contract
→ external opportunity remains eligible

Freqtrade opportunity + equivalent Raeved same-side position
→ coordinate; do not blindly double exposure

Freqtrade opportunity + opposing Raeved position
→ explicit conflict/reversal policy

Freqtrade opportunity + mixed Raeved LONG/SHORT research exposure
→ conflict state
```

This preserves the agreed principle that **absence of an equivalent Raeved position is not a veto on a Freqtrade-originated technical opportunity**.

## Binance USD-M Futures market data

The market layer intentionally uses public/read-only futures endpoints:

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

This is intentional. The paper engine measures signal/source alpha independently even when a future executable portfolio such as Freqtrade cannot represent every simultaneous signal independently.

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

Raeved also records a **simplified isolated-margin liquidation approximation** using a configurable maintenance-margin rate. It is intentionally not represented as Binance's exact bracketed liquidation calculation.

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

Technical indicators are stored as context but are not yet automatically promoted into hard gates. This lets their value be measured empirically before changing strategy behavior.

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

`signal_decisions` also records source evidence, market features, indicator context, and gate results for later audit/research.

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

The execution-router architecture is intentionally designed so paper, shadow, and a future Freqtrade dry-run adapter can later be observed as separate analytical tracks.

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

When configured, Gemini may extract only explicit visible facts from public Threads images:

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

## Runtime-configurable settings

Validated hot settings include:

- source-score floor;
- market-viability threshold;
- minimum execution R:R;
- Threads watchlist;
- Threads poll interval/concurrency/fetch limit;
- post-age window;
- explicit-entry watch window;
- contract aliases;
- maximum margin allocation per signal;
- maximum gross per-asset margin exposure;
- paper fees/slippage/leverage;
- execution mode (`paper` or `shadow`);
- analytics snapshot interval;
- maximum entry deviation.

Runtime overrides are persisted in SQLite and restored after restart.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Example research configuration:

```text
DATABASE_PATH=./data/raeved-futures.db
DEEPSEEK_API_KEY=...
THREADS_PROVIDER=cli
THREADS_CLI_PATH=/Users/your-user/go/bin/th
THREADS_WATCHLIST=incomes_sharks,gorillacryptox,alexandrosnguyen.real
THREADS_POLL_SECONDS=15
THREADS_POLL_CONCURRENCY=6
THREADS_FETCH_LIMIT=20
THREADS_MAX_POST_AGE_SECONDS=3600
ENTRY_WATCH_SECONDS=14400
MIN_SOURCE_SCORE=50
MIN_SIGNAL_SCORE=75
MIN_EXECUTION_RR=1
PAPER_LEVERAGE=1
PAPER_FEE_RATE=0.001
PAPER_SLIPPAGE_RATE=0.0005
ENTRY_MAX_DEVIATION_PCT=0.03
BINANCE_FUTURES_REST_BASE=https://fapi.binance.com
BINANCE_FUTURES_WS_BASE=wss://fstream.binance.com/ws
```

Do **not** commit `.env`.

Run:

```bash
uvicorn app.main:app --reload
```

Endpoints:

- `/` — research terminal
- `/health` — runtime/capability health
- `/api/state` — current market and paper state
- `/api/analytics` — research analytics
- `/api/settings` — runtime settings and implementation/limitation metadata

## Tests and CI

Run locally:

```bash
pytest -q
```

A GitHub Actions workflow now runs the complete pytest suite on pushes and pull requests using Python 3.12.

Coverage includes signal interpretation/grounding, Threads normalization, futures market behavior, indicators, viability, execution-plan geometry, independent paper lots, exits, fees/slippage/leverage, funding, analytics, the execution policy/router, and Raeved/Freqtrade position-overlap semantics.

## Current safeguards

- No live executor exists.
- Binance access in Raeved is public/read-only market data.
- The AI does not choose Raeved position size or local leverage.
- Source-advertised leverage is never copied automatically.
- Source quality and market viability are independent gates.
- Final execution plans require minimum weighted R:R.
- Image-derived execution is disabled by default.
- Daily-loss circuit breaker blocks new paper capital after the threshold is reached.
- Paper state mutations are transactionally persisted with account state.
- Unknown futures contracts are verified before use.
- Freqtrade-originated opportunities are explicitly designed not to require an equivalent Raeved position.

## Known limitations / next integration work

- `ExecutionIntent` is currently a serializable domain object but does not yet have its own durable intent/event journal. External execution will require persisted idempotency and reconciliation states.
- Active unfilled candidates are not reconstructed after restart.
- The paper liquidation model is deliberately approximate rather than Binance bracket-exact.
- Paper funding accounting is research-oriented and should not be treated as exchange-ledger truth.
- Freqtrade technical assessment, dynamic Entry/SL adjustment, actual-fill re-anchoring, and external order reconciliation are not implemented yet.
- No live or authenticated exchange execution should be enabled until dry-run/shadow evidence and operational safety gates justify it.

## Planned Freqtrade integration

The intended progression is:

```text
1. Raeved execution intent/router foundation        ← current
2. Freqtrade technical assessment adapter
3. Freqtrade position/capacity shadow checks
4. Freqtrade dry-run execution
5. actual-fill plan re-anchoring
6. controlled technical Entry/SL adjustment
7. risk-to-stop sizing and idempotent reconciliation
8. only then consider tightly limited live execution
```

Both systems remain valid opportunity generators:

- Raeved-originated opportunity → Freqtrade gives a technical second opinion and may eventually propose bounded Entry/SL improvements.
- Freqtrade-originated opportunity → absence of an equivalent Raeved position remains neutral/eligible; Raeved social evidence is additional context, not a mandatory approval stamp.
