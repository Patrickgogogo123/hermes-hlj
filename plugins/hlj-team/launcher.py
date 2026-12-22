#!/usr/bin/env python3
"""Start a Worker without a chat framework: one task, one supervised process.

Whatever hands a question to the pipeline (the panel, a command line, a test)
comes through here, so there is exactly one place that decides how a Worker is
launched and what it is given. A task started this way names no recipient
group, so the Worker publishes its result into the task record only.
"""

from __future__ import annotations

import importlib.util
import getpass
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

PLUGIN_DIR = Path(__file__).resolve().parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

# botgit reaches the old store for its clock as launcher.store.
import store  # noqa: E402


ENVIRONMENTS = {"test", "pre", "prod"}
TASK_TYPES = {"auto", "consultation", "debug", "requirement"}
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
MAX_IMAGES = 6
MAX_IMAGE_BYTES = 20 * 1024 * 1024
# Only these may carry a credential to the engine; everything else stays out.
PROVIDER_AUTH_ENV = frozenset({"GLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "HLJ_HPLUS_COOKIE", "HLJ_HPLUS_TOKEN"})
RESERVED_ENV = frozenset({"PATH", "HOME", "CODEX_HOME", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"})
# The names this process was started with, taken before any .env is read into it. For them the environment
# stands over the home's .env, so a key the page saves under one of them holds only until the panel restarts.
SHELL_ENV: frozenset[str] = frozenset(os.environ)
_AUTH_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
# Alias -> endpoint and credential variable. Each triage model names the
# provider it answers on; the file under the home may add or replace aliases.
DEFAULT_TRIAGE_PROVIDERS = {
    "dashscope": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "auth_env": "DASHSCOPE_API_KEY"},
    "zhipu": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "auth_env": "ZHIPU_API_KEY"},
    "minimax": {"base_url": "https://api.minimaxi.com/v1", "auth_env": "MINIMAX_API_KEY"},
    # Each of these takes the same request as the three above, at an address of its own that was built for it.
    "moonshot": {"base_url": "https://api.moonshot.cn/v1", "auth_env": "MOONSHOT_API_KEY"},
    "deepseek": {"base_url": "https://api.deepseek.com/v1", "auth_env": "DEEPSEEK_API_KEY"},
    "openai": {"base_url": "https://api.openai.com/v1", "auth_env": "OPENAI_API_KEY"},
    "anthropic": {"base_url": "https://api.anthropic.com/v1", "auth_env": "ANTHROPIC_API_KEY"},
    "google": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "auth_env": "GEMINI_API_KEY"},
    "xai": {"base_url": "https://api.x.ai/v1", "auth_env": "XAI_API_KEY"},
}
SLS_KEY_ENV = "AGENT_SCOPE_SLS_API_KEY"


def default_home() -> Path:
    return Path(os.environ.get("HLJ_HOME") or (Path.home() / ".hlj")).expanduser().resolve()


def load_env(path: Path) -> dict[str, str]:
    """Every key of a .env file. The first definition wins, as in the Worker."""
    try:
        lines = path.expanduser().read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        name, separator, value = line.partition("=")
        if separator:
            values.setdefault(name.strip(), value.strip().strip('"').strip("'"))
    return values


def _detected(home: Path) -> dict[str, str]:
    """What ./install.sh found on this machine, when it has run."""
    try:
        value = json.loads((home / "hlj-team" / "install-manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    detected = value.get("detected") if isinstance(value, dict) else None
    return {str(k): str(v) for k, v in detected.items()} if isinstance(detected, dict) else {}


def _is_file(value: str) -> bool:
    text = str(value or "").strip()
    return bool(text) and Path(text).expanduser().is_file()


def _resolve_bin(value: Any) -> str:
    """Resolve an absolute path or a PATH command to an executable path."""
    text = str(value or "").strip()
    if not text:
        return ""
    candidate = Path(text).expanduser()
    if candidate.is_file():
        return str(candidate)
    return shutil.which(text) or ""


def _choice_or(value: Any, choices: tuple[str, ...], default: str) -> str:
    text = str(value or "").strip().lower()
    return text if text in choices else default


def _int_or(value: Any, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float_or(value: Any, default: float) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def worker_config(home: Path | str | None = None, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Everything a Worker run needs, from the home's .env and install manifest.

    A value set in the process environment wins over the file. Nothing here
    reads a model or makes a choice: every missing value falls back to the
    same default the old configuration template carried.
    """
    home = Path(home or default_home()).expanduser().resolve()
    process = dict(os.environ if environ is None else environ)
    env = {**load_env(home / ".env"), **{key: value for key, value in process.items() if value}}
    detected = _detected(home)

    def pick(name: str, default: str = "") -> str:
        return str(env.get(name) or "").strip() or default

    data_dir = home / "hlj-team"
    providers = dict(DEFAULT_TRIAGE_PROVIDERS)
    try:
        extra = json.loads((data_dir / "triage-providers.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        extra = {}
    if isinstance(extra, dict):
        for alias, spec in extra.items():
            if isinstance(spec, dict):
                providers[str(alias)] = {"base_url": str(spec.get("base_url") or ""), "auth_env": str(spec.get("auth_env") or "")}

    # The manifest already prefers the environment, so it goes first; without an
    # install the environment and PATH are all there is.
    zcode_bin = str(detected.get("HLJ_ZCODE_BIN") or "") or _resolve_bin(pick("HLJ_ZCODE_BIN") or shutil.which("zcode") or "")
    zcode_node = str(detected.get("HLJ_ZCODE_NODE_BIN") or "") or _resolve_bin(pick("HLJ_ZCODE_NODE_BIN") or shutil.which("node") or "")
    return {
        "home": home,
        "data_dir": data_dir,
        "db": Path(pick("HLJ_DB_PATH", str(data_dir / "tasks.sqlite3"))).expanduser(),
        "work_root": Path(pick("HLJ_WORK_ROOT", str(data_dir / "work"))).expanduser(),
        "worker_home": Path(pick("HLJ_WORKER_HOME", str(data_dir / "worker-home"))).expanduser(),
        "codex_home": Path(pick("HLJ_CODEX_HOME", str(data_dir / "codex-home"))).expanduser(),
        "zcode_data_dir": Path(detected.get("HLJ_ZCODE_DATA_DIR") or pick("HLJ_ZCODE_DATA_DIR", str(data_dir / "zcode-data"))).expanduser(),
        "repository_root": Path(detected.get("HLJ_REPO_ROOT") or pick("HLJ_REPO_ROOT", str(home / "repos"))).expanduser(),
        "codex_bin": str(detected.get("HLJ_CODEX_BIN") or "") or pick("HLJ_CODEX_BIN") or shutil.which("codex") or "codex",
        "zcode_bin": zcode_bin,
        "zcode_node_bin": zcode_node,
        "model": pick("HLJ_WORKER_MODEL", "glm-5.3"),
        "fallback_base_url": pick("HLJ_FALLBACK_BASE_URL", "https://api.deepseek.com/v1").rstrip("/"),
        "fallback_model": pick("HLJ_FALLBACK_MODEL", "deepseek-chat"),
        "fallback_auth_env": pick("HLJ_FALLBACK_AUTH_ENV", "DEEPSEEK_API_KEY"),
        "timeout": _int_or(pick("HLJ_WORKER_TIMEOUT"), 2700),
        "auth_env_vars": [name for name in pick("HLJ_AUTH_ENV_VARS", "GLM_API_KEY,DEEPSEEK_API_KEY,HLJ_HPLUS_COOKIE,HLJ_HPLUS_TOKEN").split(",") if name.strip()],
        "hplus_base_url": pick("HLJ_HPLUS_BASE_URL", "https://admin.hunliji.com").rstrip("/"),
        "hplus_cookie_env": pick("HLJ_HPLUS_COOKIE_ENV", "HLJ_HPLUS_COOKIE"),
        "hplus_token_env": pick("HLJ_HPLUS_TOKEN_ENV", "HLJ_HPLUS_TOKEN"),
        # Independent review before a result is accepted; 0 (the default) switches it off.
        "supervisor_max_rounds": _int_or(pick("HLJ_SUPERVISOR_MAX_ROUNDS"), 0),
        # lenient (the default) only fails clear, serious problems and tidies the text.
        "supervisor_strictness": _choice_or(pick("HLJ_SUPERVISOR_STRICTNESS"), ("strict", "lenient"), "lenient"),
        # MCode escalation: an independent re-analysis when the reviewer is not confident.
        "mcode_bin": str(detected.get("HLJ_MCODE_BIN") or "") or _resolve_bin(pick("HLJ_MCODE_BIN") or shutil.which("mcode") or ""),
        "mcode_data_dir": pick("HLJ_MCODE_DATA_DIR"),
        "mcode_permission": _choice_or(pick("HLJ_MCODE_PERMISSION"), ("smart", "full", "off"), "smart"),
        "mcode_timeout": _int_or(pick("HLJ_MCODE_TIMEOUT"), 1800),
        "mcode_escalation": _choice_or(pick("HLJ_MCODE_ESCALATION"), ("auto", "on", "off"), "auto"),
        "escalation_threshold": _float_or(pick("HLJ_ESCALATION_CONFIDENCE_THRESHOLD"), 0.7),
        # Three-model localization: cheap models from different vendors name the
        # faulty code independently; auto only runs it when a credential is configured.
        "triage_mode": _choice_or(pick("HLJ_TRIAGE_MODE"), ("off", "auto", "on"), "auto"),
        "triage_base_url": (pick("HLJ_TRIAGE_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/"),
        "triage_auth_env": pick("HLJ_TRIAGE_AUTH_ENV", "DASHSCOPE_API_KEY"),
        "triage_workers": pick("HLJ_TRIAGE_WORKERS"),
        "triage_providers": providers,
        "triage_judge_model": pick("HLJ_TRIAGE_JUDGE_MODEL"),
        "triage_timeout": _int_or(pick("HLJ_TRIAGE_TIMEOUT"), 120),
        # The pushed feedback text, rewritten by the judge model and re-checked.
        "publish_mode": _choice_or(pick("HLJ_PUBLISH_MODE"), ("off", "auto", "on"), "off"),
        "publish_model": pick("HLJ_PUBLISH_MODEL"),
        # Test hooks: a stub Worker and a shorter wait between restarts.
        "worker_script": Path(str(process.get("HLJ_WORKER_SCRIPT") or PLUGIN_DIR / "bin" / "worker.py")).expanduser(),
        "max_restarts": _int_or(process.get("HLJ_MAX_RESTARTS"), 2),
        "restart_delay": _float_or(process.get("HLJ_RESTART_DELAY"), 2.0),
    }


_CHILDREN: dict[int, subprocess.Popen] = {}


def track(process: subprocess.Popen) -> None:
    """Keep the handle of a process started here, so alive() can reap it once it ends."""
    _CHILDREN[process.pid] = process


def alive(pid: Any) -> bool:
    try:
        number = int(pid)
    except (TypeError, ValueError):
        return False
    child = _CHILDREN.get(number)
    if child is not None and child.poll() is not None:
        del _CHILDREN[number]
        return False
    if os.name == "nt":
        return _windows_alive(number)
    try:
        os.kill(number, 0)
    except OSError:
        return False
    return True


def _windows_alive(number: int) -> bool:
    """Whether a process is still running on Windows, without touching it.

    There is no signal 0 there: os.kill ends the process instead of only asking,
    so the handle is opened and its exit code read. A process that may not be
    opened is taken for alive: not knowing must never end a run.
    """
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(0x1000, False, number)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def collect_children() -> None:
    """Ask each process started here whether it has ended. One that has is waited for, so none is left behind."""
    for child in list(_CHILDREN.values()):
        child.poll()


def safe_images(config: dict[str, Any], raw_paths: Any) -> list[str]:
    """Screenshot paths a task may carry: real image files from this home's upload directory.

    An untrusted path in a request must not pull an arbitrary file into the Worker prompt.
    """
    if not isinstance(raw_paths, list):
        return []
    root = (Path(config["data_dir"]) / "attachments").resolve()
    accepted: list[str] = []
    for raw in raw_paths[:MAX_IMAGES]:
        text = str(raw or "").strip()
        if not text or "\x00" in text:
            continue
        try:
            source = Path(text).expanduser().resolve(strict=True)
            size = source.stat().st_size
        except OSError:
            continue
        if source.is_file() and source.is_relative_to(root) and source.suffix.lower() in IMAGE_EXTENSIONS and 0 < size <= MAX_IMAGE_BYTES and text not in accepted:
            accepted.append(text)
    return accepted


def _has_log_query_key(config: dict[str, Any]) -> bool:
    if str(os.environ.get(SLS_KEY_ENV) or "").strip() or load_env(Path(config["home"]) / ".env").get(SLS_KEY_ENV, "").strip():
        return True
    helper = PLUGIN_DIR / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_key.py"
    try:
        spec = importlib.util.spec_from_file_location("hlj_agent_scope_sls_key", helper)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return bool(module.read_key())
    except Exception:
        return False


def has_code_snapshots(root: Any) -> bool:
    """Whether the snapshot directory holds anything to read. An empty one, or one that holds
    nothing but its README, is the same as none: the Worker can only go by the logs."""
    text = str(root or "").strip()
    if not text:
        return False
    try:
        path = Path(text).expanduser()
        return path.is_dir() and any(child.is_dir() for child in path.iterdir())
    except OSError:
        return False


# What a warehouse connection needs before a query can run at all.
DWS_REQUIRED = ("HLJ_DWS_HOST", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")


def sources(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Which of the outside sources a locator can read right now: the logs, the warehouse copy, the code snapshot.

    Only whether each piece is configured is looked at, never what it holds; the answer names the variable that is
    missing and carries no credential. A source that is not there is a fault of ours, not a gap in what a colleague
    sent, and a locator is told so before it starts.
    """
    values = config.get("values") or {}
    missing = [name for name in DWS_REQUIRED if not str(values.get(name) or "").strip()]
    logs = _has_log_query_key(dict(config))
    code = has_code_snapshots(config.get("repository_root"))
    return [
        {"id": "sls", "name": "日志", "ok": logs, "why": "" if logs else f"本机没有日志查询密钥（{SLS_KEY_ENV}）"},
        {"id": "dws", "name": "数仓", "ok": not missing, "why": "" if not missing else "没有配置 " + "、".join(missing)},
        {"id": "code", "name": "代码快照", "ok": code, "why": "" if code else "这台机器上没有代码快照"},
    ]


def sources_line(config: Mapping[str, Any]) -> str:
    """One line for a locator's request: what it can read now, and what it must not try.

    A source that is down must not be searched and must not be written down as "no records found": that turns our
    own fault into a question the group is asked to answer.
    """
    rows = sources(config)
    good = [row["name"] for row in rows if row["ok"]]
    bad = [f"{row['name']}（{row['why']}）" for row in rows if not row["ok"]]
    if not bad:
        return "此刻能查的数据源都可用：日志、数仓、代码快照。"
    return (
        "此刻能用的数据源：" + ("、".join(good) or "一个都没有") + "；用不了：" + "、".join(bad) + "。"
        "用不了的不用去查，也别把它写成「查不到记录」：把它写进报告的 unavailable，缺口 missing 的 kind 写「工具不可用」，"
        "how 写怎么才能把它修好。"
    )


def readiness(config: dict[str, Any]) -> dict[str, Any]:
    """What to say before a question is sent: which engine will answer, and what is missing.

    No secret is read into the answer; each check only says whether a piece exists.
    """
    zcode_script = _is_file(str(config.get("zcode_bin") or "")) or bool(shutil.which(str(config.get("zcode_bin") or "")))
    zcode_node = _is_file(str(config.get("zcode_node_bin") or "")) or bool(shutil.which(str(config.get("zcode_node_bin") or "")))
    zcode_provider = _is_file(str(Path(config.get("zcode_data_dir") or "") / "provider_config.json")) or _is_file(str(os.environ.get("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE") or ""))
    zcode = zcode_script and zcode_node and zcode_provider
    codex = _is_file(str(config.get("codex_bin") or "")) or bool(shutil.which(str(config.get("codex_bin") or "")))
    # The Worker runs Codex with its own CODEX_HOME, so the user's own Codex login does not count.
    if codex and not _is_file(str(Path(config.get("codex_home") or "") / "config.toml")):
        codex = False
    problems: list[str] = []
    if zcode:
        engine = "zcode"
    elif codex:
        engine = "codex"
    else:
        engine = "none"
        if not zcode_script or not zcode_node:
            problems.append("ZCode 命令行或其 Node 没装好")
        else:
            problems.append("ZCode 还没有模型配置")
        problems.append("也没有可用的 Codex：跑 ./install.sh 后再试")
    warnings: list[str] = []
    if not has_code_snapshots(config.get("repository_root")):
        warnings.append("没有代码快照，这次只能依据日志")
    if not _has_log_query_key(config):
        warnings.append("本机没有日志查询密钥，排障查不了 SLS")
    return {"engine": engine, "ready": not problems, "problems": problems, "warnings": warnings}
