# Raeved Signal Intelligence

Raeved is a read-only crypto futures signal intelligence and manual trade-journal application.

It watches selected public Threads accounts, treats each Threads post and its attached screenshots/images as one evidence unit, uses Gemini to extract visible screenshot facts, uses DeepSeek to interpret the combined source evidence, classifies fresh signals by source-provided completeness, enriches them with read-only Binance USD-M market data, and presents them in a dashboard.

**Raeved does not submit trades.** Marking a signal as `Traded` only creates a manual journal record.

## Pipeline

```text
Threads post
  ├─ caption/text
  └─ attached screenshots/images
          ↓
     Gemini Vision
          ↓
text + image evidence
          ↓
       DeepSeek
          ↓
deterministic grounding
          ↓
 Class A / B / C / D / E
          ↓
read-only Binance USD-M context
          ↓
        SQLite
          ↓
Dashboard / Manual Journal / Statistics
```

## Signal classes

Classification is deterministic and uses only facts supplied by the Threads post, including facts visibly extracted from screenshots attached to that same post. Binance prices never fill missing source fields and never change a class.

| Class | Definition |
| --- | --- |
| A | Exact/discrete Entry + TP + SL are all present. Discrete entry ladders are also Class A. |
| B | Continuous entry range/zone + TP + SL are all present. |
| C | Exactly one of Entry, TP or SL is missing. |
| D | Two or more of Entry, TP or SL are missing, unless the post qualifies as Class E. |
| E | Explicit market-now instruction with no numeric Entry/TP/SL values. |

Examples:

```text
LONG BTC
Entry: 112500
TP: 116000
SL: 110000
→ Class A
```

```text
ETH SHORT
Entry zone: 4420-4450
TP: 4250
SL: 4510
→ Class B
```

```text
LONG BTC NOW
→ Class E
```

## Threads screenshots

Screenshots are not a separate social source. They remain attached to their originating Threads post.

For example, a caption containing only `BTC setup below` can still become a complete signal when an attached screenshot visibly contains the side, entry, target and stop. Gemini extracts visible facts only; DeepSeek receives both the caption and that structured image evidence.

## Dashboard

The dashboard includes:

- All Signals
- Class A
- Class B
- Class C
- Class D
- Class E
- Traded
- Statistics
- Settings

Every signal row has a manual review status:

- `Unreviewed`
- `Traded`
- `Ignored`

Selecting `Traded` creates a manual journal record and captures the current Binance USD-M mark price when available. It never sends an order.

## Manual trade journal

The Traded tab tracks signals that the operator chose to trade outside Raeved.

Journal state:

- `Open`
- `Closed`

Closing a journal entry records the current Binance mark price when available and requires a close reason:

- `TP`
- `SL`
- `Manual - Time`
- `Manual - Risk`
- `Manual - Signal Invalidated`
- `Manual - Non-specified`
- `Manual - Other`

Direction-adjusted percentage return is calculated from the Binance mark price captured when the signal was marked Traded to the Binance mark price captured when it was marked Closed. Editing the close reason later does not rewrite the original close time, close price or return.

## Statistics

Raeved deliberately separates source-signal research from the operator's manual trade results.

### Signal research

For every Binance-supported captured signal, Raeved can record direction-adjusted market movement after detection at:

- 30 seconds
- 1 minute
- 5 minutes
- 15 minutes
- 30 minutes

This allows comparisons by signal class and Threads source without bias from which signals the operator chose to trade.

### Manual journal statistics

The dashboard reports metrics such as:

- total traded
- open and closed trades
- winning closed trades
- win rate
- average return
- close-reason distribution
- per-class counts
- source-level signal counts and short-horizon market reaction

## Threads post age

`THREADS_MAX_POST_AGE_SECONDS` controls the oldest newly discovered Threads post that Raeved will accept.

Default:

```env
THREADS_MAX_POST_AGE_SECONDS=3600
```

The dashboard Settings tab exposes this in minutes/hours. Changing it affects future ingestion only; it does not delete previously captured history.

The dashboard time-window filter is separate. For example, Raeved can accept only posts discovered within 30 minutes while still displaying 30 days of stored history.

## Configuration

Copy the environment template:

```bash
cp .env.example .env
```

Minimum configuration for the default Threads CLI path:

```env
DEEPSEEK_API_KEY=...
GEMINI_API_KEY=...
THREADS_WATCHLIST=trader_one,trader_two
THREADS_PROVIDER=cli
```

The Docker image already builds and installs `tamnd/threads-cli` as `th`.

For Meta's official Threads API instead:

```env
THREADS_PROVIDER=official
THREADS_ACCESS_TOKEN=...
```

See `.env.example` for all supported settings.

## Run locally

Python 3.12 is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open:

```text
http://127.0.0.1:8000
```

## Docker

```bash
docker build -t raeved-signal-intelligence .
docker run --rm -p 8000:8000 --env-file .env -v "$(pwd)/data:/app/data" raeved-signal-intelligence
```

## Active application modules

```text
app/
├── ai.py          DeepSeek interpretation + deterministic grounding
├── analytics.py   post-signal Binance outcome sampling
├── classifier.py  deterministic A-E classification
├── config.py      runtime/environment configuration
├── dashboard.py   class tabs, manual journal, statistics and settings UI
├── main.py        FastAPI orchestration and APIs
├── market.py      read-only Binance USD-M mark-price data
├── models.py      application data models
├── social.py      Threads ingestion
├── store.py       SQLite persistence
└── vision.py      Gemini extraction for attached Threads screenshots/images
```

## Design boundaries

The following are intentionally outside this branch's application scope:

- automatic order placement
- paper execution
- Freqtrade integration
- execution routing/policy
- automatic position sizing
- adaptive or generated Entry/TP/SL plans
- market viability gates that reject source signals
- using Binance prices to replace missing source-authored trade levels

Raeved observes, structures, groups, journals and measures signals. Trading decisions and actual order execution remain external and manual.
