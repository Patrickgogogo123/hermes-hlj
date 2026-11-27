#!/usr/bin/env bash
# Start the Hermes gateway in the foreground.
#   ./start.sh              # ~/.hermes
#   HERMES_HOME=/path ./start.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"

if [ ! -f "$HERMES_HOME/config.yaml" ]; then
    echo "No config at $HERMES_HOME/config.yaml. Run ./install.sh first." >&2
    exit 1
fi

exec python3 "$ROOT/scripts/launch.py" --home "$HERMES_HOME" gateway run
