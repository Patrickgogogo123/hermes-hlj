#!/usr/bin/env bash
# Stop the gateway recorded in $HERMES_HOME/gateway.pid.
set -euo pipefail
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"

python3 - "$HERMES_HOME" <<'PY'
import json, os, signal, sys, time
home = os.path.expanduser(sys.argv[1])
path = os.path.join(home, "gateway.pid")
try:
    payload = json.load(open(path, encoding="utf-8"))
    pid = int(payload["pid"])
except Exception as exc:
    print(f"no gateway pid found ({type(exc).__name__})")
    raise SystemExit(0)

try:
    os.kill(pid, signal.SIGTERM)
except ProcessLookupError:
    print(f"gateway pid {pid} already gone")
    raise SystemExit(0)

for _ in range(30):
    time.sleep(0.5)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        print(f"gateway {pid} stopped")
        raise SystemExit(0)
os.kill(pid, signal.SIGKILL)
print(f"gateway {pid} killed after timeout")
PY
