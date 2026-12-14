#!/usr/bin/env python3
"""What a bot can do with its hands: read logs, read the warehouse, read code, hand in its work.

Every tool only reads the outside world: the scripts it runs query, and the
only things written are rows in the bots' own store. A tool answers with a
plain dict that is safe to put in a journal row and in a model's message; no
credential, no provider body and no absolute path is in one.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

import botflow
import botstore
import launcher

PLUGIN_DIR = Path(__file__).resolve().parent
SLS_SCRIPT = PLUGIN_DIR / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_query.py"
DWS_SCRIPT = PLUGIN_DIR / "skills" / "hlj-db-query" / "scripts" / "dws_query.py"
SLS_KEY_ENV = launcher.SLS_KEY_ENV
DWS_ENV = ("HLJ_DWS_HOST", "HLJ_DWS_PORT", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")
DWS_REQUIRED = ("HLJ_DWS_HOST", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")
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


def run_script(script: Path, argv: list[str], config: Mapping[str, Any], timeout: int = SCRIPT_TIMEOUT) -> dict[str, Any]:
    """Run one of the query scripts and read what it printed. Its own words are kept short."""
    try:
        done = subprocess.run(
            [sys.executable, str(script), *argv], cwd=str(script.parent), env=child_env(config),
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
    except (OSError, ValueError):
        return None
    return resolved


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
    "minutes": {"type": "integer", "description": "往前查多少分钟，默认 30"},
    "limit": {"type": "integer", "description": "最多返回多少条，默认 20，最大 50"},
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
    "submit_report": _function("submit_report", "交出你的定位报告。交了就结束这一轮。", {
        "category": {"type": "string", "description": "类别：代码缺陷、配置、数据、上游依赖、用法问题、证据不足"},
        "root_cause": {"type": "string", "description": "你认为的根因；查不到就写查不到"},
        "location": {"type": "string", "description": "代码位置：相对路径 + 类名或方法名 + 行号"},
        "evidence": {"type": "array", "items": {"type": "string"}, "description": "证据：日志原文、库里的记录、代码片段，每条写清出处"},
        "confidence": {"type": "number", "description": "0 到 1"},
        "gaps": {"type": "array", "items": {"type": "string"}, "description": "没查到的、没法确认的"},
        "summary": {"type": "string", "description": "两三句话说完"},
    }, ("root_cause", "summary")),
    "ask_owner": _function("ask_owner", "问主人一个你查不下去的问题。问了就把事项交给主人，这一轮结束。", {
        "question": {"type": "string", "description": "要问什么"},
        "options": {"type": "array", "items": {"type": "string"}, "description": "给主人的选项，可省略"},
        "recommended": {"type": "integer", "description": "推荐第几个选项，从 0 开始"},
    }, ("question",)),
    "submit_verdict": _function("submit_verdict", "交出裁定和两段稿子。交了就结束这一轮。", {
        "decision": {"type": "string", "description": "裁定：采信某个定位员的结论，或证据不足、判不了"},
        "chosen": {"type": "array", "items": {"type": "string"}, "description": "采信了哪些定位员：qwen、ds、glm"},
        "summary": {"type": "string", "description": "一句话结论"},
        "reasoning": {"type": "string", "description": "凭什么采信：哪条证据对得上"},
        "confidence": {"type": "number", "description": "0 到 1"},
        "feedback": {"type": "string", "description": "给提问同事看的摘要：不写内部标识，不写操作步骤"},
        "report": {"type": "string", "description": "给研发看的报告：结论、位置、证据"},
    }, ("decision", "summary", "feedback", "report")),
    "make_item": _function("make_item", "把同事反馈的一件事建成一个事项，并派给三个定位员。同一件事只建一次。", {
        "title": {"type": "string", "description": "一句话说清是什么事"},
        "description": {"type": "string", "description": "原话、截图里看到的内容、发生的时间"},
        "done_means": {"type": "string", "description": "做到什么算查完"},
        "asker": {"type": "string", "description": "提问的同事"},
    }, ("title", "description")),
}
# What each part of a turn may hold. A bot talking in its own chat reads and asks; only
# the bot that owes an item hands one in.
TOOLS_BY_ROLE: dict[str, tuple[str, ...]] = {
    "locator": ("sls_plan", "sls_logs", "dws_tables", "dws_schema", "dws_query", "code_search", "code_read", "submit_report", "ask_owner"),
    "judge": ("submit_verdict", "ask_owner"),
    "intake": ("make_item", "ask_owner"),
    "talk": ("sls_plan", "sls_logs", "dws_tables", "dws_schema", "dws_query", "code_search", "code_read", "ask_owner"),
}
TOOL_LABEL: dict[str, str] = {
    "sls_plan": "确认服务名", "sls_logs": "查日志", "dws_tables": "列数仓表", "dws_schema": "看表结构",
    "dws_query": "查数仓", "code_search": "搜代码", "code_read": "读代码", "submit_report": "交报告",
    "ask_owner": "向主人提问", "submit_verdict": "交裁定", "make_item": "建事项",
}


def step_label(name: str, args: Mapping[str, Any]) -> str:
    """What the page shows for one tool step: what was done, and to what."""
    label = TOOL_LABEL.get(name, name)
    if name in ("sls_plan", "sls_logs"):
        parts = [str(args.get("environment") or "prod"), str(args.get("service") or ""), str(args.get("trace_id") or args.get("keyword") or "")]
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
    if name == "make_item":
        return f"{label} · {_short(args.get('title'), 40)}"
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

    @property
    def number(self) -> int | None:
        return int(self.item["number"]) if self.item else None

    def allowed(self) -> tuple[str, ...]:
        return TOOLS_BY_ROLE.get(self.role, TOOLS_BY_ROLE["talk"])

    def specs(self) -> list[dict[str, Any]]:
        return [TOOL_SPECS[name] for name in self.allowed()]

    def call(self, name: str, args: Mapping[str, Any] | None = None) -> dict[str, Any]:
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
        argv = ["--environment", environment, "--service", service, "--minutes", str(minutes), "--limit", str(limit), "--timeout", "90"]
        if trace_id:
            argv += ["--trace-id", trace_id]
        if keyword:
            argv += ["--keyword", keyword]
        if plan:
            argv.append("--plan")
        result = run_script(SLS_SCRIPT, argv, self.config)
        result.setdefault("detail", f"{environment} · {service} · {minutes} 分钟")
        return result

    def _sls_plan(self, args: Mapping[str, Any]) -> dict[str, Any]:
        return self._sls(args, True)

    def _sls_logs(self, args: Mapping[str, Any]) -> dict[str, Any]:
        return self._sls(args, False)

    def _dws(self, argv: list[str], detail: str) -> dict[str, Any]:
        result = run_script(DWS_SCRIPT, argv, self.config)
        result.setdefault("detail", detail)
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
            return {"ok": False, "error": "这台机器上没有代码快照。"}
        needle = str(args.get("query") or "").strip()
        if not needle:
            return {"ok": False, "error": "要搜什么？"}
        limit, lowered, hits, scanned = _int(args.get("limit"), 40, 1, 200), needle.lower(), [], 0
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
                    hits.append({
                        "path": path.relative_to(root).as_posix(),
                        "line": number,
                        "text": line.strip()[:300],
                    })
                    if len(hits) >= limit:
                        break
            if len(hits) >= limit:
                break
        return {"ok": True, "detail": f"{needle} · {len(hits)} 处", "hits": hits, "scanned": scanned}

    def _code_read(self, args: Mapping[str, Any]) -> dict[str, Any]:
        root = self._code_root()
        if root is None:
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
            botstore.set_item(self.db, self.number, wait_event=f"{self.bot['name']} 有问题要你回答：{_cut(question, 120)}")
        self.finished, self.outcome = True, f"我有个问题要你回答：{question}"
        return {"ok": True, "detail": question[:120], "ask": ask["id"]}

    def _submit_report(self, args: Mapping[str, Any]) -> dict[str, Any]:
        if self.number is None:
            return {"ok": False, "error": "这一轮没有关联事项。"}
        report = normalize_report(args)
        if not report["root_cause"] and not report["summary"]:
            return {"ok": False, "error": "报告里至少要写根因或结论。"}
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
        drafts = {
            "feedback": str(args.get("feedback") or "").strip()[:4000],
            "report": str(args.get("report") or "").strip()[:6000],
        }
        drafts["errors"] = check_drafts(drafts)
        verdict = {
            "decision": _short(args.get("decision"), 200),
            "chosen": [_short(item, 20) for item in chosen][:3] if isinstance(chosen, list) else [],
            "summary": _short(args.get("summary"), 800),
            "reasoning": _short(args.get("reasoning"), 1500),
            "confidence": round(float(confidence), 3) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None,
            "drafts": drafts,
        }
        if not verdict["decision"] or not verdict["summary"]:
            return {"ok": False, "error": "裁定至少要写结论和一句话说明。"}
        botstore.add_event(self.db, self.number, "verdict", {"kind": "bot", "bot": self.bot["id"]}, verdict)
        botstore.set_item(self.db, self.number, context={"drafts": drafts, "verdict": verdict})
        botstore.set_link(self.db, self.number, self.bot["id"], "judge", self.chat_id, "done", verdict)
        self.finished = True
        self.outcome = f"裁定：{verdict['summary']}"
        pushed = botflow.decide_push(self.config, self.number, verdict)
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
        item = botstore.create_item(
            self.db, self.bot["id"], self.chat_id, title, description, _short(args.get("done_means"), 500),
            context={"asker": asker} if asker else None, task_type="debug", made_by="bot",
        )
        number = int(item["number"])
        botstore.append(self.db, self.chat_id, "card", None, {"card": "item", "item": number, "title": title, "status": item["status"]})
        botstore.set_status(self.db, number, "working", {"kind": "bot", "bot": self.bot["id"]}, note="派给三个定位员")
        started = botflow.dispatch(self.config, number)
        self.outcome = f"已建事项 #{number}：{title}"
        return {"ok": True, "item": number, "detail": f"#{number} · {title}", "dispatched": started}


_HANDLERS: dict[str, Callable[[Toolbox, Mapping[str, Any]], dict[str, Any]]] = {
    "sls_plan": Toolbox._sls_plan,
    "sls_logs": Toolbox._sls_logs,
    "dws_tables": Toolbox._dws_tables,
    "dws_schema": Toolbox._dws_schema,
    "dws_query": Toolbox._dws_query,
    "code_search": Toolbox._code_search,
    "code_read": Toolbox._code_read,
    "submit_report": Toolbox._submit_report,
    "ask_owner": Toolbox._ask,
    "submit_verdict": Toolbox._submit_verdict,
    "make_item": Toolbox._make_item,
}
