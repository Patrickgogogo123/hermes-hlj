#!/usr/bin/env python3
"""Run the standalone HLJ worker dashboard with $HERMES_HOME/.env loaded."""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from launch import load_env  # noqa: E402


def main() -> int:
    home = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes")).expanduser().resolve()
    for key, value in load_env(home / ".env").items():
        os.environ.setdefault(key, value)
    os.environ["HERMES_HOME"] = str(home)
    script = home / "plugins" / "hlj-team" / "dashboard.py"
    if not script.is_file():
        print(f"dashboard not installed: {script}. Run ./install.sh", file=sys.stderr)
        return 1
    runpy.run_path(str(script), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
