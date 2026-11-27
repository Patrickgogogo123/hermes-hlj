#!/usr/bin/env python3
"""Preflight checks for a cloned install. Never prints secret values."""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import types
from pathlib import Path
from urllib.parse import urlparse

REQUIRED_ENV = ("HLJ_RELAY_BASE_URL", "GLM_API_KEY", "WECOM_BOT_ID", "WECOM_SECRET")
CONFIG_KEYS = ("repository_root", "codex_bin", "zcode_bin", "zcode_node_bin", "hermes_bin")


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
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def config_values(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    result = {}
    for key in CONFIG_KEYS:
        # Horizontal whitespace only. With `\s*` an empty value let the match
        # run on to the next line and report that line's text as the value.
        match = re.search(rf"^[ \t]*{key}:[ \t]*(.*?)[ \t]*$", text, re.MULTILINE)
        if match:
            result[key] = match.group(1).strip().strip('"').strip("'")
    return result


def query_key_status(home: Path) -> tuple[str, str]:
    """The AgentScope gateway only answers a machine that holds the shared query key."""
    helper = home / "plugins" / "hlj-team" / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_key.py"
    if not helper.is_file():
        return "FAIL", "key helper not installed; re-run ./install.sh"
    import importlib.util

    spec = importlib.util.spec_from_file_location("hlj_agent_scope_sls_key", helper)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    try:
        module.read_key()
    except ValueError as exc:
        return "FAIL", f"{exc}; import the team key with: python3 {helper} import"
    return "PASS", f"set ({module.API_KEY_ENV} or {module.KEY_FILE})"


def _installer() -> types.ModuleType:
    """setup_home.py owns the engine probes; load it instead of keeping a second copy."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("hlj_setup_home", Path(__file__).resolve().parent / "setup_home.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def placeholder_parts(home: Path) -> list[str] | None:
    """Config parts the install found identical to their examples; None for an install that predates the check.

    The roster and the WeCom IDs are not in the repository, so a new machine starts
    from examples. Until the real files are copied over, the bot routes nowhere.
    """
    manifest = home / "hlj-team" / "install-manifest.json"
    if not manifest.is_file():
        return None
    try:
        value = json.loads(manifest.read_text(encoding="utf-8")).get("placeholder_parts")
    except (OSError, json.JSONDecodeError):
        return None
    return list(value) if isinstance(value, list) else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
    parser.add_argument("--network", action="store_true", help="also probe the relay TCP port")
    args = parser.parse_args()

    home = Path(args.home).expanduser().resolve()
    env = load_env(home / ".env")
    # Explicit environment overrides win, matching launch.py.
    for key in (*REQUIRED_ENV, "DEEPSEEK_API_KEY"):
        if not env.get(key) and os.environ.get(key):
            env[key] = os.environ[key]
    cfg = config_values(home / "config.yaml")
    checks: list[tuple[str, str, str]] = []  # status, name, detail

    def add(status: str, name: str, detail: str = "") -> None:
        checks.append((status, name, detail))

    add("PASS" if home.is_dir() else "FAIL", "HERMES_HOME", str(home))
    add("PASS" if (home / "config.yaml").is_file() else "FAIL", "config.yaml", str(home / "config.yaml"))
    add("PASS" if (home / "plugins" / "hlj-team" / "__init__.py").is_file() else "FAIL", "plugin hlj-team")
    add("PASS" if (home / "skills" / "hlj-sls-troubleshooting" / "SKILL.md").is_file() else "FAIL", "skill hlj-sls-troubleshooting")

    for key in REQUIRED_ENV:
        value = env.get(key, "")
        add("PASS" if value else "FAIL", f"env {key}", "set" if value else "missing in .env")

    status, detail = query_key_status(home)
    add(status, "AgentScope query key", detail)

    placeholders = placeholder_parts(home)
    if placeholders is not None:
        add("WARN" if placeholders else "PASS", "roster and WeCom IDs",
            "still the example values in " + ", ".join(f"config/private/{name}.yaml" for name in placeholders)
            + "; copy the real files from the old machine, then re-run ./install.sh" if placeholders else "real values in use")

    deepseek = env.get("DEEPSEEK_API_KEY", "").strip()
    add("PASS" if deepseek else "WARN", "env DEEPSEEK_API_KEY", "set (fallback enabled)" if deepseek else "missing: fallback disabled")

    config_text = (home / "config.yaml").read_text(encoding="utf-8", errors="replace") if (home / "config.yaml").is_file() else ""
    add("PASS" if "fallback_providers:" in config_text else "WARN", "router fallback", "deepseek" if "fallback_providers:" in config_text else "not configured")
    if cfg.get("zcode_bin"):
        fallback_file = home / "hlj-team" / "zcode-data" / "provider_config.deepseek.json"
        add("PASS" if fallback_file.is_file() else "WARN", "worker fallback", str(fallback_file) if fallback_file.is_file() else "not generated; re-run ./install.sh")

    if cfg.get("repository_root"):
        add("PASS" if Path(cfg["repository_root"]).is_dir() else "WARN", "code snapshots", cfg["repository_root"])

    hermes = cfg.get("hermes_bin") or env.get("HLJ_HERMES_BIN") or ""
    if hermes and Path(hermes).is_file():
        try:
            out = subprocess.run([hermes, "--version"], capture_output=True, text=True, timeout=60,
                                 env={**os.environ, "HERMES_HOME": str(home)})
            version = (out.stdout or out.stderr).splitlines()[0] if (out.stdout or out.stderr) else "unknown"
            add("PASS" if out.returncode == 0 else "WARN", "hermes binary", version.strip())
        except Exception as exc:
            add("WARN", "hermes binary", f"{type(exc).__name__}: {exc}")
    else:
        add("FAIL", "hermes binary", "not found; run ./install.sh")

    zcode = cfg.get("zcode_bin") or ""
    node = cfg.get("zcode_node_bin") or ""
    codex = cfg.get("codex_bin") or ""
    zcode_ok = node_ok = False
    if zcode and Path(zcode).expanduser().is_file() and node and Path(node).expanduser().is_file():
        # The pair is what matters: the ZCode CLI needs a Node new enough for it.
        zcode_ok, detail = _installer().zcode_starts(node, zcode)
        node_ok = zcode_ok
        add("PASS" if zcode_ok else "FAIL", "ZCode CLI", detail)
    else:
        add("WARN", "ZCode CLI", (f"{zcode} has no Node runtime" if zcode else "not installed"))
    add("PASS" if node_ok else "WARN", "ZCode node", node or "not found")
    codex_ok = bool(codex) and (Path(codex).expanduser().is_file() or bool(shutil_which(codex)))
    add("PASS" if codex_ok else "WARN", "Codex CLI", codex or "not found")
    if not (zcode_ok and node_ok) and not codex_ok:
        add("FAIL", "worker engine", "neither ZCode nor Codex is usable")
    elif not (zcode_ok and node_ok) and env.get("HLJ_RELAY_WIRE_API", "chat") == "chat":
        add("WARN", "worker engine", "Codex needs a relay with /v1/responses; current HLJ_RELAY_WIRE_API=chat")

    relay = env.get("HLJ_RELAY_BASE_URL", "")
    parsed = urlparse(relay)
    if parsed.hostname and parsed.port:
        if args.network:
            try:
                with socket.create_connection((parsed.hostname, parsed.port), timeout=5):
                    add("PASS", "relay tcp", f"{parsed.hostname}:{parsed.port}")
            except OSError as exc:
                add("FAIL", "relay tcp", f"{parsed.hostname}:{parsed.port} {exc}")
        else:
            add("PASS", "relay url", relay)
    else:
        add("FAIL", "relay url", relay or "missing")

    width = max(len(name) for _, name, _ in checks)
    for status, name, detail in checks:
        print(f"{status:4}  {name:<{width}}  {detail}")

    failures = sum(1 for status, _, _ in checks if status == "FAIL")
    warnings = sum(1 for status, _, _ in checks if status == "WARN")
    print(f"\nSummary: {len(checks) - failures - warnings} PASS, {warnings} WARN, {failures} FAIL")
    return 1 if failures else 0


def shutil_which(command: str) -> str:
    import shutil

    return shutil.which(command) or ""


if __name__ == "__main__":
    raise SystemExit(main())
