#!/usr/bin/env bash
# Preflight checks for the home. Add --network to also probe the relay TCP port.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HLJ_HOME="${HLJ_HOME:-$HOME/.hlj}"
exec python3 "$ROOT/scripts/doctor.py" --home "$HLJ_HOME" "$@"
