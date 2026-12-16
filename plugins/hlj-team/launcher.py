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


def ensure_dirs(config: dict[str, Any]) -> None:
    """The directories a run writes to, private to this user from the start."""
    worker_home = Path(config["worker_home"]).expanduser()
    paths = [Path(config["db"]).expanduser().parent, *(Path(config[key]).expanduser() for key in ("work_root", "worker_home", "codex_home", "zcode_data_dir")), worker_home / "tmp"]
    for path in paths:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def validated_auth_env(values: Any) -> list[str]:
    """The environment-variable names that may carry a credential to the engine."""
    if not isinstance(values, list):
        return []
    accepted = []
    for value in values:
        name = str(value).strip()
        if _AUTH_ENV_NAME.fullmatch(name) and name in PROVIDER_AUTH_ENV and name not in RESERVED_ENV:
            accepted.append(name)
    return sorted(set(accepted))


def worker_command(config: dict[str, Any], task_id: str, operation_id: str) -> list[str]:
    """The command that runs one task. The only place this is written."""
    script = Path(config.get("worker_script") or PLUGIN_DIR / "bin" / "worker.py")
    argv = [
        sys.executable,
        str(script),
        "--task-id", task_id,
        "--operation-id", operation_id,
        "--db", str(Path(config["db"]).expanduser().resolve()),
        "--work-root", str(Path(config["work_root"]).expanduser().resolve()),
        "--worker-home", str(Path(config["worker_home"]).expanduser().resolve()),
        "--codex-home", str(Path(config["codex_home"]).expanduser().resolve()),
        "--zcode-data-dir", str(Path(config["zcode_data_dir"]).expanduser().resolve()),
        "--plugin-dir", str(PLUGIN_DIR),
        "--repository-root", str(Path(config["repository_root"]).expanduser().resolve()),
        "--codex-bin", config["codex_bin"],
        "--zcode-bin", config["zcode_bin"],
        "--zcode-node-bin", config["zcode_node_bin"],
        "--model", config["model"],
        "--fallback-base-url", config["fallback_base_url"],
        "--fallback-model", config["fallback_model"],
        "--fallback-auth-env", config["fallback_auth_env"],
        "--timeout", str(max(60, min(int(config["timeout"]), 7200))),
    ]
    for name in validated_auth_env(config["auth_env_vars"]):
        argv.extend(["--auth-env", name])
    argv.extend(["--hplus-base-url", config["hplus_base_url"]])
    argv.extend(["--hplus-cookie-env", config["hplus_cookie_env"]])
    argv.extend(["--hplus-token-env", config["hplus_token_env"]])
    # No recipient group is ever named: the Worker keeps its result in the task record.
    argv.extend(["--home", str(Path(config["home"]).expanduser().resolve())])
    argv.extend(["--supervisor-max-rounds", str(max(0, min(int(config.get("supervisor_max_rounds", 0)), 2)))])
    argv.extend(["--supervisor-strictness", "strict" if config.get("supervisor_strictness") == "strict" else "lenient"])
    argv.extend(["--mcode-bin", str(config.get("mcode_bin", "") or "")])
    argv.extend(["--mcode-data-dir", str(config.get("mcode_data_dir", "") or "")])
    argv.extend(["--mcode-permission", _choice_or(config.get("mcode_permission"), ("smart", "full", "off"), "smart")])
    argv.extend(["--mcode-timeout", str(max(60, min(int(config.get("mcode_timeout", 1800)), 7200)))])
    argv.extend(["--mcode-escalation", _choice_or(config.get("mcode_escalation"), ("auto", "on", "off"), "auto")])
    argv.extend(["--escalation-threshold", str(_float_or(config.get("escalation_threshold"), 0.7))])
    argv.extend(["--triage-mode", _choice_or(config.get("triage_mode"), ("off", "auto", "on"), "auto")])
    argv.extend(["--triage-base-url", str(config.get("triage_base_url", "") or "")])
    argv.extend(["--triage-auth-env", str(config.get("triage_auth_env", "") or "DASHSCOPE_API_KEY")])
    argv.extend(["--triage-workers", str(config.get("triage_workers", "") or "")])
    argv.extend(["--triage-providers", json.dumps(config.get("triage_providers") or {}, ensure_ascii=False)])
    argv.extend(["--triage-judge-model", str(config.get("triage_judge_model", "") or "")])
    argv.extend(["--triage-timeout", str(max(10, min(int(config.get("triage_timeout", 120)), 600)))])
    argv.extend(["--publish-mode", _choice_or(config.get("publish_mode"), ("off", "auto", "on"), "off")])
    argv.extend(["--publish-model", str(config.get("publish_model", "") or "")])
    return argv


def supervisor_command(config: dict[str, Any], task_id: str, operation_id: str) -> list[str]:
    worker = worker_command(config, task_id, operation_id)
    # The supervisor restarts only a Worker that vanished; a handled failure
    # stays final and is never published twice.
    return [
        sys.executable, str(PLUGIN_DIR / "bin" / "supervisor.py"),
        "--max-restarts", str(max(0, int(config.get("max_restarts", 2)))),
        "--restart-delay", str(max(0.0, float(config.get("restart_delay", 2.0)))),
        "--task-id", task_id,
        "--operation-id", operation_id,
        "--db", str(Path(config["db"]).expanduser().resolve()),
        "--worker-script", worker[1],
        "--", *worker[2:],
    ]


