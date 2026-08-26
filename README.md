# Raeved Crypto Flow

AI-assisted crypto signal research and paper-trading platform.

## MVP scope

This branch is deliberately **paper-only**. It consumes public market data and posts from selected public Threads profiles, classifies potentially relevant crypto events with DeepSeek, and simulates spot trades with virtual USDT. There is no authenticated exchange client and no live-order code.

### Pipeline

1. Poll selected public Threads profiles through Meta's official Threads API (`/profile_posts`).
2. Deduplicate posts in SQLite.
3. Apply a cheap deterministic crypto relevance pre-filter.
4. Send candidate posts to DeepSeek V4 Flash in non-thinking JSON mode.
5. Validate the model response with Pydantic.
6. Convert analysis into a deterministic signal score.
7. Read the latest price from Binance public WebSocket streams.
8. Simulate a paper trade with position limits, fees and slippage.
9. Persist posts, signals and trades in SQLite.
10. Show current paper portfolio and activity at `/`.

## Threads API setup

Create a Meta app with the Threads use case and obtain a Threads user access token. For monitoring selected public profiles, the provider uses the official public-profile discovery capability and needs:

- `threads_basic`
- `threads_profile_discovery`

The collector requests:

```text
GET https://graph.threads.net/profile_posts?username=<handle>&fields=...
```

Meta currently exposes this through its official Threads API. Unlike X's current credit-based API, the Threads developer materials do not publish a per-post billing model; access is controlled through Meta app authorization, permissions, review requirements, and platform limits.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Add your credentials to `.env`:

```text
DEEPSEEK_API_KEY=...
THREADS_ACCESS_TOKEN=...
THREADS_WATCHLIST=account1,account2,account3
```

Do **not** commit `.env`.

Run:

```bash
uvicorn app.main:app --reload
```

Open `http://localhost:8000` for the dashboard and `http://localhost:8000/health` for runtime status.

## Tests

```bash
pytest -q
```

## Current safeguards

- Paper mode only; no live execution adapter exists.
- Binance integration is public/read-only WebSocket market data.
- Model output is schema validated before use.
- AI never determines position size directly.
- Deterministic minimum signal threshold.
- Maximum per-trade and per-asset exposure limits.
- Simulated fees and slippage.
- Spot-only simulated sells; no leverage or synthetic shorts.
- Threads post IDs are deduplicated before analysis/trading.

## Known MVP limitations

- Public-profile monitoring is polling based; it is not a guaranteed push/streaming feed for arbitrary profiles.
- Meta access tokens and requested permissions must be configured correctly, and broader production access may require Meta App Review.
- The portfolio is kept in memory while trades/posts are persisted; restart-safe portfolio reconstruction is a planned next step.
- The first signal formula is an experiment baseline, not a validated profitable strategy.
- Historical replay, source reputation scoring, market-reaction windows, drawdown gates and richer analytics remain to be added.

## Promotion path

The intended progression is:

`paper -> shadow -> micro-live -> limited-live -> production`

Live execution should only be introduced after measurable profitability, drawdown, signal-quality and operational-reliability gates are defined and met.
