#!/usr/bin/env bash
# Prepare a home directory for the pipeline. Repeatable and safe to re-run.
#
#   ./install.sh                          # prepare ~/.hlj
#   HLJ_HOME=/path/to/home ./install.sh   # another home
#   ./install.sh --force                  # regenerate the engine configuration
#   ./install.sh --dry-run                # show what would happen; writes nothing
#   ./install.sh --adopt-from <old home>  # bring an older home's .env values and task history over
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HLJ_HOME="${HLJ_HOME:-$HOME/.hlj}"

# Everything below writes into HLJ_HOME, so check the interpreter first.
if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 3.9+ is required (it runs this repository's install, doctor and panel scripts). See docs/REQUIREMENTS.md." >&2
    exit 1
fi
if ! python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 9))' 2>/dev/null; then
    echo "python3 3.9+ is required, found: $(python3 --version 2>&1). See docs/REQUIREMENTS.md." >&2
    exit 1
fi

exec python3 "$ROOT/scripts/setup_home.py" --repo "$ROOT" --home "$HLJ_HOME" "$@"
