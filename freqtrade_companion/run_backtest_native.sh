#!/usr/bin/env bash
set -euo pipefail

TIMERANGE="${1:-}"
MODE="${2:-both}"
if [[ -z "$TIMERANGE" ]]; then
  echo "Usage: $0 <timerange> [download|research|execution|both]" >&2
  echo "Example: $0 20260301-20260829 both" >&2
  exit 2
fi
if [[ "$MODE" != "download" && "$MODE" != "research" && "$MODE" != "execution" && "$MODE" != "both" ]]; then
  echo "Mode must be one of: download, research, execution, both" >&2
  exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FREQTRADE_HOME="${FREQTRADE_HOME:-$HOME/personal-workspace/freqtrade}"
CONFIG="$SCRIPT_DIR/user_data/config.dryrun.json"
STRATEGY_PATH="$SCRIPT_DIR/user_data/strategies"
DATA_DIR="${FREQTRADE_DATA_DIR:-$FREQTRADE_HOME/user_data/data}"

if [[ ! -d "$FREQTRADE_HOME" ]]; then
  echo "Freqtrade checkout not found: $FREQTRADE_HOME" >&2
  exit 1
fi
if [[ ! -f "$FREQTRADE_HOME/.venv/bin/activate" ]]; then
  echo "Freqtrade virtual environment not found: $FREQTRADE_HOME/.venv" >&2
  exit 1
fi
if [[ ! -f "$CONFIG" ]]; then
  echo "Backtest config not found: $CONFIG" >&2
  exit 1
fi
if [[ ! -f "$STRATEGY_PATH/RaevedTechnicalBacktest.py" ]]; then
  echo "Phase-6 backtest strategy not found in $STRATEGY_PATH" >&2
  exit 1
fi

cd "$FREQTRADE_HOME"
# shellcheck disable=SC1091
source .venv/bin/activate

# Keep capital from censoring the independent-signal research run. This is not a
# claim about deployable account size; every strategy is forced to 1x and the
# comparison is primarily in R / signal quality.
export FREQTRADE__DRY_RUN_WALLET="${FREQTRADE_BACKTEST_WALLET:-1000000}"
export FREQTRADE__STAKE_AMOUNT="${FREQTRADE_BACKTEST_STAKE:-100}"

COMMON=(
  --config "$CONFIG"
  --strategy-path "$STRATEGY_PATH"
  --datadir "$DATA_DIR"
  --timerange "$TIMERANGE"
  --timeframe 5m
  --timeframe-detail 1m
  --fee 0.001
  --cache none
  --export signals
)

function download_data() {
  echo "Downloading Binance USD-M 1m/5m/15m/1h data for $TIMERANGE ..."
  freqtrade download-data \
    --config "$CONFIG" \
    --datadir "$DATA_DIR" \
    --timerange "$TIMERANGE" \
    --timeframes 1m 5m 15m 1h
}

function research_backtest() {
  echo
  echo "=== Independent-signal research backtest ==="
  echo "Position stacking is intentional here: it approximates Raeved's V1 native+shadow research cohort,"
  echo "not executable one-trade-per-pair Freqtrade behavior."
  freqtrade backtesting \
    "${COMMON[@]}" \
    --strategy-list \
      RaevedTechnicalBacktestV1 \
      RaevedTechnicalBacktestV2 \
      RaevedTechnicalBacktestV2M15 \
      RaevedTechnicalBacktestV2M15H1 \
    --enable-position-stacking \
    --max-open-trades 5000
}

function execution_backtest() {
  echo
  echo "=== Execution-constrained V1 backtest ==="
  echo "This keeps standard same-pair trade semantics and max_open_trades=20."
  freqtrade backtesting \
    "${COMMON[@]}" \
    --strategy RaevedTechnicalBacktestV1 \
    --max-open-trades 20
}

download_data
case "$MODE" in
  download) ;;
  research) research_backtest ;;
  execution) execution_backtest ;;
  both)
    research_backtest
    execution_backtest
    ;;
esac

echo
echo "Phase-6 backtest command completed."
