#!/usr/bin/env bash
# Show gateway state and the custom worker dashboard, if running.
set -euo pipefail
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"

python3 - "$HERMES_HOME" <<'PY'
import json, os, sys, urllib.request
home = os.path.expanduser(sys.argv[1])
port = 9120
env_path = os.path.join(home, ".env")
if os.path.isfile(env_path):
    for line in open(env_path, encoding="utf-8", errors="replace"):
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == "HLJ_WORKER_DASHBOARD_PORT":
            try:
                port = int(value.strip().strip('"').strip("'"))
            except ValueError:
                pass
print(f"HERMES_HOME: {home}")
state_path = os.path.join(home, "gateway_state.json")
if os.path.isfile(state_path):
    state = json.load(open(state_path, encoding="utf-8"))
    print(f"gateway_state: {state.get('gateway_state')}")
    for name, info in (state.get("platforms") or {}).items():
        print(f"  platform {name}: {info.get('state')} {info.get('error_message') or ''}")
else:
    print("gateway_state: not found")

try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
        print(f"worker dashboard: {response.status} {response.read(200).decode('utf-8', 'replace')}")
except Exception as exc:
    print(f"worker dashboard: unavailable ({type(exc).__name__})")
PY
