#!/usr/bin/env bash
# One-time (and repeatable) installation into $HERMES_HOME.
#
#   ./install.sh                 # install/refresh into ~/.hermes
#   ./install.sh --home /tmp/x   # install into another profile
#   ./install.sh --force         # regenerate config.yaml (keeps a .bak)
#   ./install.sh --skip-hermes   # do not bootstrap the hermes binary
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
FORCE=0
SKIP_HERMES=0

while [ $# -gt 0 ]; do
    case "$1" in
        --home) HERMES_HOME="$2"; shift 2 ;;
        --force) FORCE=1; shift ;;
        --skip-hermes) SKIP_HERMES=1; shift ;;
        -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

# Everything below writes into HERMES_HOME, so check the interpreter first.
if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 3.9+ is required (it runs this repository's install, start and doctor scripts). See docs/REQUIREMENTS.md." >&2
    exit 1
fi
if ! python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 9))' 2>/dev/null; then
    echo "python3 3.9+ is required, found: $(python3 --version 2>&1). See docs/REQUIREMENTS.md." >&2
    exit 1
fi

mkdir -p "$HERMES_HOME"
chmod 700 "$HERMES_HOME"

if ! command -v hermes >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/hermes" ]; then
    if [ "$SKIP_HERMES" = "1" ]; then
        echo "[warn] hermes binary not found; skipping bootstrap (--skip-hermes)" >&2
    else
        # The official installer needs both to fetch Hermes itself.
        for tool in curl git; do
            if ! command -v "$tool" >/dev/null 2>&1; then
                echo "$tool is required to bootstrap hermes (or install hermes yourself, then re-run). See docs/REQUIREMENTS.md." >&2
                exit 1
            fi
        done
        echo "[1/2] hermes not found, running the official installer"
        curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash
        export PATH="$HOME/.local/bin:$PATH"
    fi
else
    echo "[1/2] hermes binary found: $(command -v hermes || echo "$HOME/.local/bin/hermes")"
fi

echo "[2/2] seeding $HERMES_HOME"
SETUP_ARGS=(--repo "$ROOT" --home "$HERMES_HOME")
[ "$FORCE" = "1" ] && SETUP_ARGS+=(--force)
python3 "$ROOT/scripts/setup_home.py" "${SETUP_ARGS[@]}"

echo
echo "Installed into: $HERMES_HOME"
echo "Next:"
echo "  1. edit $HERMES_HOME/.env  (relay URL/key, WeCom bot, webhooks)"
echo "  2. re-run ./install.sh     (generates worker engine config from .env)"
echo "  3. import the AgentScope query key (once per machine):"
echo "       python3 $ROOT/plugins/hlj-team/skills/sls-log-query/scripts/agent_scope_sls_key.py import"
echo "  4. run ./doctor.sh         (preflight checks)"
echo "  5. run ./start.sh          (start the gateway in the foreground)"
