#!/usr/bin/env bash
# Preflight checks. Add --network to also probe the relay TCP port.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
exec python3 "$ROOT/scripts/doctor.py" --home "$HERMES_HOME" "$@"
