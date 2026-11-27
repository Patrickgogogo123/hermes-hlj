#!/usr/bin/env python3
"""Load $HERMES_HOME/.env and exec the real hermes binary with HERMES_HOME set.

Using Python instead of `source .env` keeps values containing `&`, `;`, spaces
or quotes intact, which matters for WeCom webhook URLs and cookies.
"""

from __future__ import annotations

import os
import shlex
import shutil
import sys
from pathlib import Path


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def find_hermes(home: Path) -> str:
    candidates = [
        os.environ.get("HLJ_HERMES_BIN", ""),
        shutil.which("hermes") or "",
        str(Path.home() / ".local" / "bin" / "hermes"),
    ]
    manifest = home / "hlj-team" / "install-manifest.json"
    if manifest.is_file():
        try:
            import json

            candidates.insert(0, json.loads(manifest.read_text(encoding="utf-8")).get("detected", {}).get("HLJ_HERMES_BIN", ""))
        except Exception:
            pass
    for candidate in candidates:
        if candidate and Path(candidate).expanduser().is_file():
            return str(Path(candidate).expanduser())
    return ""


def main() -> int:
    home = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes")).expanduser().resolve()
    args = sys.argv[1:]
    if args[:1] == ["--home"] and len(args) >= 2:
        home = Path(args[1]).expanduser().resolve()
        args = args[2:]

    for key, value in load_env(home / ".env").items():
        os.environ.setdefault(key, value)
    os.environ["HERMES_HOME"] = str(home)

    hermes = find_hermes(home)
    if not hermes:
        print("hermes binary not found. Run ./install.sh first.", file=sys.stderr)
        return 127
    os.execv(hermes, [hermes, *args])
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
