#!/usr/bin/env python3
"""Run the panel on http://127.0.0.1:9120, reading $HLJ_HOME/.env first."""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))
import launcher  # noqa: E402


def main() -> int:
    home = launcher.default_home()
    # Only a value the file actually holds is exported: an empty line left in the environment
    # would read as "set" downstream, and hide a key that lives in its own file.
    for key, value in launcher.load_env(home / ".env").items():
        if value.strip():
            os.environ.setdefault(key, value)
    os.environ["HLJ_HOME"] = str(home)
    runpy.run_path(str(ROOT / "plugins" / "hlj-team" / "dashboard.py"), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
