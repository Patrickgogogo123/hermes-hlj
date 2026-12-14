#!/usr/bin/env bash
# Start the panel in the foreground: http://127.0.0.1:9120
#   ./start.sh                        # home ~/.hlj
#   HLJ_HOME=/path/to/home ./start.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$ROOT/scripts/run_dashboard.py" "$@"
