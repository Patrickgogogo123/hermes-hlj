"""WeCom Router/Worker plugin for read-only SLS investigations."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any
from urllib import request as urlrequest

from . import clues
from . import store


_PLUGIN_DIR = Path(__file__).resolve().parent
_ENVIRONMENTS = {"test", "pre", "prod"}
_AUTH_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
_MAX_IMAGES = 6
_MAX_IMAGE_BYTES = 20 * 1024 * 1024
_IMAGE_HINT_PATTERNS = (
    re.compile(r"\[Image attached at:\s*([^\]]+)\]"),
    re.compile(r"image_url:\s*([^\s\]~]+)"),
)
_TURN_IMAGES: dict[str, list[str]] = {}
_ROUTER_INTENT_CONTEXT = (
    "企业微信反馈群里的消息默认都是要处理的问题：只要消息在说某个功能用不了、结果不对、看不懂、或者想要一个改进，"
    "就把原话原样交给 team_dispatch，由后台 Worker 去查。不要自己先判断它是故障、规则还是需求——"
    "这由 Worker 查过日志和代码之后来定。"
    "如果本轮消息附带了截图（[Image attached at: ...]），一并把路径传给 team_dispatch 的 image_paths；"
    "只有截图没有文字时也派单。"
    "只有两种情况不派单：一是消息明确不是在说问题（寒暄、表情、确认收到、对上一条回复的致谢）；"
    "二是用户在问一个已经有结论的任务的进展，这时用 team_task 查状态。"
    "拿不准是不是问题时，按问题处理，派单。"
    "历史上下文只用于解析明确的指代，不得把新消息自动继承成上一条 Worker 任务。"
)


def _message_text(user_message: Any) -> str:
    if isinstance(user_message, str):
        return user_message
    if isinstance(user_message, list):
        parts = [str(block.get("text") or "") for block in user_message if isinstance(block, dict) and block.get("type") == "text"]
        return "\n".join(parts)
    return ""


def _extract_image_hints(text: str) -> list[str]:
    found: list[str] = []
    for pattern in _IMAGE_HINT_PATTERNS:
        for match in pattern.finditer(text or ""):
            raw = match.group(1).strip().strip('"').strip("'")
            if raw and raw not in found:
                found.append(raw)
    return found


def _image_cache_roots(hermes_home: Path) -> tuple[Path, ...]:
    base = hermes_home.expanduser().resolve()
    return ((base / "cache" / "images").resolve(), (base / "image_cache").resolve())


def _safe_cached_images(raw_paths: list[str], hermes_home: Path) -> list[str]:
    roots = _image_cache_roots(hermes_home)
    accepted: list[str] = []
    for raw in raw_paths:
        text = str(raw or "").strip()
        if not text or "\x00" in text:
            continue
        try:
            candidate = Path(text).expanduser().resolve(strict=True)
        except OSError:
            continue
        if not candidate.is_file() or candidate.suffix.lower() not in _IMAGE_EXTS:
            continue
        if not any(candidate.is_relative_to(root) for root in roots):
            continue
        try:
            size = candidate.stat().st_size
        except OSError:
            continue
        if size <= 0 or size > _MAX_IMAGE_BYTES:
            continue
        resolved = str(candidate)
        if resolved not in accepted:
            accepted.append(resolved)
        if len(accepted) >= _MAX_IMAGES:
            break
    return accepted


def _turn_image_key(identity: dict[str, str] | None, session_id: str | None = None) -> str:
    if identity:
        return f"{identity['platform']}:{identity['chat_id']}:{identity['user_id']}"
    return str(session_id or "")


def _remember_turn_images(kwargs: dict[str, Any]) -> None:
    if str(kwargs.get("platform") or "").lower() not in {"wecom", "wecom_callback"}:
        return
    identity, _ = _identity()
    key = _turn_image_key(identity, str(kwargs.get("session_id") or ""))
    if not key:
        return
    text = _message_text(kwargs.get("user_message"))
    paths = _safe_cached_images(_extract_image_hints(text), _hermes_home())
    if paths:
        _TURN_IMAGES[key] = paths
        if len(_TURN_IMAGES) > 64:
            _TURN_IMAGES.pop(next(iter(_TURN_IMAGES)))
    else:
        _TURN_IMAGES.pop(key, None)


def _response_policy(ctx) -> dict[str, Any]:
    """Load the optional WeCom response policy from plugin settings."""
    value = ctx.get_config("response_policy", {})
    return value if isinstance(value, dict) else {}


def _response_context(ctx) -> dict[str, str]:
    """Return the current sender and the configured public reply mode."""
    identity, _ = _identity()
    if not identity:
        return {"mode": "full", "role": "unknown", "user_id": "", "chat_id": ""}
    policy = _response_policy(ctx)
    full_ids = {str(v).strip() for v in policy.get("full_answer_user_ids", []) if str(v).strip()}
    feedback_groups = {str(v).strip() for v in policy.get("feedback_group_ids", []) if str(v).strip()}
    if identity["user_id"] in full_ids and identity["chat_id"] not in feedback_groups:
        return {"mode": "full", "role": "full_answer", "user_id": identity["user_id"], "chat_id": identity["chat_id"]}
    return {"mode": "rewrite", "role": "consultation_or_bugfix", "user_id": identity["user_id"], "chat_id": identity["chat_id"]}


def _response_policy_prompt(ctx, **kwargs: Any) -> dict[str, str] | None:
    """Tell the router how much of the worker report belongs in the WeCom reply.

    The full worker result remains in the task/session history. This hook only controls
    the reply wording shown to the current WeCom sender.
    """
    if str(kwargs.get("platform") or "").lower() not in {"wecom", "wecom_callback"}:
        return None
    info = _response_context(ctx)
    audience = "当前发送者属于已登记的研发/排障成员，保留完整技术回复。" if info["mode"] == "full" else "反馈群只保留简短回复，完整报告由 Worker 发到研发群。"
    return {"context": _ROUTER_INTENT_CONTEXT + audience}


def _deliver_worker_result(ctx, **kwargs: Any) -> dict[str, str] | None:
    """Answer a Worker completion notice with the validated summary itself, and skip the model turn.

    When a Worker finishes, Hermes feeds its last output lines back as a new user
    message. Left to the Router model, that turn re-writes a summary that has
    already been checked and published; so the turn is vetoed and the stored
    text goes out as is.
    """
    if str(kwargs.get("platform") or "").lower() not in {"wecom", "wecom_callback"}:
        return None
    message = kwargs.get("user_message")
    if not isinstance(message, str):
        return None
    receipt = clues.parse_receipt(message)
    if not receipt:
        return None
    task = store.get_task(_worker_config(ctx)["db"], receipt[0])
    if not task:
        return None
    identity, error = _identity()
    if error or not _allowed(task, identity):
        return None
    text = clues.user_facing_result(task)
    return {"action": "block", "message": text} if text else None


def _before_llm_call(ctx, **kwargs: Any) -> dict[str, Any] | None:
    delivered = _deliver_worker_result(ctx, **kwargs)
    if delivered:
        return delivered
    _remember_turn_images(kwargs)
    return _response_policy_prompt(ctx, **kwargs)


def _rewrite_feedback_output(ctx, response_text: str = "", platform: str = "", **_: Any) -> str | None:
    """Hard-stop technical report leakage in the feedback group."""
    if str(platform or "").lower() not in {"wecom", "wecom_callback"}:
        return None
    identity, _ = _identity()
    policy = _response_policy(ctx)
    feedback = {str(v).strip() for v in (policy.get("feedback_group_ids") or [])}
    if not identity or identity.get("chat_id") not in feedback:
        return None
    text = str(response_text or "").strip()
    markers = ("sls", "trace", "调用链", "代码路径", "根因", "worker", "日志证据", "文件:", "行号")
    if sum(marker.lower() in text.lower() for marker in markers) >= 2:
        return "已判断为 bugfix，已经帮你联系研发处理，完整分析会同步到研发群。"
    return None


def _send_feedback_notice(ctx, policy: dict[str, Any], identity: dict[str, str], task_id: str) -> None:
    """Send a short acceptance notice when the question came from another WeCom chat."""
    target = str(policy.get("feedback_group_ids", [""])[0] if policy.get("feedback_group_ids") else "").strip()
    if not target or identity.get("chat_id") == target:
        return
    message = f"已受理任务 {task_id}，正在后台处理，完整分析完成后会同步到研发群。"
    webhook = _configured_webhook("HLJ_FEEDBACK_WEBHOOK_URL")
    if webhook:
        payload = {"msgtype": "markdown", "markdown": {"content": message}}
        try:
            req = urlrequest.Request(
                webhook,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlrequest.urlopen(req, timeout=20):
                return
        except Exception:
            pass
    hermes_bin = shutil.which("hermes") or str(_hermes_home() / "bin" / "hermes")
    if not Path(hermes_bin).is_file():
        return
    try:
        subprocess.run(
            [hermes_bin, "send", "--to", f"wecom:{target}", "--quiet", message],
            env=dict(os.environ), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=20, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _hermes_home() -> Path:
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home()).expanduser().resolve()
    except Exception:
        return (Path.home() / ".hermes").resolve()


def _resolve_bin(value: Any) -> str:
    """Resolve an absolute path or a PATH command to an executable path."""
    text = str(value or "").strip()
    if not text:
        return ""
    candidate = Path(text).expanduser()
    if candidate.is_file():
        return str(candidate)
    return shutil.which(text) or ""


def _env_or(name: str, default: str = "") -> str:
    return str(os.environ.get(name) or "").strip() or default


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


_ENV_CACHE: dict[str, tuple[tuple[int, int], dict[str, str]]] = {}


def _env_values() -> dict[str, str]:
    """Every key of the Hermes .env, parsed once per (mtime, size)."""
    path = _hermes_home() / ".env"
    try:
        stat = path.stat()
    except OSError:
        return {}
    key = str(path)
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _ENV_CACHE.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in lines:
        name, separator, raw = line.partition("=")
        if separator:
            values.setdefault(name.strip(), raw.strip().strip('"').strip("'"))
    if len(_ENV_CACHE) > 4:
        _ENV_CACHE.clear()
    _ENV_CACHE[key] = (stamp, values)
    return values


def _configured_webhook(name: str) -> str:
    value = str(os.environ.get(name) or "").strip()
    if value:
        return value
    return _env_values().get(name, "")


def _worker_config(ctx) -> dict[str, Any]:
    data_dir = _hermes_home() / "hlj-team"
    configured_codex = str(ctx.get_config("worker.codex_bin", "") or "").strip()
    configured_zcode = str(ctx.get_config("worker.zcode_bin", "") or "").strip()
    configured_zcode_node = str(ctx.get_config("worker.zcode_node_bin", "") or "").strip()
    configured_mcode = str(ctx.get_config("worker.mcode_bin", "") or "").strip()
    default_repository = _env_or("HLJ_REPO_ROOT", str(_hermes_home() / "repos"))
    return {
        "data_dir": data_dir,
        "db": Path(str(ctx.get_config("worker.database", data_dir / "tasks.sqlite3"))).expanduser(),
        "work_root": Path(str(ctx.get_config("worker.workspace_root", data_dir / "work"))).expanduser(),
        "worker_home": Path(str(ctx.get_config("worker.home", data_dir / "worker-home"))).expanduser(),
        "codex_home": Path(str(ctx.get_config("worker.codex_home", data_dir / "codex-home"))).expanduser(),
        "zcode_data_dir": Path(str(ctx.get_config("worker.zcode_data_dir", data_dir / "zcode-data"))).expanduser(),
        "repository_root": Path(str(ctx.get_config("worker.repository_root", default_repository))).expanduser(),
        "codex_bin": configured_codex or _env_or("HLJ_CODEX_BIN") or shutil.which("codex") or "codex",
        "zcode_bin": configured_zcode or _resolve_bin(_env_or("HLJ_ZCODE_BIN") or shutil.which("zcode") or ""),
        "zcode_node_bin": configured_zcode_node or _resolve_bin(_env_or("HLJ_ZCODE_NODE_BIN") or shutil.which("node") or ""),
        "hermes_bin": str(ctx.get_config("worker.hermes_bin", "") or "").strip(),
        "model": str(ctx.get_config("worker.model", "glm-5.3") or "glm-5.3").strip(),
        "fallback_base_url": str(ctx.get_config("worker.fallback_base_url", "https://api.deepseek.com/v1") or "").strip(),
        "fallback_model": str(ctx.get_config("worker.fallback_model", "deepseek-chat") or "deepseek-chat").strip(),
        "fallback_auth_env": str(ctx.get_config("worker.fallback_auth_env", "DEEPSEEK_API_KEY") or "DEEPSEEK_API_KEY").strip(),
        "timeout": int(ctx.get_config("worker.timeout_seconds", 2700) or 2700),
        "auth_env_vars": ctx.get_config("worker.auth_env_vars", []) or [],
        "hplus_base_url": str(ctx.get_config("worker.hplus_base_url", "https://admin.hunliji.com") or "https://admin.hunliji.com").strip().rstrip("/"),
        "hplus_cookie_env": str(ctx.get_config("worker.hplus_cookie_env", "HLJ_HPLUS_COOKIE") or "HLJ_HPLUS_COOKIE").strip(),
        "hplus_token_env": str(ctx.get_config("worker.hplus_token_env", "HLJ_HPLUS_TOKEN") or "HLJ_HPLUS_TOKEN").strip(),
        # Independent review before anything is published; 0 (the default) switches it off.
        "supervisor_max_rounds": int(ctx.get_config("worker.supervisor_max_rounds", 0) if ctx.get_config("worker.supervisor_max_rounds", 0) is not None else 0),
        # lenient (the default) only fails clear, serious problems and tidies the text the asker sees.
        "supervisor_strictness": str(ctx.get_config("worker.supervisor_strictness", "lenient") or "lenient"),
        # MCode escalation: an independent re-analysis when the reviewer is not confident.
        "mcode_bin": configured_mcode or _resolve_bin(_env_or("HLJ_MCODE_BIN") or shutil.which("mcode") or ""),
        "mcode_data_dir": str(ctx.get_config("worker.mcode_data_dir", "") or _env_or("HLJ_MCODE_DATA_DIR") or "").strip(),
        "mcode_permission": _choice_or(ctx.get_config("worker.mcode_permission", "") or _env_or("HLJ_MCODE_PERMISSION"), ("smart", "full", "off"), "smart"),
        "mcode_timeout": _int_or(ctx.get_config("worker.mcode_timeout", "") or _env_or("HLJ_MCODE_TIMEOUT"), 1800),
        "mcode_escalation": _choice_or(ctx.get_config("worker.mcode_escalation", "") or _env_or("HLJ_MCODE_ESCALATION"), ("auto", "on", "off"), "auto"),
        "escalation_threshold": _float_or(ctx.get_config("worker.escalation_confidence_threshold", "") or _env_or("HLJ_ESCALATION_CONFIDENCE_THRESHOLD"), 0.7),
        # Three-model localization: cheap models from different vendors name the
        # faulty code independently, and a judge model arbitrates when they differ.
        # auto only runs it when a credential is configured.
        "triage_mode": _choice_or(ctx.get_config("worker.triage_mode", "") or _env_or("HLJ_TRIAGE_MODE"), ("off", "auto", "on"), "auto"),
        "triage_base_url": str(ctx.get_config("worker.triage_base_url", "") or _env_or("HLJ_TRIAGE_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1").strip().rstrip("/"),
        "triage_auth_env": str(ctx.get_config("worker.triage_auth_env", "") or _env_or("HLJ_TRIAGE_AUTH_ENV") or "DASHSCOPE_API_KEY").strip(),
        "triage_workers": str(ctx.get_config("worker.triage_workers", "") or _env_or("HLJ_TRIAGE_WORKERS") or "").strip(),
        # Alias -> endpoint and credential variable. The three models may live on
        # different platforms, so each one names the provider it answers on.
        "triage_providers": ctx.get_config("worker.triage_providers", {}) or {},
        "triage_judge_model": str(ctx.get_config("worker.triage_judge_model", "") or _env_or("HLJ_TRIAGE_JUDGE_MODEL") or "").strip(),
        "triage_timeout": _int_or(ctx.get_config("worker.triage_timeout", "") or _env_or("HLJ_TRIAGE_TIMEOUT"), 120),
        # WeCom window: a vision model reads the messages; the picture is not kept.
        "screen_mode": _choice_or(ctx.get_config("worker.screen_mode", "") or _env_or("HLJ_SCREEN_MODE"), ("off", "auto", "on"), "off"),
        "screen_app": str(ctx.get_config("worker.screen_app", "") or _env_or("HLJ_SCREEN_APP") or "").strip(),
        "screen_model": str(ctx.get_config("worker.screen_model", "") or _env_or("HLJ_SCREEN_MODEL") or "").strip(),
        "screen_fallback_models": str(ctx.get_config("worker.screen_fallback_models", "") or _env_or("HLJ_SCREEN_FALLBACK_MODELS") or "").strip(),
        # The pushed feedback text, rewritten by the judge model and re-checked.
        "publish_mode": _choice_or(ctx.get_config("worker.publish_mode", "") or _env_or("HLJ_PUBLISH_MODE"), ("off", "auto", "on"), "off"),
        "publish_model": str(ctx.get_config("worker.publish_model", "") or _env_or("HLJ_PUBLISH_MODEL") or "").strip(),
        "response_policy": _response_policy(ctx),
    }


def _identity() -> tuple[dict[str, str] | None, str | None]:
    try:
        from gateway.session_context import get_session_env
    except Exception:
        return None, "当前环境没有 Hermes 会话身份，已拒绝派发。"

    identity = {
        "platform": str(get_session_env("HERMES_SESSION_PLATFORM", "") or "").strip().lower(),
        "chat_id": str(get_session_env("HERMES_SESSION_CHAT_ID", "") or "").strip(),
        "chat_type": str(get_session_env("HERMES_SESSION_CHAT_TYPE", "") or "").strip().lower(),
        "user_id": str(
            get_session_env("HERMES_SESSION_USER_ID", "")
            or get_session_env("HERMES_SESSION_USER_ID_ALT", "")
            or ""
        ).strip(),
    }
    if identity["platform"] not in {"wecom", "wecom_callback"}:
        return None, "此工具只接受 WeCom 会话中的请求。"
    if not all(identity.values()):
        return None, "缺少稳定的 WeCom 群、会话或用户标识，已拒绝操作。"
    if identity["chat_type"] not in {"group", "dm"}:
        return None, "无法确认这是 WeCom 群聊还是单聊，已拒绝操作。"
    return identity, None


def _allowed(task: dict[str, Any], identity: dict[str, str]) -> bool:
    if (task["platform"], task["chat_id"], task["chat_type"]) != (
        identity["platform"], identity["chat_id"], identity["chat_type"]
    ):
        return False
    # Group tasks are deliberately shared with the same WeCom group: the work and
    # completion notice already appear in that group. Direct messages stay private.
    return task["chat_type"] == "group" or task["requester_id"] == identity["user_id"]


def _json_result(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False)


def _normalize_task_type(value: Any, question: str) -> str:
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
    # "auto" is how the tool says "not chosen"; it is an investigation like an empty value, so
    # that the task never carries a type the Worker has to interpret.
    return "debug" if requested in ("", "auto") else requested


def _parse_terminal_result(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {"error": "terminal returned an unsupported result"}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {"output": raw}
    except json.JSONDecodeError:
        return {"output": raw}


def _worker_pid_alive(task: dict[str, Any]) -> bool:
    """Check whether the PID recorded for a running task still exists."""
    if str(task.get("status") or "") != "running":
        return False
    try:
        os.kill(int(task.get("worker_pid") or 0), 0)
    except (OSError, TypeError, ValueError):
        return False
    return True


def _start_worker(ctx, config: dict[str, Any], task_id: str, operation_id: str, session_id: str) -> tuple[bool, str | None, str]:
    script = _PLUGIN_DIR / "bin" / "worker.py"
    supervisor = _PLUGIN_DIR / "bin" / "supervisor.py"
    paths = (config["db"], config["work_root"], config["worker_home"], config["codex_home"], config["zcode_data_dir"])
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700) if path == config["db"] else path.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(path.parent if path == config["db"] else path, 0o700)
        except OSError:
            pass

    argv = [
        sys.executable,
        str(script),
        "--task-id", task_id,
        "--operation-id", operation_id,
        "--db", str(config["db"].resolve()),
        "--work-root", str(config["work_root"].resolve()),
        "--worker-home", str(config["worker_home"].resolve()),
        "--codex-home", str(config["codex_home"].resolve()),
        "--zcode-data-dir", str(config["zcode_data_dir"].resolve()),
        "--plugin-dir", str(_PLUGIN_DIR),
        "--repository-root", str(config["repository_root"].resolve()),
        "--codex-bin", config["codex_bin"],
        "--zcode-bin", config["zcode_bin"],
        "--zcode-node-bin", config["zcode_node_bin"],
        "--model", config["model"],
        "--fallback-base-url", config["fallback_base_url"],
        "--fallback-model", config["fallback_model"],
        "--fallback-auth-env", config["fallback_auth_env"],
        "--timeout", str(max(60, min(config["timeout"], 7200))),
    ]
    for name in _validated_auth_env(config["auth_env_vars"]):
        argv.extend(["--auth-env", name])
    argv.extend(["--hplus-base-url", config["hplus_base_url"]])
    argv.extend(["--hplus-cookie-env", config["hplus_cookie_env"]])
    argv.extend(["--hplus-token-env", config["hplus_token_env"]])
    response_policy = config.get("response_policy") or {}
    deep_target = str(response_policy.get("deep_analysis_group_id") or "").strip()
    if deep_target:
        argv.extend(["--deep-report-target", deep_target])
    feedback_targets = response_policy.get("feedback_group_ids") or []
    feedback_target = str(feedback_targets[0] if feedback_targets else "").strip()
    if feedback_target:
        argv.extend(["--feedback-group-id", feedback_target])
    if config.get("hermes_bin"):
        argv.extend(["--hermes-bin", str(config["hermes_bin"])])
    argv.extend(["--hermes-home", str(_hermes_home())])
    argv.extend(["--supervisor-max-rounds", str(max(0, min(int(config.get("supervisor_max_rounds", 0)), 2)))])
    argv.extend(["--supervisor-strictness", "strict" if config.get("supervisor_strictness") == "strict" else "lenient"])
    argv.extend(["--mcode-bin", str(config.get("mcode_bin", "") or "")])
    argv.extend(["--mcode-data-dir", str(config.get("mcode_data_dir", "") or "")])
    argv.extend(["--mcode-permission", _choice_or(config.get("mcode_permission"), ("smart", "full", "off"), "smart")])
    argv.extend(["--mcode-timeout", str(max(60, min(_int_or(config.get("mcode_timeout"), 1800), 7200)))])
    argv.extend(["--mcode-escalation", _choice_or(config.get("mcode_escalation"), ("auto", "on", "off"), "auto")])
    argv.extend(["--escalation-threshold", str(_float_or(config.get("escalation_threshold"), 0.7))])
    argv.extend(["--triage-mode", _choice_or(config.get("triage_mode"), ("off", "auto", "on"), "auto")])
    argv.extend(["--triage-base-url", str(config.get("triage_base_url", "") or "")])
    argv.extend(["--triage-auth-env", str(config.get("triage_auth_env", "") or "DASHSCOPE_API_KEY")])
    argv.extend(["--triage-workers", str(config.get("triage_workers", "") or "")])
    argv.extend(["--triage-providers", json.dumps(config.get("triage_providers") or {}, ensure_ascii=False)])
    argv.extend(["--triage-judge-model", str(config.get("triage_judge_model", "") or "")])
    argv.extend(["--triage-timeout", str(max(10, min(_int_or(config.get("triage_timeout"), 120), 600)))])
    argv.extend(["--screen-mode", _choice_or(config.get("screen_mode"), ("off", "auto", "on"), "off")])
    argv.extend(["--screen-app", str(config.get("screen_app", "") or "")])
    argv.extend(["--screen-model", str(config.get("screen_model", "") or "")])
    argv.extend(["--screen-fallback-models", str(config.get("screen_fallback_models", "") or "")])
    argv.extend(["--publish-mode", _choice_or(config.get("publish_mode"), ("off", "auto", "on"), "off")])
    argv.extend(["--publish-model", str(config.get("publish_model", "") or "")])
    for user_id in response_policy.get("full_answer_user_ids", []) or []:
        if str(user_id).strip():
            argv.extend(["--full-answer-user-id", str(user_id).strip()])

    try:
        from gateway.session_context import async_delivery_supported

        if not async_delivery_supported():
            return False, None, "当前 WeCom 会话不支持后台完成通知，任务未启动。"
    except Exception:
        return False, None, "无法确认后台完成通知能力，任务未启动。"

    # The terminal backend owns a persistent supervisor. It restarts only an
    # unexpectedly vanished Worker; handled Worker failures stay final and are
    # never published twice.
    supervisor_argv = [
        sys.executable,
        str(supervisor),
        "--max-restarts", "2",
        "--task-id", task_id,
        "--operation-id", operation_id,
        "--db", str(config["db"].resolve()),
        "--worker-script", str(script),
        "--",
        *argv[2:],
    ]
    command = shlex.join(supervisor_argv)
    try:
        raw = ctx.dispatch_tool(
            "terminal",
            {
                "command": command,
                "background": True,
                "notify": not bool(_configured_webhook("HLJ_FEEDBACK_WEBHOOK_URL")),
                "persist_on_release": True,
                "timeout": max(60, min(config["timeout"], 7200)),
                "workdir": str(config["work_root"].resolve()),
            },
            task_id=task_id,
            session_id=session_id or None,
        )
    except Exception as exc:
        return False, None, f"Hermes terminal 启动失败：{type(exc).__name__}"

    result = _parse_terminal_result(raw)
    terminal_session = result.get("session_id") or result.get("sessionId")
    if result.get("error") or not terminal_session:
        message = str(result.get("error") or result.get("output") or "未返回后台 session_id")
        return False, None, f"后台任务未确认启动：{message[:400]}"
    return True, str(terminal_session), ""


def _validated_auth_env(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    provider_auth_names = {"GLM_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "HLJ_HPLUS_COOKIE", "HLJ_HPLUS_TOKEN"}
    accepted = []
    for value in values:
        name = str(value).strip()
        if (
            _AUTH_ENV_NAME.fullmatch(name)
            and name in provider_auth_names
            and not name.startswith("HERMES_")
            and name not in {"PATH", "HOME", "CODEX_HOME", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
        ):
            accepted.append(name)
    return sorted(set(accepted))


def _reporter_name() -> str:
    """The display name of whoever sent the message, when Hermes has one."""
    try:
        from gateway.session_context import get_session_env
    except Exception:
        return ""
    return str(get_session_env("HERMES_SESSION_USER_NAME", "") or "").strip()[:64]


def _task_schema() -> dict[str, Any]:
    return {
        "name": "team_task",
        "description": "查看同一 WeCom 会话内的任务状态、结果或错误。",
        "parameters": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "team_dispatch 返回的任务编号"},
            },
            "required": ["task_id"],
            "additionalProperties": False,
        },
    }


def register(ctx) -> None:
    config = _worker_config(ctx)
    ctx.register_hook("pre_llm_call", lambda **kwargs: _before_llm_call(ctx, **kwargs))
    ctx.register_hook("transform_llm_output", lambda **kwargs: _rewrite_feedback_output(ctx, **kwargs))

    def team_dispatch(args: dict[str, Any], task_id: str | None = None, session_id: str | None = None, **_kw) -> str:
        identity, error = _identity()
        if error:
            return _json_result({"ok": False, "error": error})
        question = str(args.get("question") or "").strip()
        raw_images: list[str] = []
        if isinstance(args.get("image_paths"), list):
            raw_images.extend(str(item) for item in args["image_paths"] if item)
        raw_images.extend(_extract_image_hints(question))
        turn_key = _turn_image_key(identity, session_id)
        if turn_key and turn_key in _TURN_IMAGES:
            raw_images.extend(_TURN_IMAGES[turn_key])
        image_paths = _safe_cached_images(raw_images, _hermes_home())
        if not question and image_paths:
            question = "（仅截图，无文字）"
        task_type = _normalize_task_type(args.get("task_type"), question)
        if task_type not in {"auto", "consultation", "debug", "requirement"}:
            return _json_result({"ok": False, "error": "task_type 仅支持 auto、consultation、debug、requirement。"})
        environment = str(args.get("environment") or "prod").strip().lower()
        service = str(args.get("service") or "general").strip()
        trace_id = str(args.get("trace_id") or "").strip()
        keyword = str(args.get("keyword") or "").strip()
        try:
            minutes = int(args.get("minutes", 60))
            limit = int(args.get("limit", 20))
        except (TypeError, ValueError):
            return _json_result({"ok": False, "error": "minutes 和 limit 必须是整数。"})
        if environment not in _ENVIRONMENTS:
            return _json_result({"ok": False, "error": "environment 仅支持 test、pre、prod。"})
        if not service:
            return _json_result({"ok": False, "error": "service 不能为空。"})
        if not question:
            return _json_result({"ok": False, "error": "question 不能为空。"})
        if len(service) > 200 or len(trace_id) > 512 or len(keyword) > 500 or any(
            "\x00" in value for value in (service, trace_id, keyword, question)
        ):
            return _json_result({"ok": False, "error": "服务名最多 200 字符，traceId 最多 512 字符，关键字最多 500 字符，且不能包含 NUL。"})
        if not 1 <= minutes <= 10080:
            return _json_result({"ok": False, "error": "minutes 必须在 1 到 10080（7 天）之间。"})
        if not 1 <= limit <= 50:
            return _json_result({"ok": False, "error": "limit 必须在 1 到 50 之间。"})

        request = {
            "task_type": task_type,
            "environment": environment,
            "service": service,
            "trace_id": trace_id,
            "keyword": keyword,
            "minutes": minutes,
            "limit": limit,
            "question": question[:2000],
            # When the message arrived and who sent it, for the Worker's prompt. Hermes does not
            # expose the message's own timestamp, so this moment stands in for it: a few seconds
            # after the message. The Worker anchors its log search here when the words carry no time.
            "reported_at": store.beijing_now(),
            "reported_by": _reporter_name(),
        }
        if image_paths:
            request["image_paths"] = image_paths
        op_id = uuid.uuid4().hex
        try:
            created = store.create_task(config["db"], identity, request, operation_id=op_id)
        except Exception as exc:
            return _json_result({"ok": False, "error": f"任务记录创建失败：{type(exc).__name__}"})

        ok, terminal_session, reason = _start_worker(ctx, config, created["id"], op_id, session_id or "")
        if not ok:
            store.fail_task(config["db"], created["id"], op_id, "DISPATCH_FAILED", reason)
            return _json_result({"ok": False, "task_id": created["id"], "error": reason})
        store.set_terminal_session(config["db"], created["id"], op_id, terminal_session)
        _send_feedback_notice(ctx, config.get("response_policy", {}), identity, created["id"])
        return _json_result({
            "ok": True,
            "task_id": created["id"],
            "status": "queued",
            "message": "任务已在后台启动；Hermes 完成后会通知当前 WeCom 会话。群聊任务可由同群成员查看和追问。",
        })

    def team_followup(args: dict[str, Any], task_id: str | None = None, session_id: str | None = None, **_kw) -> str:
        identity, error = _identity()
        if error:
            return _json_result({"ok": False, "error": error})
        target_id = str(args.get("task_id") or "").strip()
        question = str(args.get("question") or "").strip()
        if not target_id or not question:
            return _json_result({"ok": False, "error": "task_id 和 question 均为必填。"})
        if len(question) > 2000:
            return _json_result({"ok": False, "error": "追问最多 2000 个字符。"})
        task = store.get_task(config["db"], target_id)
        if not task:
            return _json_result({"ok": False, "error": "没有找到该任务。"})
        if not _allowed(task, identity):
            return _json_result({"ok": False, "error": "无权访问该任务。"})
        op_id = uuid.uuid4().hex
        claimed = store.queue_followup(config["db"], target_id, op_id, question)
        if not claimed:
            return _json_result({"ok": False, "error": "任务正在运行，或没有可恢复的 Codex 会话。"})
        ok, terminal_session, reason = _start_worker(ctx, config, target_id, op_id, session_id or "")
        if not ok:
            store.fail_task(config["db"], target_id, op_id, "DISPATCH_FAILED", reason)
            return _json_result({"ok": False, "task_id": target_id, "error": reason})
        store.set_terminal_session(config["db"], target_id, op_id, terminal_session)
        return _json_result({"ok": True, "task_id": target_id, "status": "queued", "message": "追问已在原 Codex 会话中启动。"})

    def team_task(args: dict[str, Any], **_kw) -> str:
        identity, error = _identity()
        if error:
            return _json_result({"ok": False, "error": error})
        target_id = str(args.get("task_id") or "").strip()
        task = store.get_task(config["db"], target_id)
        if not task:
            return _json_result({"ok": False, "error": "没有找到该任务。"})
        if not _allowed(task, identity):
            return _json_result({"ok": False, "error": "无权访问该任务。"})
        if task.get("status") == "running" and not _worker_pid_alive(task):
            restarted = store.requeue_crashed_worker(
                config["db"], task["id"], task["operation_id"],
                "Worker 进程已离线，正在重新启动。",
            )
            if restarted:
                ok, terminal_session, reason = _start_worker(
                    ctx, config, task["id"], task["operation_id"], str(_kw.get("session_id") or ""),
                )
                if ok:
                    store.set_terminal_session(config["db"], task["id"], task["operation_id"], terminal_session or "")
                    refreshed = store.get_task(config["db"], task["id"]) or task
                    return _json_result({
                        "ok": True,
                        "task_id": task["id"],
                        "status": "queued",
                        "operation": refreshed.get("operation"),
                        "worker_alive": False,
                        "message": "原 Worker 进程已离线，任务已重新排队并启动新的 Worker。",
                    })
                store.fail_task(config["db"], task["id"], task["operation_id"], "DISPATCH_FAILED", reason)
                return _json_result({
                    "ok": False,
                    "task_id": task["id"],
                    "status": "failed",
                    "worker_alive": False,
                    "error": reason,
                })
        result = {
            "ok": True,
            "task_id": task["id"],
            "status": task["status"],
            "operation": task["operation"],
            "request": task["request"],
            "created_at": task["created_at"],
            "updated_at": task["updated_at"],
            "progress_stage": task.get("progress_stage"),
            "progress_message": task.get("progress_message"),
            "worker_alive": _worker_pid_alive(task),
        }
        if task.get("result_text"):
            mode = _response_context(ctx)["mode"] if identity else "rewrite"
            result["result"] = task.get("result_summary") if mode == "rewrite" else task["result_text"]
        if task.get("failure_code"):
            result["failure_code"] = task["failure_code"]
            result["failure_message"] = task.get("failure_message")
        return _json_result(result)

    dispatch_schema = {
        "name": "team_dispatch",
        "description": "把反馈群里的问题交给后台 Worker 排查。故障、使用咨询、需求都交给它，由 Worker 查过日志和代码后给类别；不要自己先判断。",
        "parameters": {
            "type": "object",
            "properties": {
                "environment": {"type": "string", "enum": ["test", "pre", "prod"]},
                "service": {"type": "string", "description": "SLS 服务名或中文服务名；不确定就填 general"},
                "task_type": {"type": "string", "enum": ["auto", "consultation", "debug", "requirement"], "default": "auto", "description": "可省略。默认走排障；只有用户明确说了只要使用说明或只做需求分析时才填 consultation / requirement。"},
                "trace_id": {"type": "string", "description": "traceId；与 keyword 至少提供一个"},
                "keyword": {"type": "string", "description": "错误关键词；与 trace_id 至少提供一个"},
                "minutes": {"type": "integer", "minimum": 1, "maximum": 10080, "default": 60},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
                "question": {"type": "string", "description": "顾问原话，原样照抄、不要改写或总结；用户接着补充时把几轮原话拼在一起；只有截图没文字时可留空或填「（仅截图，无文字）」"},
                "image_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "本轮消息附带的本地截图路径（来自消息中的 [Image attached at: ...]）；没有截图则省略",
                },
            },
            "required": ["question"],
            "additionalProperties": False,
        },
    }
    followup_schema = {
        "name": "team_followup",
        "description": "在 Router 判断为 task_followup 时，在原 Codex Worker 会话中继续一个 HLJ 任务。",
        "parameters": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
                "question": {"type": "string", "description": "在同一 Codex 会话中的追问"},
            },
            "required": ["task_id", "question"],
            "additionalProperties": False,
        },
    }
    ctx.register_tool(
        name="team_dispatch", toolset="hlj_team", schema=dispatch_schema,
        handler=team_dispatch, description="在 WeCom 中派发使用咨询、Bug 排障或需求分析后台任务。",
        emoji="🪵",
    )
    ctx.register_tool(
        name="team_followup", toolset="hlj_team", schema=followup_schema,
        handler=team_followup, description="在原 Codex Worker 会话中追问一个 HLJ 后台任务。",
        emoji="↩️",
    )
    ctx.register_tool(
        name="team_task", toolset="hlj_team", schema=_task_schema(),
        handler=team_task, description="查看同一 WeCom 会话内的任务状态、结果或错误。",
        emoji="📋",
    )
