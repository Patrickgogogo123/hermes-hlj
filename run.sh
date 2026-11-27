#!/usr/bin/env bash
# Install (if needed) and start the gateway.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"

if [ ! -f "$HERMES_HOME/config.yaml" ]; then
    "$ROOT/install.sh"
fi
exec "$ROOT/start.sh"
