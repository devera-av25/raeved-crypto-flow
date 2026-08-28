#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-}"
if [[ "$MODE" != "observe" && "$MODE" != "dryrun" ]]; then
  echo "Usage: $0 {observe|dryrun}" >&2
  exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RAEVED_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
FREQTRADE_HOME="${FREQTRADE_HOME:-$HOME/personal-workspace/freqtrade}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if [[ ! -d "$FREQTRADE_HOME" ]]; then
  echo "Freqtrade checkout not found: $FREQTRADE_HOME" >&2
  echo "Set FREQTRADE_HOME to your native Freqtrade checkout." >&2
  exit 1
fi
if [[ ! -f "$FREQTRADE_HOME/.venv/bin/activate" ]]; then
  echo "Freqtrade virtual environment not found: $FREQTRADE_HOME/.venv" >&2
  exit 1
fi

SHARED_DB="$($PYTHON_BIN "$SCRIPT_DIR/unify_database.py" --raeved-root "$RAEVED_ROOT" --print-target)"
$PYTHON_BIN "$SCRIPT_DIR/unify_database.py" --raeved-root "$RAEVED_ROOT" --prepare >/dev/null

# A path beginning with / combined with sqlite:/// yields the required
# sqlite:////absolute/path form. Freqtrade's bundled configs contain a fail-closed
# sqlite:/// placeholder, so starting without this launcher cannot silently create
# tradesv3.dryrun.sqlite again.
export FREQTRADE__DB_URL="sqlite:///$SHARED_DB"

if [[ "$MODE" == "dryrun" ]]; then
  export RAEVED_FREQTRADE_OBSERVATION_ONLY=false
  export RAEVED_FREQTRADE_EXECUTION_MODE=dryrun
  CONFIG="$FREQTRADE_HOME/user_data/config.dryrun.json"
else
  export RAEVED_FREQTRADE_OBSERVATION_ONLY=true
  export RAEVED_FREQTRADE_EXECUTION_MODE=observe
  CONFIG="$FREQTRADE_HOME/user_data/config.observer.json"
fi

STRATEGY="$FREQTRADE_HOME/user_data/strategies/RaevedTechnicalObserver.py"
if [[ ! -f "$CONFIG" ]]; then
  echo "Freqtrade config not found: $CONFIG" >&2
  echo "Copy the companion config from $RAEVED_ROOT/freqtrade_companion/user_data/ first." >&2
  exit 1
fi
if [[ ! -f "$STRATEGY" ]]; then
  echo "Strategy not found: $STRATEGY" >&2
  echo "Copy RaevedTechnicalObserver.py into Freqtrade user_data/strategies first." >&2
  exit 1
fi

cd "$FREQTRADE_HOME"
# shellcheck disable=SC1091
source .venv/bin/activate

echo "Raeved/Freqtrade shared database: $SHARED_DB"
echo "Starting Freqtrade mode: $MODE"
exec freqtrade trade \
  --config "$CONFIG" \
  --strategy RaevedTechnicalObserver