def start(config: dict[str, Any], task_id: str, operation_id: str) -> dict[str, Any]:
    """Run a queued task under its supervisor, in a process group of its own.

    The log goes to a file rather than a terminal, so the run outlives whatever
    started it and its output can be read back later.
    """
    ensure_dirs(config)
    logs = Path(config["data_dir"]) / "logs"
    logs.mkdir(parents=True, exist_ok=True, mode=0o700)
    log = logs / f"{task_id}.log"
    with log.open("ab") as handle:
        try:
            os.chmod(log, 0o600)
        except OSError:
            pass
        handle.write(f"\n===== {store.beijing_now()} operation {operation_id[:8]} =====\n".encode("utf-8"))
        handle.flush()
        process = subprocess.Popen(
            supervisor_command(config, task_id, operation_id),
            stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
            cwd=str(Path(config["work_root"]).expanduser()), start_new_session=True,
        )
    # Until this process waits for it, a finished supervisor is a zombie that
    # still answers a liveness probe. Keeping the handle lets alive() reap it.
    _CHILDREN[process.pid] = process
    pid_file = logs / f"{task_id}.pid"
    pid_file.write_text(f"{process.pid}\n{operation_id}\n", encoding="utf-8")
    try:
        os.chmod(pid_file, 0o600)
    except OSError:
        pass
    return {"pid": process.pid, "log": str(log)}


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


def _supervisor_pid(config: dict[str, Any], task_id: str) -> int | None:
    try:
        return int((Path(config["data_dir"]) / "logs" / f"{task_id}.pid").read_text(encoding="utf-8").split()[0])
    except (OSError, IndexError, ValueError):
        return None


def supervisor_alive(config: dict[str, Any], task_id: str) -> bool:
    pid = _supervisor_pid(config, task_id)
    return pid is not None and alive(pid)


def _reporter_name() -> str:
    return str(os.environ.get("HLJ_REPORTER_NAME") or "").strip()[:64] or getpass.getuser()


def normalize_task_type(value: Any, question: str) -> str:
    """The task type comes only from a bracketed prefix a person wrote, or from the caller.

    Nothing here reads the question to guess whether it is an incident: that guess used to send
    "why is X like this" questions down the consultation path, where no log is ever read. Only an
    explicit ``[consultation]`` / ``[debug]`` / ``[requirement]`` prefix overrides the caller's value.
    """
    requested = str(value or "").strip().lower()
    text = str(question or "").strip().lower()
    explicit = (
        ("consultation", ("[consultation]", "[咨询]")),
        ("debug", ("[debug]", "[bugfix]", "[排障]")),
        ("requirement", ("[requirement]", "[需求]")),
    )
    for task_type, markers in explicit:
        if any(text.startswith(marker) for marker in markers):
            return task_type
    # "auto" is how a caller says "not chosen"; it is an investigation like an empty value, so
    # that the task never carries a type the Worker has to interpret.
    return "debug" if requested in ("", "auto") else requested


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


