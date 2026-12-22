#!/usr/bin/env python3
"""What a bot can do with its hands: read logs, read the warehouse, read code, hand in its work.

Every tool only reads the outside world: the scripts it runs query, and the
only things written are rows in the bots' own store. The one exception is the
fixer's, which write into the working copy made for one item and nowhere else.
A tool answers with a plain dict that is safe to put in a journal row and in a
model's message; no credential, no provider body and no absolute path is in one.
"""

from __future__ import annotations

import bisect
import hashlib
import importlib.util
import json
import mmap
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

import botcli
import botfix
import botflow
import botmodel
import botmonitor
import botstore
import launcher
from bots import catalog

PLUGIN_DIR = Path(__file__).resolve().parent
SLS_SCRIPT = PLUGIN_DIR / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_query.py"
DWS_SCRIPT = PLUGIN_DIR / "skills" / "hlj-db-query" / "scripts" / "dws_query.py"
SLS_KEY_ENV = launcher.SLS_KEY_ENV
DWS_ENV = ("HLJ_DWS_HOST", "HLJ_DWS_PORT", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")
DWS_REQUIRED = ("HLJ_DWS_HOST", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")
# Where the warehouse script keeps the count of one turn's calls: named by us, so that no turn spends another's budget.
DWS_USAGE_ENV = "HLJ_DWS_USAGE_FILE"
DWS_USAGE_DIR = "dws-usage"
# What a child process may see: enough to run python, and nothing else. The two
# credentials its own script reads are added by name below.
CHILD_ENV = ("PATH", "HOME", "LANG", "PYTHONIOENCODING", "SYSTEMROOT", "TMPDIR")

SCRIPT_TIMEOUT = 120
MAX_TOOL_TEXT = 24000
MAX_CODE_BYTES = 2 * 1024 * 1024
CODE_SUFFIXES = frozenset({
    ".java", ".kt", ".kts", ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rb", ".php", ".cs", ".c", ".h", ".cpp",
    ".xml", ".yml", ".yaml", ".json", ".properties", ".sql", ".md", ".sh", ".gradle", ".toml", ".ini", ".conf", ".vue",
})
SKIP_DIRS = frozenset({
    ".git", ".svn", ".hg", "node_modules", "target", "build", "dist", "out", ".venv", "venv", "__pycache__",
    ".idea", ".gradle", ".mvn", "vendor",
})

# What may not leave the team: a key, a whole phone number or identity number.
_SECRET = re.compile(r"\b(?:sk|rk)-[A-Za-z0-9._-]{16,}\b")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID_CARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
# What a draft may not tell anyone to do: change or delete data in a live system.
_DANGEROUS = re.compile(
    r"改库|删库|删除数据|修改数据库|直接改数据|线上改数据|清空表"
    r"|(?i:\b(?:delete\s+from|drop\s+table|truncate\s+table|update\s+\w+\s+set)\b)"
)
# What the summary for the person who asked may not carry: the team's own machinery.
_INTERNAL = re.compile(r"(?i:\b(?:sls|trace_?id)\b)|(?:^|[\s(（])[\w./-]+\.(?:java|kt|py|go|ts|js)\b")


def _cut(text: Any, limit: int) -> str:
    """A record shorter than what was said, marked so that it reads as cut."""
    words = str(text or "")
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "…"


def _short(text: Any, limit: int = 400) -> str:
    return str(text or "").strip()[:limit]


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(number, high))


def _sls_key_file() -> str:
    """The log query key kept in the user's own configuration file, when the environment does not carry it."""
    helper = PLUGIN_DIR / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_key.py"
    try:
        spec = importlib.util.spec_from_file_location("hlj_agent_scope_sls_key", helper)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return str(module.read_key() or "").strip()
    except Exception:
        return ""


def child_env(config: Mapping[str, Any]) -> dict[str, str]:
    """The environment of a query script: the names it needs, and the credentials it reads itself."""
    env = {name: os.environ[name] for name in CHILD_ENV if os.environ.get(name)}
    env.setdefault("PYTHONIOENCODING", "utf-8")
    values = config.get("values") or {}
    key = str(values.get(SLS_KEY_ENV) or "").strip() or _sls_key_file()
    if key:
        env[SLS_KEY_ENV] = key
    dws = {name: str(values.get(name) or "").strip() for name in DWS_ENV}
    if all(dws[name] for name in DWS_REQUIRED):
        env.update({name: value for name, value in dws.items() if value})
    return env


def run_script(script: Path, argv: list[str], config: Mapping[str, Any], timeout: int = SCRIPT_TIMEOUT,
                env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Run one of the query scripts and read what it printed. Its own words are kept short.

    `env` adds to what the script is given, for a script that keeps something of its own per caller.
    """
    child = child_env(config)
    child.update({str(name): str(value) for name, value in (env or {}).items()})
    try:
        done = subprocess.run(
            [sys.executable, str(script), *argv], cwd=str(script.parent), env=child,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"脚本超过 {timeout} 秒没有返回。"}
    except OSError as exc:
        return {"ok": False, "error": f"脚本没能启动：{type(exc).__name__}。"}
    out, err = (done.stdout or "").strip(), (done.stderr or "").strip()
    if out:
        try:
            value = json.loads(out)
        except json.JSONDecodeError:
            value = None
        if isinstance(value, dict):
            if value.get("ok") is False:
                return {"ok": False, "error": _short(value.get("error") or value.get("message") or "脚本返回失败。")}
            return {"ok": True, "text": json.dumps(value, ensure_ascii=False)[:MAX_TOOL_TEXT]}
    if done.returncode != 0:
        return {"ok": False, "error": _short(err or out or f"脚本退出码 {done.returncode}。")}
    return {"ok": True, "text": out[:MAX_TOOL_TEXT]}


def _walk(root: Path) -> Iterator[Path]:
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
        for name in sorted(files):
            path = Path(current) / name
            if path.suffix.lower() not in CODE_SUFFIXES:
                continue
            try:
                if path.stat().st_size > MAX_CODE_BYTES:
                    continue
            except OSError:
                continue
            yield path


# ---------------------------------------------------------------- the code index
# A search reads every file of the snapshot, and thirty thousand files cost seconds per query:
# a bot that spends its steps searching spends its time there. The index is those same bytes,
# lowercased and joined in walking order, written once beside the bots' own data and mapped by
# every process that needs it, so a query is one pass over one file. It is only a cache of what
# _walk already returns: a snapshot that changed is indexed again, and a machine that cannot
# build one still searches by reading the files.

INDEX_DIR = "code-index"
# How long a process trusts the index it already has before it looks at the snapshot again.
INDEX_RECHECK_SECONDS = 30
_INDEXES: dict[str, tuple[Any, ...]] = {}


def _fingerprint(root: Path) -> str:
    """What an index was built from: every file _walk returns, with its size and the time it changed."""
    digest, count = hashlib.sha256(), 0
    for path in _walk(root):
        try:
            stat = path.stat()
        except OSError:
            continue
        digest.update(f"{path.relative_to(root).as_posix()}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode("utf-8", "replace"))
        count += 1
    return f"{count}-{digest.hexdigest()[:16]}"


def _index_files(folder: Path, fingerprint: str) -> tuple[Path, Path]:
    return folder / f"{fingerprint}.bin", folder / f"{fingerprint}.json"


def _drop_old_indexes(folder: Path, keep: str) -> None:
    """Indexes of snapshots that are gone: a day old, and not the one being written."""
    cutoff = time.time() - 86400
    for path in folder.glob("*"):
        if path.name.startswith(keep) or path.suffix not in (".bin", ".json"):
            continue
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


def _build_index(root: Path, folder: Path, fingerprint: str) -> bool:
    """Join the snapshot into one file of lowercased bytes, and the list of what is where in it."""
    blob_path, meta_path = _index_files(folder, fingerprint)
    if blob_path.is_file() and meta_path.is_file():
        return True
    try:
        folder.mkdir(parents=True, exist_ok=True)
        stamp = f"{fingerprint}.{os.getpid()}"
        files: list[list[Any]] = []
        offset = 0
        with (folder / f"{stamp}.bin.tmp").open("wb") as handle:
            for path in _walk(root):
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                handle.write(data.lower())
                files.append([path.relative_to(root).as_posix(), offset, len(data)])
                offset += len(data)
        (folder / f"{stamp}.json.tmp").write_text(
            json.dumps({"root": str(root), "files": files}, ensure_ascii=False), encoding="utf-8")
        # The name carries the fingerprint, so a reader never pairs one index with another's list.
        os.replace(folder / f"{stamp}.bin.tmp", blob_path)
        os.replace(folder / f"{stamp}.json.tmp", meta_path)
    except OSError:
        return False
    _drop_old_indexes(folder, fingerprint)
    return True


def _code_index(root: Path, data_dir: Any) -> tuple[Any, ...] | None:
    """The mapped index of this snapshot; None when there is nowhere to keep one."""
    key = str(root)
    cached = _INDEXES.get(key)
    if cached is not None and time.monotonic() - cached[4] < INDEX_RECHECK_SECONDS:
        return cached
    if not data_dir:
        return None
    try:
        folder = Path(str(data_dir)) / INDEX_DIR
        fingerprint = _fingerprint(root)
        if not _build_index(root, folder, fingerprint):
            return None
        blob_path, meta_path = _index_files(folder, fingerprint)
        files = json.loads(meta_path.read_text(encoding="utf-8"))["files"]
        handle = blob_path.open("rb")
        blob = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    index = (blob, files, [int(entry[1]) for entry in files], handle, time.monotonic())
    _INDEXES[key] = index
    return index


def _is_multi_word(needle: str) -> bool:
    """Whether a query is several words: no line of code is one substring that holds them all."""
    return any(char.isspace() for char in needle) or bool(re.search(r"\w\+\w", needle))


def _scan_search(root: Path, needle: str, limit: int) -> tuple[list[dict[str, Any]], int]:
    """Every matching line, file by file, reading each file as it comes."""
    lowered, hits, scanned = needle.lower(), [], 0
    for path in _walk(root):
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if lowered not in text.lower():
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if lowered in line.lower():
                hits.append({"path": path.relative_to(root).as_posix(), "line": number, "text": line.strip()[:300]})
                if len(hits) >= limit:
                    break
        if len(hits) >= limit:
            break
    return hits, scanned


def _index_search(root: Path, index: tuple[Any, ...], needle: str, limit: int) -> tuple[list[dict[str, Any]], int]:
    """The same answer as _scan_search, without reading the files that cannot hold the query.

    The index says which files hold the bytes of the query; each of those is then read and
    searched line by line exactly as _scan_search does, so what comes back is the same list in
    the same order. A query whose case folding is not ASCII (é, Σ) is left to _scan_search,
    because lowercasing bytes cannot see it.
    """
    blob, files, starts = index[0], index[1], index[2]
    if any(ord(char) > 127 and char.upper() != char for char in needle):
        return _scan_search(root, needle, limit)
    try:
        low = needle.lower().encode("utf-8")
    except UnicodeEncodeError:
        return _scan_search(root, needle, limit)
    lowered, hits, scanned, current = needle.lower(), [], len(files), -1
    position = blob.find(low)
    while position != -1 and len(hits) < limit:
        number = bisect.bisect_right(starts, position) - 1
        if number != current:
            current, scanned = number, number + 1
            name = str(files[number][0])
            try:
                text = (root / name).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            if lowered in text.lower():
                for line_number, line in enumerate(text.splitlines(), 1):
                    if lowered in line.lower():
                        hits.append({"path": name, "line": line_number, "text": line.strip()[:300]})
                        if len(hits) >= limit:
                            break
        # This file was just searched line by line; go on where the next one begins.
        position = blob.find(low, int(files[number][1]) + int(files[number][2]))
    return hits, (len(files) if position == -1 else scanned)


def _inside(root: Path, relative: Any) -> Path | None:
    """A path inside the snapshot, or None: an absolute path or one that climbs out is not a location."""
    text = str(relative or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or ":" in text or "\x00" in text:
        return None
    candidate = Path(text)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    try:
        resolved = (root / candidate).resolve()
        resolved.relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved


# Why a report could not close a question. A judge reads these across the three reports: the
# same kind from three locators is the question's real blocker, not one model's bad luck.
MISSING_KINDS = ("标识符对不上", "对象定不了", "日志查不到", "配额用完", "快照没这段代码", "工具不可用", "其他")
# The outside sources a locator reads, by the name a report speaks of them.
SOURCE_NAME = {"sls": "日志", "dws": "数仓", "code": "代码快照"}
# What a failing tool says when the source itself could not be read, as against the question asked of it being wrong.
_UNAVAILABLE_WORDS = (
    "未配置", "缺少环境变量", "密钥", "无法访问", "接口", "超时", "没有返回", "返回非 JSON", "返回 HTTP", "没能启动", "无法连接", "连接失败", "权限",
    "次数已用完", "pymysql", "Can't connect", "timed out", "Access denied", "Connection refused",
)


def _yes(value: Any) -> bool:
    """A flag a model may send as a boolean or as the word for one."""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"true", "yes", "1"}


def _missing(items: Any) -> list[dict[str, str]]:
    """What could not be closed, in one shape: what is missing, and how to get it."""
    result: list[dict[str, str]] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping):
            continue
        what = _short(item.get("what"), 300)
        if not what:
            continue
        kind = _short(item.get("kind"), 40)
        result.append({"kind": kind if kind in MISSING_KINDS else "其他", "what": what, "how": _short(item.get("how"), 300)})
        if len(result) >= 8:
            break
    return result


def _source_down(source: str, result: Mapping[str, Any]) -> str:
    """Why a source could not be read at all, when a tool failed for a reason of the source itself and not of the
    question asked of it; "" when the tool answered. A query that ran and found nothing is an answer, not a failure."""
    if result.get("ok") is not False:
        return ""
    error = str(result.get("error") or "").strip()
    if not error or not any(word in error for word in _UNAVAILABLE_WORDS):
        return ""
    return f"{SOURCE_NAME[source]}：{error}"


def _unavailable(said: Any, met: Mapping[str, str]) -> list[str]:
    """The sources that could not be read this turn: what the bot wrote down, and what its tools ran into, once each."""
    lines: list[str] = []
    for entry in said if isinstance(said, list) else []:
        text = _short(entry, 200)
        if text and text not in lines:
            lines.append(text)
    for text in met.values():
        if text and text not in lines:
            lines.append(text)
    return lines[:8]


def normalize_report(args: Mapping[str, Any]) -> dict[str, Any]:
    """A locator's report in the one shape the item stores."""
    evidence, gaps, confidence = args.get("evidence"), args.get("gaps"), args.get("confidence")
    return {
        "category": _short(args.get("category"), 60) or "unknown",
        "root_cause": _short(args.get("root_cause"), 1200),
        "location": _short(args.get("location"), 600),
        "evidence": [_short(item, 600) for item in evidence][:12] if isinstance(evidence, list) else [],
        "confidence": round(float(confidence), 3) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None,
        "gaps": [_short(item, 300) for item in gaps][:8] if isinstance(gaps, list) else [],
        "missing": _missing(args.get("missing")),
        "unavailable": _unavailable(args.get("unavailable"), {}),
        "summary": _short(args.get("summary"), 800),
    }


def check_drafts(drafts: Mapping[str, Any]) -> list[str]:
    """Why a draft may not be sent, in words the owner can act on. An empty list means it may."""
    problems: list[str] = []
    for name, label in (("feedback", "反馈群摘要"), ("report", "研发群报告")):
        text = str(drafts.get(name) or "").strip()
        if not text:
            problems.append(f"{label}是空的")
            continue
        if _SECRET.search(text):
            problems.append(f"{label}里有密钥")
        if _PHONE.search(text) or _ID_CARD.search(text):
            problems.append(f"{label}里有完整的手机号或身份证号")
        if _DANGEROUS.search(text):
            problems.append(f"{label}里有改库、删数据这类操作建议")
    feedback = str(drafts.get("feedback") or "")
    if feedback and _INTERNAL.search(feedback):
        problems.append("反馈群摘要里有 SLS、traceId 或代码路径")
    return problems


def chat_attachments(db: Any, chat_id: str) -> list[dict[str, str]]:
    """The pictures the owner sent with the newest message that carried any.

    Each one is kept under both of its names: where it is on disk for a bot to
    read, and how the page shows it. Only the newest such message is taken, so
    an older picture of another matter is not carried into a new item.
    """
    for row in reversed(botstore.journal(db, chat_id, limit=2000)):
        if row.get("kind") != "message" or row.get("role") != "owner":
            continue
        files = (row.get("body") or {}).get("attachments") or []
        if not isinstance(files, list) or not files:
            continue
        picked: list[dict[str, str]] = []
        for entry in files[: launcher.MAX_IMAGES]:
            path = str((entry or {}).get("path") if isinstance(entry, dict) else entry or "").strip()
            if not path or any(kept["path"] == path for kept in picked):
                continue
            picked.append({"path": path, "url": str((entry or {}).get("url") or "").strip() if isinstance(entry, dict) else ""})
        return picked
    return []


# Where a capture or a command run works inside the home's data directory, and the
# pictures a capture may bring back for the page and for the locators to see.
CAPTURE_DIR = "capture"
CAPTURE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
# 这个 bot 用哪家厂商的模型，看屏幕、点窗口就交给哪家的程序（见 botcli.VENDORS）；面板里写这一个变量可以指定别的，写 off 是不交给任何程序。
VENDOR_ENV_NAME = "HLJ_COMPUTER_USE_VENDOR"
# 厂商的程序只带着这些启动：终端自己的设置和代理。密钥不传；面板若是从 ZCode 桌面版里启动的，它带在身上的那些 ZCODE_*
# 也不传——那是桌面版那一个会话的，其中服务商配置的路径还带着版本号。
VENDOR_ENV = (
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TERM",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy",
)
# ZCode 放内置服务商配置和数据目录的地方：只认 home 的 .env 里明写的。它自己的那份服务商配置
# （ZCODE_PERSONAL_PROVIDER_CONFIG_FILE）不给：交给 ZCode 的每一轮带的是 bot 自己的模型，见 Toolbox._zcode_model。
VENDOR_ZCODE_SETTINGS = ("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE", "ZCODE_DATA_BASE_DIR")


def _capture_images(work: Path, result: Any) -> list[Path]:
    """The pictures a capture brought back: those result.json names, and any written in the work folder."""
    found: list[Path] = []
    seen: set[str] = set()

    def keep(candidate: Path) -> None:
        try:
            resolved = candidate.expanduser().resolve(strict=True)
            size = resolved.stat().st_size
        except OSError:
            return
        if not resolved.is_file() or resolved.suffix.lower() not in CAPTURE_SUFFIXES:
            return
        if not 0 < size <= launcher.MAX_IMAGE_BYTES:
            return
        key = str(resolved)
        if key in seen:
            return
        seen.add(key)
        found.append(resolved)

    if isinstance(result, Mapping):
        listed = result.get("screenshots")
        if isinstance(listed, list):
            for entry in listed:
                text = str((entry.get("path") if isinstance(entry, Mapping) else entry) or "").strip()
                if text and "\x00" not in text:
                    keep(Path(text))
    try:
        children = sorted(work.iterdir())
    except OSError:
        children = []
    for path in children:
        if path.suffix.lower() in CAPTURE_SUFFIXES:
            keep(path)
    return found[: launcher.MAX_IMAGES]


def keep_uploads(config: Mapping[str, Any], paths: list[Path], limit: int = launcher.MAX_IMAGES) -> list[dict[str, str]]:
    """Copy captured pictures into this home's upload directory, where the page shows them and locators read them.

    The layout is the one the panel writes uploads in and serves them from
    (dashboard.save_uploads and dashboard.upload_ref): the file lives at
    <data_dir>/attachments/<12 hex>/<name> and is shown as /api/files/uploads/<12 hex>/<name>.
    A file that cannot be copied is left out; the rest are still kept.
    """
    root = (Path(str(config["data_dir"])) / "attachments").resolve()
    folder = root / uuid.uuid4().hex[:12]
    kept: list[dict[str, str]] = []
    for source in paths:
        if len(kept) >= limit:
            break
        try:
            if source.suffix.lower() not in launcher.IMAGE_EXTENSIONS:
                continue
            if not 0 < source.stat().st_size <= launcher.MAX_IMAGE_BYTES:
                continue
            name = re.sub(r"[^\w.-]+", "_", source.name, flags=re.UNICODE)[:80] or "screenshot"
            if Path(name).suffix.lower() not in launcher.IMAGE_EXTENSIONS:
                name += ".png"
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            target, index = folder / name, 1
            while target.exists():
                target = folder / f"{Path(name).stem}-{index}{Path(name).suffix}"
                index += 1
            shutil.copyfile(source, target)
            os.chmod(target, 0o600)
        except OSError:
            continue
        kept.append({"path": str(target), "url": f"/api/files/uploads/{folder.name}/{target.name}"})
    if not kept:
        try:
            folder.rmdir()
        except OSError:
            pass
    return kept


def _function(name: str, description: str, properties: Mapping[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": dict(properties), "required": list(required)},
        },
    }


_SLS_PROPERTIES = {
    "environment": {"type": "string", "enum": ["test", "pre", "prod"], "description": "环境，默认 prod"},
    "service": {"type": "string", "description": "服务名、中文名、公共库或网关"},
    "trace_id": {"type": "string", "description": "traceId，和 keyword 至少给一个"},
    "keyword": {"type": "string", "description": "要搜的词，和 trace_id 至少给一个"},
    "minutes": {"type": "integer", "description": "往前查多少分钟，默认 30；给了 from/to 就不看它"},
    "limit": {"type": "integer", "description": "最多返回多少条，默认 20，最大 50"},
    "from": {"type": "string", "description": "开始时间，写成 2026-11-26 09:00:00。事项有发生时间时用它，去查那段时间的日志"},
    "to": {"type": "string", "description": "结束时间，写法同 from。from 和 to 必须成对给出，相隔不能超过 7 天"},
}
TOOL_SPECS: dict[str, dict[str, Any]] = {
    "sls_plan": _function("sls_plan", "只验证环境和服务名的路由对不对、查询表达式长什么样，不取日志。查日志前先调它。", _SLS_PROPERTIES, ("service",)),
    "sls_logs": _function("sls_logs", "按服务名查 SLS 日志。", _SLS_PROPERTIES, ("service",)),
    "dws_tables": _function("dws_tables", "列数仓副本里的表。", {
        "db": {"type": "string", "description": "业务库别名，可省略"},
        "like": {"type": "string", "description": "表名片段，可带 % 通配"},
    }),
    "dws_schema": _function("dws_schema", "看一张表的字段。", {
        "table": {"type": "string", "description": "库名.表名，例如 emr_dlf.hlj_ods.xxx"},
    }, ("table",)),
    "dws_query": _function("dws_query", "在数仓副本上跑一条只读的 SELECT 或 WITH…SELECT。", {
        "sql": {"type": "string", "description": "一条查询语句"},
    }, ("sql",)),
    "code_search": _function("code_search", "在代码快照里搜一个词，返回命中的文件和行。", {
        "query": {"type": "string", "description": "类名、方法名、报错文本或关键字"},
        "limit": {"type": "integer", "description": "最多返回多少处，默认 40"},
    }, ("query",)),
    "code_read": _function("code_read", "读代码快照里的一个文件的一段。", {
        "path": {"type": "string", "description": "快照里的相对路径"},
        "start": {"type": "integer", "description": "从第几行开始，默认 1"},
        "count": {"type": "integer", "description": "读多少行，默认 120，最多 400"},
    }, ("path",)),
    "capture_screen": _function(
        "capture_screen",
        "去看无影云、企业微信这类窗口现在是什么样：看的是云电脑的窗口本身，按窗口截图，窗口被别的窗口挡着也看得到，不截整块屏幕。"
        "这个 bot 用哪家厂商的模型，就交给哪家的程序去看，用的仍是这个 bot 自己的模型和密钥：智谱 GLM 交给 ZCode，MiniMax 交给 mcode，能看也能点；"
        "机器上没有那家的程序时，由读图的模型照着截图回答 task 里的问题，只能看。"
        "带回来的图片会跟着 make_item 建的事项走。"
        "只在需要看屏幕或点窗口时用它；task 里要写清要看什么、找什么，只能看时把要问的问题写成一句话。",
        {
            "task": {"type": "string", "description": "要看什么、找什么：交给厂商的程序时写允许点和不允许点的事；只能看时写一句要照着截图回答的问题"},
            "timeout": {"type": "integer", "description": "最多等多少秒，默认 420，范围 30 到 1800"},
        },
        ("task",),
    ),
    "run_command": _function(
        "run_command",
        "让这个 bot 所用厂商的程序用无界面 CLI 跑一段任务（智谱 GLM 是 ZCode，MiniMax 是 mcode exec），拿回文字结果；"
        "适合查文件、跑脚本、读结果。它看不到屏幕，要看屏幕或点窗口用 capture_screen。task 里写清要做什么、结果怎么给。",
        {
            "task": {"type": "string", "description": "交给厂商程序的任务：要查什么、跑什么、结果怎么给"},
            "timeout": {"type": "integer", "description": "最多等多少秒，默认 300，范围 30 到 1800"},
        },
        ("task",),
    ),
    "submit_report": _function("submit_report", "交出你的定位报告。交了就结束这一轮。", {
        "category": {"type": "string", "description": "类别：代码缺陷、配置、数据、上游依赖、用法问题、证据不足"},
        "root_cause": {"type": "string", "description": "你认为的根因；查不到就写查不到"},
        "location": {"type": "string", "description": "代码位置：相对路径 + 类名或方法名 + 行号"},
        "evidence": {"type": "array", "items": {"type": "string"}, "description": "证据：日志原文、库里的记录、代码片段，每条写清出处"},
        "confidence": {"type": "number", "description": "0 到 1"},
        "gaps": {"type": "array", "items": {"type": "string"}, "description": "没查到的、没法确认的"},
        "missing": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(MISSING_KINDS), "description": "卡在哪一类"},
                    "what": {"type": "string", "description": "缺的是什么：哪个标识符、哪段日志、哪张表"},
                    "how": {"type": "string", "description": "怎么才能补上：问谁、查哪里、需要什么权限"},
                },
                "required": ["what"],
            },
            "description": "查不下去的缺口。类别写「证据不足」时至少一条；查得到就别写",
        },
        "unavailable": {
            "type": "array", "items": {"type": "string"},
            "description": "这一轮里用不了的数据源：工具本身不可用（没配置、连不上、超时），不是查不到记录。写清哪个源、为什么用不了",
        },
        "summary": {"type": "string", "description": "两三句话说完"},
    }, ("root_cause", "summary")),
    "ask_owner": _function("ask_owner", "问主人一个你查不下去的问题。问了就把事项交给主人，这一轮结束。", {
        "question": {"type": "string", "description": "要问什么"},
        "options": {"type": "array", "items": {"type": "string"}, "description": "给主人的选项，可省略"},
        "recommended": {"type": "integer", "description": "推荐第几个选项，从 0 开始"},
    }, ("question",)),
    "submit_verdict": _function("submit_verdict", "交出裁定和稿子。交了就结束这一轮。排障：给研发的报告写清根因、位置、证据，问题在代码里就写 repo；使用咨询：给同事的摘要就是答案；需求：必须写 spec。", {
        "decision": {"type": "string", "description": "裁定：采信上游某个 bot 的结论，或证据不足、判不了"},
        "chosen": {"type": "array", "items": {"type": "string"}, "description": "采信了哪些上游 bot 的结论：填它们的 id"},
        "summary": {"type": "string", "description": "一句话结论"},
        "reasoning": {"type": "string", "description": "凭什么采信：哪条证据对得上"},
        "confidence": {"type": "number", "description": "0 到 1"},
        "feedback": {"type": "string", "description": "给提问同事看的摘要：不写内部标识，不写操作步骤"},
        "report": {"type": "string", "description": "给研发看的报告：结论、位置、证据"},
        "spec": {"type": "string", "description": "需求类事项的规格说明（Markdown）：背景、要做成什么、验收标准。需求类事项必填"},
        "repo": {"type": "string", "description": "排障类事项：出问题的仓库在代码快照里的目录，如 limao/order。问题在代码里时要填，修复靠它找到要改的地方"},
        "insufficient": {"type": "boolean", "description": "上游的报告都判不了：缺的是同一样东西。判资料不足时为 true"},
        "tool_blocked": {
            "type": "boolean",
            "description": "判资料不足是因为我们自己的数据源用不了（上游报告的 unavailable），不是同事缺资料：这时为 true，missing 的 kind 写「工具不可用」、how 写怎么把数据源修好；不要向群里要资料",
        },
        "missing": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(MISSING_KINDS), "description": "卡在哪一类"},
                    "what": {"type": "string", "description": "缺的是什么"},
                    "how": {"type": "string", "description": "怎么才能补上：问谁、查哪里"},
                },
                "required": ["what"],
            },
            "description": "汇总上游报告的缺口。判资料不足时至少一条",
        },
    }, ("decision", "summary", "feedback", "report")),
    "make_item": _function("make_item", "把同事反馈的一件事建成一个事项，并派给流程里排在你下面的 bot。同一件事只建一次。", {
        "title": {"type": "string", "description": "一句话说清是什么事"},
        "description": {"type": "string", "description": "原话、截图里看到的内容、发生的时间"},
        "done_means": {"type": "string", "description": "做到什么算查完"},
        "asker": {"type": "string", "description": "提问的同事"},
        "task_type": {
            "type": "string", "enum": list(catalog.TASK_TYPES),
            "description": "事项是哪一类：debug 排障（出了故障、报错、结果不对，要查根因）；consultation 使用咨询（问怎么用、某个功能是什么意思）；"
                           "requirement 需求（希望新增或改动功能）",
        },
    }, ("title", "description")),
    "fix_read": _function("fix_read", "读工作副本里的一个文件的一段。", {
        "path": {"type": "string", "description": "工作副本里的相对路径"},
        "start": {"type": "integer", "description": "从第几行开始，默认 1"},
        "count": {"type": "integer", "description": "读多少行，默认 120，最多 400"},
    }, ("path",)),
    "fix_edit": _function("fix_edit", "改工作副本里的一个文件：把 old 那几行原样换成 new。old 要和文件里一字不差，并且只出现一次。", {
        "path": {"type": "string", "description": "工作副本里的相对路径"},
        "old": {"type": "string", "description": "要被换掉的几行，原样照抄"},
        "new": {"type": "string", "description": "换上去的内容"},
    }, ("path", "old", "new")),
    "fix_write": _function("fix_write", "在工作副本里新建一个文件，或整个覆盖一个已有的文件。", {
        "path": {"type": "string", "description": "工作副本里的相对路径"},
        "content": {"type": "string", "description": "文件的全部内容"},
    }, ("path", "content")),
    "fix_diff": _function("fix_diff", "看工作副本里到现在改了哪些文件、每个文件改了什么。", {}),
    "submit_fix": _function("submit_fix", "交出修复。交了就结束这一轮。", {
        "summary": {"type": "string", "description": "改了什么、为什么这样改能解决问题"},
        "tests": {"type": "string", "description": "验证情况。你没有跑测试，就如实写「没有跑测试」"},
    }, ("summary",)),
}
# What each part of a turn may hold. A bot talking in its own chat reads and asks; only
# the bot that owes an item hands one in.
TOOLS_BY_ROLE: dict[str, tuple[str, ...]] = {
    "locator": ("sls_plan", "sls_logs", "dws_tables", "dws_schema", "dws_query", "code_search", "code_read", "submit_report", "ask_owner"),
    "judge": ("submit_verdict", "ask_owner"),
    "fixer": ("fix_read", "fix_edit", "fix_write", "fix_diff", "submit_fix", "ask_owner"),
    "intake": ("capture_screen", "run_command", "make_item", "ask_owner"),
    "talk": ("sls_plan", "sls_logs", "dws_tables", "dws_schema", "dws_query", "code_search", "code_read", "ask_owner"),
}
TOOL_LABEL: dict[str, str] = {
    "sls_plan": "确认服务名", "sls_logs": "查日志", "dws_tables": "列数仓表", "dws_schema": "看表结构",
    "dws_query": "查数仓", "code_search": "搜代码", "code_read": "读代码", "submit_report": "交报告",
    "ask_owner": "向主人提问", "submit_verdict": "交裁定", "make_item": "建事项",
    "fix_read": "读工作副本", "fix_edit": "改代码", "fix_write": "写文件", "fix_diff": "看改动", "submit_fix": "交修复",
    "capture_screen": "看屏幕", "run_command": "跑命令",
}


