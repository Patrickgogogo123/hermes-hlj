#!/usr/bin/env bash
# Show the task counts of the home and whether the panel is running.
set -euo pipefail
HLJ_HOME="${HLJ_HOME:-$HOME/.hlj}"

python3 - "$HLJ_HOME" <<'PY'
import os, sqlite3, sys, urllib.request

home = os.path.expanduser(sys.argv[1])
print(f"HLJ_HOME: {home}")
port = 9120
env_path = os.path.join(home, ".env")
if os.path.isfile(env_path):
    for line in open(env_path, encoding="utf-8", errors="replace"):
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == "HLJ_PANEL_PORT":
            try:
                port = int(value.strip().strip('"').strip("'"))
            except ValueError:
                pass
db = os.path.join(home, "hlj-team", "tasks.sqlite3")
if os.path.isfile(db):
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        counts = conn.execute("select status, count(*) from tasks group by status order by status").fetchall()
    for status, count in counts:
        print(f"  {status}: {count}")
    if not counts:
        print("  tasks: none yet")
else:
    print("  tasks: no task database yet")
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
        print(f"panel: running at http://127.0.0.1:{port} ({response.status})")
except Exception as exc:
    print(f"panel: not running ({type(exc).__name__}); ./start.sh starts it on port {port}")
PY
