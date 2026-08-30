#!/usr/bin/env bash
set -euo pipefail

TIMERANGE="${1:-}"
if [[ -z "$TIMERANGE" ]]; then
  echo "Usage: $0 <timerange>" >&2
  echo "Example: $0 20260301-20260829" >&2
  exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FREQTRADE_HOME="${FREQTRADE_HOME:-$HOME/personal-workspace/freqtrade}"
CONFIG="$SCRIPT_DIR/user_data/config.dryrun.json"
STRATEGY_PATH="$SCRIPT_DIR/user_data/strategies"
DATA_DIR="${FREQTRADE_DATA_DIR:-$FREQTRADE_HOME/user_data/data}"
OUTPUT_DIR="${RAEVED_SELECTIVE_BACKTEST_OUTPUT_DIR:-$SCRIPT_DIR/backtest_results}"

if [[ ! -f "$FREQTRADE_HOME/.venv/bin/activate" ]]; then
  echo "Freqtrade virtual environment not found: $FREQTRADE_HOME/.venv" >&2
  exit 1
fi
if [[ ! -f "$SCRIPT_DIR/selective_detail_backtest.py" ]]; then
  echo "Selective-detail backtester not found: $SCRIPT_DIR/selective_detail_backtest.py" >&2
  exit 1
fi

cd "$FREQTRADE_HOME"
# shellcheck disable=SC1091
source .venv/bin/activate

python "$SCRIPT_DIR/selective_detail_backtest.py" \
  --timerange "$TIMERANGE" \
  --config "$CONFIG" \
  --strategy-path "$STRATEGY_PATH" \
  --data-dir "$DATA_DIR" \
  --output-dir "$OUTPUT_DIR"
