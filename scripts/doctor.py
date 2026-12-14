#!/usr/bin/env python3
"""Preflight checks for a home directory. Never prints secret values."""

from __future__ import annotations

import argparse
import importlib.util
import os
import socket
import sys
import types
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))
import launcher  # noqa: E402

SLS_KEY_ENV = "AGENT_SCOPE_SLS_API_KEY"
HELPER = ROOT / "plugins" / "hlj-team" / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_key.py"
DWS_KEYS = ("HLJ_DWS_HOST", "HLJ_DWS_PORT", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")
Check = tuple[str, str, str]  # status, name, detail


def query_key_status() -> tuple[str, str]:
    """The AgentScope gateway only answers a machine that holds the shared query key."""
    if not HELPER.is_file():
        return "FAIL", "key helper missing from the repository"
    spec = importlib.util.spec_from_file_location("hlj_agent_scope_sls_key", HELPER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    try:
        module.read_key()
    except ValueError as exc:
        return "FAIL", f"{exc}; import the team key with: python3 {HELPER} import"
    return "PASS", f"set ({module.API_KEY_ENV} or {module.KEY_FILE})"


def _installer() -> types.ModuleType:
    """setup_home.py owns the engine probes; load it instead of keeping a second copy."""
    spec = importlib.util.spec_from_file_location("hlj_setup_home", Path(__file__).resolve().parent / "setup_home.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _file_or_on_path(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    return Path(text).expanduser().is_file() or bool(__import__("shutil").which(text))


def panel_port(env: dict[str, str]) -> int:
    try:
        return int(str(os.environ.get("HLJ_PANEL_PORT") or env.get("HLJ_PANEL_PORT") or "9120").strip())
    except ValueError:
        return 9120


def check(home: Path, network: bool = False) -> list[Check]:
    """Every check as (status, name, detail). FAIL means nothing will run until it is fixed."""
    checks: list[Check] = []

    def add(status: str, name: str, detail: str = "") -> None:
        checks.append((status, name, detail))

    env = launcher.load_env(home / ".env")
    config = launcher.worker_config(home)
    add("PASS" if home.is_dir() else "FAIL", "HLJ_HOME", str(home))
    add("PASS" if (home / ".env").is_file() else "FAIL", ".env", str(home / ".env") if (home / ".env").is_file() else "missing; run ./install.sh")
    manifest = home / "hlj-team" / "install-manifest.json"
    add("PASS" if manifest.is_file() else "FAIL", "install manifest", str(manifest) if manifest.is_file() else "not installed; run ./install.sh")

    state = launcher.readiness(config)
    for problem in state["problems"]:
        add("FAIL", "worker engine", problem)
    add("PASS" if state["ready"] else "FAIL", "worker engine", state["engine"])
    for warning in state["warnings"]:
        add("WARN", "worker", warning)

    zcode, node = str(config["zcode_bin"]), str(config["zcode_node_bin"])
    if zcode and node and Path(zcode).expanduser().is_file() and Path(node).expanduser().is_file():
        # The pair is what matters: the ZCode CLI needs a Node new enough for it.
        usable, detail = _installer().zcode_starts(node, zcode)
        add("PASS" if usable else "FAIL", "ZCode CLI", detail)
    else:
        add("WARN" if state["engine"] != "none" else "FAIL", "ZCode CLI", f"{zcode} has no Node runtime" if zcode else "not installed")
    provider = Path(config["zcode_data_dir"]) / "provider_config.json"
    if zcode and node:
        add("PASS" if provider.is_file() else "WARN", "ZCode model configuration", str(provider) if provider.is_file() else "not generated; re-run ./install.sh")
    codex = str(config["codex_bin"])
    add("PASS" if _file_or_on_path(codex) else "WARN", "Codex CLI", codex or "not found")

    deepseek = str(os.environ.get("DEEPSEEK_API_KEY") or env.get("DEEPSEEK_API_KEY", "")).strip()
    add("PASS" if deepseek else "WARN", "env DEEPSEEK_API_KEY", "set (fallback enabled)" if deepseek else "missing: fallback disabled")
    if all(str(env.get(key, "")).strip() for key in DWS_KEYS):
        add("PASS", "warehouse lookup", "set")
    else:
        add("WARN", "warehouse lookup", "HLJ_DWS_* not complete in .env: the Worker cannot query the warehouse")
    hplus = all(str(os.environ.get(key) or env.get(key, "")).strip() for key in ("HLJ_HPLUS_COOKIE", "HLJ_HPLUS_TOKEN"))
    add("PASS" if hplus else "WARN", "business API", "set" if hplus else "HLJ_HPLUS_COOKIE / HLJ_HPLUS_TOKEN missing: release timelines come from logs only")

    relay = str(os.environ.get("HLJ_RELAY_BASE_URL") or env.get("HLJ_RELAY_BASE_URL", "")).strip()
    try:
        parsed = urlparse(relay)
        port = parsed.port
    except ValueError:
        parsed, port = None, None
    if parsed is not None and parsed.hostname and port:
        if network:
            try:
                with socket.create_connection((parsed.hostname, port), timeout=5):
                    add("PASS", "relay tcp", f"{parsed.hostname}:{port}")
            except OSError as exc:
                add("FAIL", "relay tcp", f"{parsed.hostname}:{port} {exc}")
        else:
            add("PASS", "relay url", relay)
    elif relay:
        add("WARN", "relay url", f"{relay} is not an address with a port; fix it in .env")
    else:
        add("INFO", "relay url", "none: the ZCode engine uses the desktop ZCode's model settings")

    snapshots = str(config["repository_root"])
    if launcher.has_code_snapshots(snapshots):
        add("PASS", "code snapshots", snapshots)
    else:
        add("WARN", "code snapshots", f"{snapshots} holds no repositories: the Worker can only go by logs; put snapshots there or set HLJ_REPO_ROOT in .env")

    status, detail = query_key_status()
    add(status, "AgentScope query key", detail)

    port = panel_port(env)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
            add("PASS" if response.status == 200 else "WARN", "panel", f"http://127.0.0.1:{port}")
    except Exception as exc:
        add("INFO", "panel", f"not running ({type(exc).__name__}); ./start.sh starts it on port {port}")
    return checks


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=str(launcher.default_home()))
    parser.add_argument("--network", action="store_true", help="also probe the relay TCP port")
    args = parser.parse_args()

    checks = check(Path(args.home).expanduser().resolve(), args.network)
    width = max(len(name) for _, name, _ in checks)
    for status, name, detail in checks:
        print(f"{status:4}  {name:<{width}}  {detail}")

    failures = sum(1 for status, _, _ in checks if status == "FAIL")
    warnings = sum(1 for status, _, _ in checks if status == "WARN")
    print(f"\nSummary: {sum(1 for status, _, _ in checks if status == 'PASS')} PASS, {warnings} WARN, {failures} FAIL")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