def step_label(name: str, args: Mapping[str, Any]) -> str:
    """What the page shows for one tool step: what was done, and to what."""
    label = TOOL_LABEL.get(name, name)
    if name in ("sls_plan", "sls_logs"):
        parts = [str(args.get("environment") or "prod"), str(args.get("service") or ""), str(args.get("trace_id") or args.get("keyword") or "")]
        if str(args.get("from") or "").strip() and str(args.get("to") or "").strip():
            parts.append(f"{args['from']} ~ {args['to']}")
        parts = [part for part in parts if part]
        return f"{label} · " + " · ".join(parts) if parts else label
    if name == "dws_tables":
        return f"{label} · {args.get('like') or args.get('db') or '全部'}"
    if name == "dws_schema":
        return f"{label} · {args.get('table') or ''}"
    if name == "dws_query":
        return f"{label} · {_short(args.get('sql'), 60)}"
    if name == "code_search":
        return f"{label} · {_short(args.get('query'), 60)}"
    if name == "code_read":
        return f"{label} · {args.get('path') or ''}"
    if name in ("capture_screen", "run_command"):
        task = _short(args.get("task"), 40)
        return f"{label} · {task}" if task else label
    if name == "make_item":
        return f"{label} · {_short(args.get('title'), 40)}"
    if name in ("fix_read", "fix_edit", "fix_write"):
        return f"{label} · {args.get('path') or ''}"
    return label


