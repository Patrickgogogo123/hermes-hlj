#!/usr/bin/env bash
# Standalone HLJ worker dashboard: http://127.0.0.1:9120
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$ROOT/scripts/run_dashboard.py"