def validate_request(config: dict[str, Any], request: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """(the request to store, an error). Every limit is checked before a task exists."""
    question = str(request.get("question") or "").strip()
    if not question:
        return None, "question 不能为空。"
    if len(question) > 2000:
        return None, "question 最多 2000 个字符。"
    task_type = str(request.get("task_type") or "auto").strip().lower()
    if task_type not in TASK_TYPES:
        return None, "task_type 仅支持 auto、consultation、debug、requirement。"
    environment = str(request.get("environment") or "prod").strip().lower()
    service = str(request.get("service") or "general").strip()
    trace_id = str(request.get("trace_id") or "").strip()
    keyword = str(request.get("keyword") or "").strip()
    try:
        minutes = int(request.get("minutes", 60))
        limit = int(request.get("limit", 20))
    except (TypeError, ValueError):
        return None, "minutes 和 limit 必须是整数。"
    if environment not in ENVIRONMENTS:
        return None, "environment 仅支持 test、pre、prod。"
    if not service:
        return None, "service 不能为空。"
    if len(service) > 200 or len(trace_id) > 512 or len(keyword) > 500 or any("\x00" in value for value in (service, trace_id, keyword, question)):
        return None, "服务名最多 200 字符，traceId 最多 512 字符，关键字最多 500 字符，且不能包含 NUL。"
    if not 1 <= minutes <= 10080:
        return None, "minutes 必须在 1 到 10080（7 天）之间。"
    if not 1 <= limit <= 50:
        return None, "limit 必须在 1 到 50 之间。"
    image_paths = safe_images(config, request.get("image_paths"))
    value: dict[str, Any] = {
        "task_type": normalize_task_type(task_type, question),
        "environment": environment,
        "service": service,
        "trace_id": trace_id,
        "keyword": keyword,
        "minutes": minutes,
        "limit": limit,
        "question": question,
        # When the question was asked and by whom, for the Worker's prompt. The Worker anchors
        # its log search here when the words carry no time.
        "reported_at": store.beijing_now(),
        "reported_by": str(request.get("reported_by") or "").strip()[:64] or _reporter_name(),
    }
    if image_paths:
        value["image_paths"] = image_paths
    return value, None


def create_task(config: dict[str, Any], request: dict[str, Any], operation_id: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    value, error = validate_request(config, request)
    if value is None or error:
        return None, error
    # A task that names no chat cannot match any recipient group, so the Worker keeps its result.
    identity = {"platform": "panel", "chat_id": "panel", "chat_type": "dm", "user_id": _reporter_name()}
    operation_id = operation_id or uuid.uuid4().hex
    try:
        created = store.create_task(config["db"], identity, value, operation_id=operation_id)
    except Exception as exc:  # the database may be locked or unreadable; the type is all we report
        return None, f"任务记录创建失败：{type(exc).__name__}"
    return {"id": created["id"], "operation_id": operation_id, "request": value}, None


def dispatch(config: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """Create a task and run it. A task that could not be started is marked failed, never left queued."""
    operation_id = uuid.uuid4().hex
    created, error = create_task(config, request, operation_id)
    if created is None:
        return {"ok": False, "error": error}
    try:
        started = start(config, created["id"], operation_id)
    except OSError as exc:
        store.fail_task(config["db"], created["id"], operation_id, "DISPATCH_FAILED", f"Worker 进程未能启动：{type(exc).__name__}")
        return {"ok": False, "task_id": created["id"], "error": f"Worker 进程未能启动：{type(exc).__name__}"}
    return {"ok": True, "task_id": created["id"], "status": "queued", "pid": started["pid"]}


def queue_followup(config: dict[str, Any], task_id: str, question: str) -> dict[str, Any]:
    """Ask the same session a further question once a task has finished."""
    target_id = str(task_id or "").strip()
    text = str(question or "").strip()
    if not target_id or not text:
        return {"ok": False, "error": "task_id 和 question 均为必填。"}
    if len(text) > 2000:
        return {"ok": False, "error": "追问最多 2000 个字符。"}
    task = store.get_task(config["db"], target_id)
    if not task:
        return {"ok": False, "error": "没有找到该任务。"}
    operation_id = uuid.uuid4().hex
    if not store.queue_followup(config["db"], target_id, operation_id, text):
        return {"ok": False, "error": "任务正在运行，或没有可恢复的分析会话。"}
    try:
        started = start(config, target_id, operation_id)
    except OSError as exc:
        store.fail_task(config["db"], target_id, operation_id, "DISPATCH_FAILED", f"Worker 进程未能启动：{type(exc).__name__}")
        return {"ok": False, "task_id": target_id, "error": f"Worker 进程未能启动：{type(exc).__name__}"}
    return {"ok": True, "task_id": target_id, "status": "queued", "pid": started["pid"]}


def restart(config: dict[str, Any], task_id: str) -> dict[str, Any]:
    """Start a Worker again for a task whose process is gone (a reboot, a killed supervisor)."""
    task = store.get_task(config["db"], str(task_id or "").strip())
    if not task:
        return {"ok": False, "error": "没有找到该任务。"}
    if task.get("status") != "running":
        return {"ok": False, "error": "只有运行中的任务可以重新启动。"}
    if alive(task.get("worker_pid")) or supervisor_alive(config, task["id"]):
        return {"ok": False, "error": "Worker 进程还在运行。"}
    if not store.requeue_crashed_worker(config["db"], task["id"], task["operation_id"], "Worker 进程已离线，正在重新启动。"):
        return {"ok": False, "error": "任务状态已变化，未重新启动。"}
    try:
        started = start(config, task["id"], task["operation_id"])
    except OSError as exc:
        store.fail_task(config["db"], task["id"], task["operation_id"], "DISPATCH_FAILED", f"Worker 进程未能启动：{type(exc).__name__}")
        return {"ok": False, "task_id": task["id"], "error": f"Worker 进程未能启动：{type(exc).__name__}"}
    return {"ok": True, "task_id": task["id"], "status": "queued", "pid": started["pid"]}


def stop(config: dict[str, Any], task_id: str) -> dict[str, Any]:
    """End a running task: its whole process group goes, and the task is recorded as cancelled.

    The supervisor was started in a session of its own, so one signal reaches it, the
    Worker and whatever the Worker started.
    """
    task = store.get_task(config["db"], str(task_id or "").strip())
    if not task:
        return {"ok": False, "error": "没有找到该任务。"}
    if task.get("status") != "running":
        return {"ok": False, "error": "任务已经结束。"}
    pid = _supervisor_pid(config, task["id"])
    if pid:
        for signum in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, signum)
            except OSError:
                break
            for _ in range(50):
                if not alive(task.get("worker_pid")) and not alive(pid):
                    break
                time.sleep(0.1)
    if store.get_task(config["db"], task["id"])["status"] == "running":
        store.fail_task(config["db"], task["id"], task["operation_id"], "CANCELLED", "任务已被停止。")
    return {"ok": True, "task_id": task["id"], "status": "failed"}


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