class Toolbox:
    """The tools one turn may use, and what they did."""

    def __init__(self, config: Mapping[str, Any], bot: Mapping[str, Any], chat_id: str, role: str,
                 item: Mapping[str, Any] | None = None, turn_id: str | None = None):
        self.config = config
        self.bot = bot
        self.chat_id = chat_id
        self.role = role
        self.item = item
        self.turn_id = turn_id
        self.db = config["bots_db"]
        # A tool that hands in the work ends the turn; the bot's last words follow it.
        self.finished = False
        self.outcome = ""
        # Pictures capture_screen brought back this turn, kept as {path, url} in the upload directory.
        self.screenshots: list[dict[str, str]] = []
        # The sources this turn could not read at all, by id: our own fault, and written into the report whatever the bot says.
        self.blocked: dict[str, str] = {}
        # What the last check refused, in words: the bot is asked again with it, without anybody pressing anything.
        self.refused = ""

    @property
    def number(self) -> int | None:
        return int(self.item["number"]) if self.item else None

    def allowed(self) -> tuple[str, ...]:
        return TOOLS_BY_ROLE.get(self.role, TOOLS_BY_ROLE["talk"])

    def specs(self) -> list[dict[str, Any]]:
        return [TOOL_SPECS[name] for name in self.allowed()]

    def call(self, name: str, args: Mapping[str, Any] | None = None) -> dict[str, Any]:
        self.refused = ""
        handler = _HANDLERS.get(name)
        if handler is None or name not in self.allowed():
            return {"ok": False, "error": f"没有这个工具：{name}"}
        try:
            return handler(self, args if isinstance(args, dict) else {})
        except Exception as exc:  # a tool that breaks must not take the turn down with it
            return {"ok": False, "error": f"工具出错：{type(exc).__name__}"}

    # ------------------------------------------------------------ reading the outside world

    def _sls(self, args: Mapping[str, Any], plan: bool) -> dict[str, Any]:
        environment = str(args.get("environment") or "prod").strip().lower()
        service, trace_id, keyword = _short(args.get("service"), 200), _short(args.get("trace_id"), 512), _short(args.get("keyword"), 500)
        if environment not in ("test", "pre", "prod"):
            return {"ok": False, "error": "environment 只能是 test、pre 或 prod。"}
        if not service:
            return {"ok": False, "error": "要先给出服务名。"}
        if not trace_id and not keyword:
            return {"ok": False, "error": "trace_id 和 keyword 至少要有一个。"}
        minutes, limit = _int(args.get("minutes"), 30, 1, 10080), _int(args.get("limit"), 20, 1, 50)
        # A matter happened at a time of its own; asking for that window is the only way to reach
        # logs older than the last week, which a count of minutes back from now can never do.
        start, end = _short(args.get("from"), 40), _short(args.get("to"), 40)
        if start or end:
            if not (start and end):
                return {"ok": False, "error": "from 和 to 必须成对给出。"}
            argv = ["--environment", environment, "--service", service, "--from", start, "--to", end, "--limit", str(limit), "--timeout", "90"]
            window = f"{start} ~ {end}"
        else:
            argv = ["--environment", environment, "--service", service, "--minutes", str(minutes), "--limit", str(limit), "--timeout", "90"]
            window = f"{minutes} 分钟"
        if trace_id:
            argv += ["--trace-id", trace_id]
        if keyword:
            argv += ["--keyword", keyword]
        if plan:
            argv.append("--plan")
        result = run_script(SLS_SCRIPT, argv, self.config)
        result.setdefault("detail", f"{environment} · {service} · {window}")
        down = _source_down("sls", result)
        if down:
            self.blocked["sls"] = down
        return result

    def _sls_plan(self, args: Mapping[str, Any]) -> dict[str, Any]:
        return self._sls(args, True)

    def _sls_logs(self, args: Mapping[str, Any]) -> dict[str, Any]:
        return self._sls(args, False)

    def _dws(self, argv: list[str], detail: str) -> dict[str, Any]:
        # The script counts its calls in the directory it runs in, and every turn would share that one file: the
        # budget of the first turn would be spent by all the others. Each turn counts its own, under the home's data.
        name = re.sub(r"[^\w.-]+", "_", str(self.turn_id or self.chat_id or "home"))[:80] or "home"
        usage = Path(str(self.config.get("data_dir") or ".")) / DWS_USAGE_DIR / f"{name}.json"
        result = run_script(DWS_SCRIPT, argv, self.config, env={DWS_USAGE_ENV: str(usage)})
        result.setdefault("detail", detail)
        down = _source_down("dws", result)
        if down:
            self.blocked["dws"] = down
        return result

    def _dws_tables(self, args: Mapping[str, Any]) -> dict[str, Any]:
        argv = ["tables"]
        if str(args.get("db") or "").strip():
            argv += ["--db", str(args["db"]).strip()]
        if str(args.get("like") or "").strip():
            argv += ["--like", str(args["like"]).strip()]
        return self._dws(argv, str(args.get("like") or args.get("db") or "全部"))

    def _dws_schema(self, args: Mapping[str, Any]) -> dict[str, Any]:
        table = str(args.get("table") or "").strip()
        if not table:
            return {"ok": False, "error": "要看哪张表？"}
        return self._dws(["schema", table], table)

    def _dws_query(self, args: Mapping[str, Any]) -> dict[str, Any]:
        sql = str(args.get("sql") or "").strip()
        if not sql:
            return {"ok": False, "error": "要跑哪条查询？"}
        return self._dws(["query", "--sql", sql], _short(sql, 60))

    def _code_root(self) -> Path | None:
        root = Path(str(self.config.get("repository_root") or "")).expanduser()
        try:
            return root.resolve() if root.is_dir() else None
        except OSError:
            return None

    def _code_search(self, args: Mapping[str, Any]) -> dict[str, Any]:
        root = self._code_root()
        if root is None:
            self.blocked["code"] = "代码快照：这台机器上没有代码快照"
            return {"ok": False, "error": "这台机器上没有代码快照。"}
        needle = str(args.get("query") or "").strip()
        if not needle:
            return {"ok": False, "error": "要搜什么？"}
        if _is_multi_word(needle):
            return {"ok": False, "error": "一次只搜一个词：类名、方法名、报错文本或关键字；不要用空格或加号把几个词连在一起，请拆开一个一个搜。"}
        limit = _int(args.get("limit"), 40, 1, 200)
        index = _code_index(root, self.config.get("data_dir"))
        hits, scanned = _index_search(root, index, needle, limit) if index else _scan_search(root, needle, limit)
        return {"ok": True, "detail": f"{needle} · {len(hits)} 处", "hits": hits, "scanned": scanned}

    def _code_read(self, args: Mapping[str, Any]) -> dict[str, Any]:
        root = self._code_root()
        if root is None:
            self.blocked["code"] = "代码快照：这台机器上没有代码快照"
            return {"ok": False, "error": "这台机器上没有代码快照。"}
        path = _inside(root, args.get("path"))
        if path is None:
            return {"ok": False, "error": "只能读代码快照里的相对路径。"}
        if not path.is_file():
            return {"ok": False, "error": "快照里没有这个文件。"}
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            return {"ok": False, "error": f"文件读不出来：{type(exc).__name__}"}
        start, count = _int(args.get("start"), 1, 1, 10 ** 6), _int(args.get("count"), 120, 1, 400)
        chosen = lines[start - 1:start - 1 + count]
        if not chosen:
            return {"ok": False, "error": f"这个文件只有 {len(lines)} 行。"}
        body = "\n".join(f"{start + index}: {line}" for index, line in enumerate(chosen))
        return {
            "ok": True,
            "detail": f"{path.relative_to(root).as_posix()}:{start}-{start + len(chosen) - 1}",
            "text": body[:MAX_TOOL_TEXT],
            "lines": len(lines),
        }

    # ------------------------------------------------------------ looking with the vendor's program

    def _mcode_bin(self) -> str:
        """Where mcode is: what the launcher resolved, or what the home names in HLJ_MCODE_BIN."""
        values = self.config.get("values") or {}
        return str(self.config.get("mcode_bin") or values.get("HLJ_MCODE_BIN") or "").strip()

    def _vendor(self) -> str:
        """Whose program looks at the screen for this bot: "zcode" for Zhipu's GLM, and "mcode" for any other model, as every bot
        went to mcode before there was a choice; "" when the home turns the hand off. What the home names in
        HLJ_COMPUTER_USE_VENDOR stands over the vendor of the model."""
        values = self.config.get("values") or {}
        named = str(values.get(VENDOR_ENV_NAME) or "").strip().lower()
        if named == "off":
            return ""
        if named in botcli.VENDOR_IDS:
            return named
        return botcli.vendor_for(str(self.bot.get("provider") or ""), self.config.get("triage_providers")) or "mcode"

    def _zcode_bin(self) -> tuple[str, str]:
        """Where ZCode's command line is, as the launcher resolved it or the home names it: the program, and the Node beside it."""
        values = self.config.get("values") or {}
        return (str(self.config.get("zcode_bin") or values.get("HLJ_ZCODE_BIN") or "").strip(),
                str(self.config.get("zcode_node_bin") or values.get("HLJ_ZCODE_NODE_BIN") or "").strip())

    def _zcode_model(self) -> tuple[dict[str, Any], str]:
        """The model a ZCode turn thinks with: this bot's own — the provider, the model and the key it answers with, read
        exactly as its own turns read them — in the shape of ZCode's provider settings. Empty, with the reason in Chinese,
        when they cannot be given to it: the turn is not handed over then, for a turn that thought with some other model
        would not be this bot's."""
        model = str(self.bot.get("model") or "").strip()
        if not model:
            return {}, "交给 ZCode 的这一轮没能用上这个 bot 自己的模型——这个 bot 没有指定模型。"
        try:
            base_url, key = botmodel.endpoint(self.config, self.bot)
        except botmodel.ModelError as exc:
            return {}, f"交给 ZCode 的这一轮没能用上这个 bot 自己的模型——{exc.message}"
        if not base_url:
            return {}, f"交给 ZCode 的这一轮没能用上这个 bot 自己的模型——{self.bot.get('provider')} 没有配接口地址。"
        return botcli.zcode_model_config(model, base_url, key, name=f"HLJ {self.bot.get('name') or self.bot.get('id')}"), ""

    def _vendor_env(self) -> dict[str, str]:
        """What the vendor's program is started with: the shell's own settings that are set, and — only as the home's .env
        names them — where ZCode keeps its provider settings. Never the home's keys, never a desktop session's own settings."""
        values = self.config.get("values") or {}
        env = {name: str(values[name]) for name in VENDOR_ENV if values.get(name)}
        home = self.config.get("home")
        named = launcher.load_env(Path(home).expanduser() / ".env") if home else {}
        env.update({name: value for name, value in named.items() if name in VENDOR_ZCODE_SETTINGS and value.strip()})
        return env

    def _capture_dir(self, kind: str) -> Path:
        """A fresh folder under the home's data directory for one capture or command run.

        Each call gets a folder of its own, so a result.json or a picture from an
        earlier call is never read back as the answer to this one.
        """
        key = re.sub(r"[^\w.-]+", "_", str(self.turn_id or self.chat_id or "turn"), flags=re.UNICODE)[:60] or "turn"
        folder = Path(str(self.config["data_dir"])) / CAPTURE_DIR / f"{kind}-{key}-{uuid.uuid4().hex[:8]}"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        return folder

    def _capture_screen(self, args: Mapping[str, Any]) -> dict[str, Any]:
        task = str(args.get("task") or "").strip()[:4000]
        if not task:
            return {"ok": False, "error": "要看什么、找什么，写进 task。"}
        timeout = _int(args.get("timeout"), botcli.DEFAULT_TUI_TIMEOUT, botcli.MIN_TIMEOUT, botcli.MAX_TIMEOUT)
        try:
            work = self._capture_dir("screen")
        except OSError as exc:
            return {"ok": False, "error": f"截图工作目录建不了：{type(exc).__name__}。"}
        vendor = self._vendor()
        if not vendor:
            return self._look_through_window(task, work, botcli.VENDOR_OFF)
        if vendor == "zcode":
            # ZCode 的 computer use 不在它的界面里才有：一条无界面的 prompt 就是一轮，没有界面要驱动。
            # 这一轮用的是这个 bot 自己的模型；给不了它，就只看不点。
            bound, why = self._zcode_model()
            command = botcli.zcode_command(*self._zcode_bin(), bound=True) if bound else []
            if not bound or not command:
                return self._look_through_window(task, work, why or botcli.ZCODE_MISSING)
            result = botcli.run_zcode(task, str(work), timeout=timeout, command=command, env=self._vendor_env(), model_config=bound)
        else:
            # Without mcode there is no interface to drive: the window is looked at, and that is all.
            if not botcli.has_mcode(self._mcode_bin()):
                return self._look_through_window(task, work)
            result = botcli.run_tui(task, str(work), timeout=timeout, mcode_bin=self._mcode_bin())
        if not result.get("ok"):
            return {"ok": False, "error": str(result.get("error") or "看屏幕没有成功。")}
        data = result.get("result")
        if isinstance(data, str):
            text = data
        elif data is None:
            # 没写 result.json：它最后回答的那一句就是答复。
            text = str(result.get("text") or "")
        else:
            text = json.dumps(data, ensure_ascii=False)
        kept = keep_uploads(self.config, _capture_images(work, data))
        self._keep_screens(kept)
        try:
            seconds = int(round(float(result.get("seconds") or 0)))
        except (TypeError, ValueError):
            seconds = 0
        detail = f"看屏幕 · {len(kept)} 张图 · {seconds} 秒"
        return {"ok": True, "detail": detail, "text": text[:MAX_TOOL_TEXT], "screenshots": [entry["url"] for entry in kept]}

    def _keep_screens(self, kept: list[dict[str, str]]) -> None:
        """Pictures a capture brought back ride along with what the owner's own words carried, up to the limit."""
        have = {entry["path"] for entry in self.screenshots}
        for entry in kept:
            if entry["path"] not in have and len(self.screenshots) < launcher.MAX_IMAGES:
                self.screenshots.append(entry)
                have.add(entry["path"])

    def _look_through_window(self, task: str, work: Path, why: str = "") -> dict[str, Any]:
        """capture_screen where there is no program to drive the cloud computer's window.

        The cloud computer's window is captured as it is — not the whole
        screen, on which the window usually stands behind another — and the
        model that reads the screen answers the task from that picture.
        Nothing is clicked and nothing is typed: this is a look, not a hand.
        `why` says which program this bot's vendor would have had do it, and why there is none.

        The picture is read with this bot's own model: a bot that asks to see
        the screen sees it with the eyes it thinks with.
        """
        looked = botmonitor.look({**self.config, "reader": self.bot}, task)
        if not looked.get("ok"):
            return {"ok": False, "error": str(looked.get("error") or "看屏幕没有成功。")}
        pictures: list[Path] = []
        for index, shot in enumerate(looked.get("shots") or []):
            target = work / f"window-{index + 1}-{int(shot.get('number') or 0)}.png"
            try:
                target.write_bytes(bytes(shot.get("data") or b""))
            except (OSError, TypeError, ValueError):
                continue
            pictures.append(target)
        kept = keep_uploads(self.config, pictures)
        self._keep_screens(kept)
        text = str(looked.get("text") or "") + "\n\n（只看了云电脑窗口的截图：没有点击，也没有输入。" + (why + "）" if why else "）")
        return {"ok": True, "detail": f"看云电脑窗口 · {len(kept)} 张图", "text": text[:MAX_TOOL_TEXT],
                "screenshots": [entry["url"] for entry in kept]}

    def _run_command(self, args: Mapping[str, Any]) -> dict[str, Any]:
        task = str(args.get("task") or "").strip()[:4000]
        if not task:
            return {"ok": False, "error": "要做什么，写进 task。"}
        timeout = _int(args.get("timeout"), botcli.DEFAULT_CLI_TIMEOUT, botcli.MIN_TIMEOUT, botcli.MAX_TIMEOUT)
        try:
            work = self._capture_dir("command")
        except OSError as exc:
            return {"ok": False, "error": f"命令工作目录建不了：{type(exc).__name__}。"}
        vendor = self._vendor()
        if not vendor:
            return {"ok": False, "error": botcli.VENDOR_OFF}
        if vendor == "zcode":
            return self._run_zcode(task, work, timeout)
        result = botcli.run_cli(task, str(work), timeout=timeout, mcode_bin=self._mcode_bin())
        if not result.get("ok"):
            return {"ok": False, "error": str(result.get("error") or "mcode 没有跑出结果。")}
        output = str(result.get("output") or "")
        return {
            "ok": True, "detail": f"跑命令 · {len(output)} 字",
            "text": output[:MAX_TOOL_TEXT] or "（mcode 没有返回文字结果。）",
            "status": str(result.get("status") or ""),
        }

    def _run_zcode(self, task: str, work: Path, timeout: int) -> dict[str, Any]:
        """run_command for a bot that thinks with GLM: one headless ZCode turn, answering in the shape run_cli answers."""
        bound, why = self._zcode_model()
        if not bound:
            return {"ok": False, "error": why, "status": ""}
        command = botcli.zcode_command(*self._zcode_bin(), bound=True)
        if not command:
            return {"ok": False, "error": botcli.ZCODE_MISSING, "status": ""}
        # 一句文字就是答复的任务：不在收尾时向它要 result.json。
        result = botcli.run_zcode(task, str(work), timeout=timeout, command=command, env=self._vendor_env(), closing=False,
                                  model_config=bound)
        if not result.get("ok"):
            return {"ok": False, "error": str(result.get("error") or "ZCode 没有跑出结果。"), "status": str(result.get("state") or "")}
        output = str(result.get("text") or "")
        return {
            "ok": True, "detail": f"跑命令 · {len(output)} 字",
            "text": output[:MAX_TOOL_TEXT] or "（ZCode 没有返回文字结果。）",
            "status": "succeeded",
        }

    # ------------------------------------------------------------ handing in the work

    def _ask(self, args: Mapping[str, Any]) -> dict[str, Any]:
        question = _short(args.get("question"), 2000)
        if not question:
            return {"ok": False, "error": "要问什么？"}
        options = [_short(option, 200) for option in args.get("options") or []][:8]
        recommended = args.get("recommended")
        ask = botstore.create_ask(
            self.db, self.number, self.bot["id"], self.chat_id, question, options,
            recommended if isinstance(recommended, int) and not isinstance(recommended, bool) else None,
        )
        botstore.append(self.db, self.chat_id, "card", None, {"card": "ask", "ask": ask["id"]})
        if self.number is not None:
            # Cut with a mark, so a reader can tell that the record is shorter than the question.
            botstore.set_status(self.db, self.number, "needs_you", {"kind": "bot", "bot": self.bot["id"]}, note=_cut(question, 200))
            botstore.set_item(self.db, self.number, wait_event=f"{self.bot['name']} 有个问题待答：{_cut(question, 120)}")
        self.finished, self.outcome = True, f"有个问题需要确认：{question}"
        return {"ok": True, "detail": question[:120], "ask": ask["id"]}

    def _refuse(self, error: str) -> dict[str, Any]:
        """A check that refused the work: the reason is kept, so that the bot can be asked again with it."""
        self.refused = str(error)
        return {"ok": False, "error": self.refused}

    def _submit_report(self, args: Mapping[str, Any]) -> dict[str, Any]:
        if self.number is None:
            return {"ok": False, "error": "这一轮没有关联事项。"}
        report = normalize_report(args)
        # What the tools ran into is written down whatever the bot said: a source that was down is not a gap in the material.
        report["unavailable"] = _unavailable(args.get("unavailable"), self.blocked)
        if not report["root_cause"] and not report["summary"]:
            return self._refuse("报告里至少要写根因或结论。")
        if "证据不足" in report["category"] and not report["missing"]:
            return self._refuse("写「证据不足」就要说清缺什么、怎么补：至少一条 missing。")
        botstore.set_link(self.db, self.number, self.bot["id"], "locator", self.chat_id, "done", report)
        botstore.add_event(
            self.db, self.number, "report", {"kind": "bot", "bot": self.bot["id"]},
            {"confidence": report["confidence"], "category": report["category"], "summary": report["summary"]},
        )
        self.finished = True
        self.outcome = f"报告交了：{report['summary'] or report['root_cause']}"
        return {"ok": True, "detail": report["summary"] or report["root_cause"], "report": report}

    def _submit_verdict(self, args: Mapping[str, Any]) -> dict[str, Any]:
        if self.number is None:
            return {"ok": False, "error": "这一轮没有关联事项。"}
        chosen, confidence = args.get("chosen"), args.get("confidence")
        insufficient, missing = _yes(args.get("insufficient")), _missing(args.get("missing"))
        drafts = {
            "feedback": str(args.get("feedback") or "").strip()[:4000],
            "report": str(args.get("report") or "").strip()[:6000],
        }
        drafts["errors"] = check_drafts(drafts)
        # A wish is answered with a specification; a bug in code names the repository it is in, for whoever fixes it.
        spec, repo = str(args.get("spec") or "").strip()[:20000], _short(args.get("repo"), 120).replace("\\", "/").strip("/")
        if str(self.item.get("task_type") or "debug") == "requirement" and not spec:
            return self._refuse("这是需求类事项：要把规格说明写进 spec（背景、要做成什么、验收标准）。")
        verdict = {
            "decision": _short(args.get("decision"), 200),
            # Every bot it found worth following is named: a flow may have far more above a judge than the three it ships with.
            "chosen": [_short(item, 20) for item in chosen][:12] if isinstance(chosen, list) else [],
            "summary": _short(args.get("summary"), 800),
            "reasoning": _short(args.get("reasoning"), 1500),
            "confidence": round(float(confidence), 3) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None,
            "insufficient": insufficient,
            "tool_blocked": _yes(args.get("tool_blocked")),
            "missing": missing,
            "drafts": drafts,
            "spec": spec,
            "repo": repo,
        }
        if not verdict["decision"] or not verdict["summary"]:
            return self._refuse("裁定至少要写结论和一句话说明。")
        if insufficient and not missing:
            return self._refuse("判「资料不足」就要说清缺什么、怎么补：至少一条 missing。")
        botstore.add_event(self.db, self.number, "verdict", {"kind": "bot", "bot": self.bot["id"]}, verdict)
        botstore.set_item(self.db, self.number, context={"drafts": drafts, "verdict": verdict})
        botstore.set_link(self.db, self.number, self.bot["id"], "judge", self.chat_id, "done", verdict)
        self.finished = True
        self.outcome = f"裁定：{verdict['summary']}"
        pushed = botflow.decide_push(self.config, self.number, verdict, judge=str(self.bot["id"]))
        return {"ok": True, "detail": verdict["summary"], "verdict": verdict, "push": pushed}

    def _make_item(self, args: Mapping[str, Any]) -> dict[str, Any]:
        title, description = _short(args.get("title"), 300), _short(args.get("description"), 6000)
        if not title or not description:
            return {"ok": False, "error": "标题和经过都要写。"}
        asker = _short(args.get("asker"), 64)
        # There is no message library yet, so "the same thing twice" is the same title from the same person.
        for row in botstore.items(self.db):
            if row["title"] == title and str((row.get("context") or {}).get("asker") or "") == asker:
                return {"ok": True, "item": row["number"], "detail": f"已经有这件事了：#{row['number']}", "duplicate": True}
        context: dict[str, Any] = {"asker": asker} if asker else {}
        # The pictures the owner sent with this matter travel with the item: the page shows them,
        # and the locators are shown them as pictures rather than as file names.
        files = chat_attachments(self.db, self.chat_id)
        # Pictures the collector looked at with capture_screen ride along on the same channel as the owner's own.
        for entry in self.screenshots:
            if isinstance(entry, Mapping) and entry.get("path") and all(entry["path"] != kept.get("path") for kept in files):
                files.append({"path": str(entry["path"]), "url": str(entry.get("url") or "")})
        files = files[: launcher.MAX_IMAGES]
        if files:
            context["screenshots"] = [entry["url"] for entry in files if entry["url"]]
            context["screenshot_paths"] = [entry["path"] for entry in files]
        # What kind of matter it is decides where it comes out; one that was not said to be anything is a bug.
        said = str(args.get("task_type") or "debug")
        item = botstore.create_item(
            self.db, self.bot["id"], self.chat_id, title, description, _short(args.get("done_means"), 500),
            context=context or None, task_type=said if said in catalog.TASK_TYPES else "debug", made_by="bot",
        )
        number = int(item["number"])
        botstore.append(self.db, self.chat_id, "card", None, {"card": "item", "item": number, "title": title, "status": item["status"]})
        # The item goes down the flow from the bot that made it: whoever is wired in below this one gets its turn.
        botstore.set_status(self.db, number, "working", {"kind": "bot", "bot": self.bot["id"]}, note="派出去了")
        started = botflow.dispatch(self.config, number, from_bot=str(self.bot["id"]))
        self.outcome = f"已建事项 #{number}：{title}"
        return {"ok": True, "item": number, "detail": f"#{number} · {title}", "dispatched": started}


    # ------------------------------------------------------------ the fixer's working copy

    def _work(self) -> Path | None:
        """Where this item's working copy is, as the flow wrote it on the item before the fixer's turn. None when there is none."""
        context = self.item.get("context") if self.item else None
        work = context.get("work") if isinstance(context, Mapping) else None
        return Path(str(work["work"])) if isinstance(work, Mapping) and work.get("work") else None

    def _no_work(self) -> dict[str, Any]:
        return {"ok": False, "error": "这件事没有工作副本。"}

    def _fix_read(self, args: Mapping[str, Any]) -> dict[str, Any]:
        work = self._work()
        if work is None:
            return self._no_work()
        try:
            page = botfix.read(work, args.get("path"), _int(args.get("start"), 1, 1, 10**7), _int(args.get("count"), 120, 1, 400))
        except botfix.FixError as exc:
            return {"ok": False, "error": exc.message}
        return {"ok": True, **page, "text": "\n".join(f"{page['start'] + index}: {line}" for index, line in enumerate(page["lines"]))}

    def _fix_edit(self, args: Mapping[str, Any]) -> dict[str, Any]:
        work = self._work()
        if work is None:
            return self._no_work()
        path = botfix.inside(work, args.get("path"))
        if path is None or not path.is_file():
            return {"ok": False, "error": "工作副本里没有这个文件。路径要从工作副本里写起，不能带 .git。"}
        old, new = str(args.get("old") or ""), str(args.get("new") or "")
        if not old:
            return {"ok": False, "error": "old 要写上要被换掉的几行。"}
        try:
            # The bytes as they are: read_text would turn a Windows line end into a plain one, and writing that back
            # would show every line of the file as changed.
            text = path.read_bytes().decode("utf-8")
        except (UnicodeDecodeError, OSError):
            return {"ok": False, "error": "这个文件不是 UTF-8 文本，改不了。"}
        found = text.count(old)
        if found != 1 and "\r\n" in text and "\n" in old.replace("\r\n", "\n"):
            # The file holds Windows line ends, which fix_read does not show: the same lines are matched as the file keeps them.
            crlf_old = old.replace("\r\n", "\n").replace("\n", "\r\n")
            if text.count(crlf_old) == 1:
                old, new, found = crlf_old, new.replace("\r\n", "\n").replace("\n", "\r\n"), 1
        if found != 1:
            # An edit that lands in more than one place, or in none, is refused rather than guessed at.
            return {"ok": False, "error": "要换的那几行在工作副本里没找到，请照文件原样抄。" if not found else f"要换的那几行出现了 {found} 次，请多带几行上下文，让它只出现一次。"}
        try:
            written = botfix.write(work, args.get("path"), text.replace(old, new, 1))
        except botfix.FixError as exc:
            return {"ok": False, "error": exc.message}
        return {"ok": True, **written, "replaced": 1}

    def _fix_write(self, args: Mapping[str, Any]) -> dict[str, Any]:
        work = self._work()
        if work is None:
            return self._no_work()
        try:
            return {"ok": True, **botfix.write(work, args.get("path"), args.get("content"))}
        except botfix.FixError as exc:
            return {"ok": False, "error": exc.message}

    def _fix_diff(self, args: Mapping[str, Any]) -> dict[str, Any]:
        work = self._work()
        if work is None:
            return self._no_work()
        try:
            files = botfix.changes(work)
        except botfix.FixError as exc:
            return {"ok": False, "error": exc.message}
        done = subprocess.run(["git", "-C", str(work), "diff", "--no-color"], capture_output=True, text=True, timeout=30, check=False)
        return {
            "ok": True, "files": [{"path": entry["path"], "status": entry["status"]} for entry in files],
            "diff": (done.stdout or "")[-MAX_TOOL_TEXT:],
        }

    def _submit_fix(self, args: Mapping[str, Any]) -> dict[str, Any]:
        work = self._work()
        if self.number is None:
            return {"ok": False, "error": "这一轮没有关联事项。"}
        if work is None:
            return self._no_work()
        summary = _short(args.get("summary"), 4000)
        if not summary:
            return {"ok": False, "error": "修复摘要要写清改了什么、为什么这样改。"}
        try:
            files = botfix.changes(work)
        except botfix.FixError as exc:
            return {"ok": False, "error": exc.message}
        # Only the names travel with the item: what the files hold is read from the copy again when the merge request is made.
        kept = [{"path": entry["path"], "status": entry["status"]} for entry in files]
        if not kept:
            return {"ok": False, "error": "工作副本里还没有改动。用 fix_edit 或 fix_write 改了再交。"}
        unreadable = [entry["path"] for entry in files if entry.get("binary") or entry.get("oversize")]
        if unreadable:
            return {"ok": False, "error": "这些文件不是文本，或者太大了，带不进合并请求：" + "、".join(unreadable[:5])}
        fix = {"summary": summary, "tests": _short(args.get("tests"), 500) or "没有跑测试", "files": kept}
        botstore.add_event(self.db, self.number, "fix", {"kind": "bot", "bot": self.bot["id"]}, fix)
        botstore.set_item(self.db, self.number, context={"fix": fix})
        botstore.set_link(self.db, self.number, self.bot["id"], "fixer", self.chat_id, "done", fix)
        self.finished = True
        self.outcome = f"修复交了：{_short(summary, 120)}"
        return {"ok": True, "detail": summary[:200], "fix": fix}


_HANDLERS: dict[str, Callable[[Toolbox, Mapping[str, Any]], dict[str, Any]]] = {
    "sls_plan": Toolbox._sls_plan,
    "sls_logs": Toolbox._sls_logs,
    "dws_tables": Toolbox._dws_tables,
    "dws_schema": Toolbox._dws_schema,
    "dws_query": Toolbox._dws_query,
    "code_search": Toolbox._code_search,
    "code_read": Toolbox._code_read,
    "capture_screen": Toolbox._capture_screen,
    "run_command": Toolbox._run_command,
    "submit_report": Toolbox._submit_report,
    "ask_owner": Toolbox._ask,
    "submit_verdict": Toolbox._submit_verdict,
    "make_item": Toolbox._make_item,
    "fix_read": Toolbox._fix_read,
    "fix_edit": Toolbox._fix_edit,
    "fix_write": Toolbox._fix_write,
    "fix_diff": Toolbox._fix_diff,
    "submit_fix": Toolbox._submit_fix,
}
