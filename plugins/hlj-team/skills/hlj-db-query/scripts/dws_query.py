#!/usr/bin/env python3
"""Read-only lookup in the data warehouse copy of the HLJ business databases.

The connection comes from the environment only (HLJ_DWS_HOST, HLJ_DWS_PORT,
HLJ_DWS_USER, HLJ_DWS_PASSWORD) and is never printed or written anywhere.
One SELECT (or WITH … SELECT) against emr_dlf.* is all this runs; anything
else is refused before a connection is opened.

    dws_query.py tables [--db beta] [--like customer%]
    dws_query.py schema emr_dlf.hlj_ods.<prefix>__<table>
    dws_query.py query --sql "SELECT …"      (also --sql-file PATH, or stdin)

The warehouse copies refresh once a night, so every result carries the latest
update time of each table it read: "not in the warehouse" is not "never written".
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterator

CATALOG = "emr_dlf"
ALLOWED_SCHEMAS = ("hlj_ods", "hlj_dwd", "hlj_dim", "hlj_dws", "hlj_ads")
MAX_ROWS = 200
MAX_OFFSET = 1000
QUERY_TIMEOUT = 30
MAX_SQL_CHARS = 4000
MAX_OUTPUT_CHARS = 20000
MAX_CELL_CHARS = 80
MAX_CALLS_PER_TASK = 25
MAX_TABLE_NAMES = 120
USAGE_FILE = ".dws-usage.json"
USAGE_ENV = "HLJ_DWS_USAGE_FILE"
FRESHNESS_FILE = ".dws-freshness.json"

# Business database -> the prefix the warehouse puts on its copied tables.
DB_ALIASES = {
    "beta": ("hlj_sale_center_statistics__beta__",),
    "user_order": ("hlj_user_order__user_order__",),
    "order_center": ("hlj_tidb__order_center__", "hlj_polar__order_center__"),
    "finance": ("hlj_finance__finance__",),
    "pay_center": ("hlj_framework__pay_center__",),
    "merchant": ("hlj_hcy__merchant_center__",),
    "recommend": ("hlj_pi_xiu__beta_recommend__", "hlj_sale_center_statistics__beta_recommend__"),
    "pi_xiu": ("hlj_pi_xiu__pi_xiu__",),
    "wedding": ("hlj_db__wedding__",),
    "store_sale": ("hlj_hplus__hlj_store_sale__",),
}

# Where a table's own "how fresh am I" comes from, in order of preference.
TIME_COLUMNS = ("updated_at", "update_time", "modify_time", "gmt_modified", "db_updated_at",
                "modified_at", "etl_time", "create_time", "created_at")

# A statement that starts with SELECT or WITH cannot change data by itself;
# these are the pieces through which it still could.
FORBIDDEN_WORDS = frozenset(
    "INTO OUTFILE DUMPFILE SLEEP BENCHMARK LOAD_FILE HANDLER PREPARE EXECUTE DEALLOCATE".split()
)
# Words after which a parenthesis opens a subquery rather than a function call.
_BEFORE_SUBQUERY = frozenset(
    "SELECT FROM JOIN STRAIGHT_JOIN IN EXISTS AS VALUES UNION EXCEPT INTERSECT MINUS ON USING "
    "WHERE AND OR NOT XOR CASE WHEN THEN ELSE DISTINCT ALL ANY SOME LATERAL BY HAVING LIMIT OFFSET "
    "ORDER GROUP PARTITION WINDOW OVER INTO SET UNNEST ARRAY TABLE".split()
)
# Words that end a table reference: none of them can be its alias.
_CLAUSE_WORDS = frozenset(
    "WHERE GROUP ORDER LIMIT HAVING UNION EXCEPT MINUS INTERSECT ON USING SET WINDOW QUALIFY "
    "PARTITION FOR INTO SELECT AS NATURAL STRAIGHT_JOIN CROSS INNER LEFT RIGHT FULL OUTER SEMI ANTI "
    "ASOF JOIN LATERAL WITH DUPLICATE SAMPLE TABLESAMPLE SETTINGS USE FETCH RECURSIVE".split()
)
_JOIN_MODIFIERS = frozenset("NATURAL LEFT RIGHT INNER OUTER CROSS FULL SEMI ANTI ASOF LATERAL".split())

ENV_NAMES = ("HLJ_DWS_HOST", "HLJ_DWS_PORT", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")
REQUIRED_ENV_NAMES = ("HLJ_DWS_HOST", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")

_ALLOWED_TABLE = re.compile(rf"^{CATALOG}\.({'|'.join(ALLOWED_SCHEMAS)})\.[A-Za-z0-9_]+$")
_DOTTED = re.compile(r"\b[A-Za-z_][A-Za-z0-9_$]*(?:\.[A-Za-z_][A-Za-z0-9_$]*){1,2}\b")
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*|\d+(?:\.\d+)?|[(),;.]|\S")
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_COLUMN_LINE = re.compile(r"^\s*`([^`]+)`\s+(\S+(?:\([^)]*\))?)\s*(?:COMMENT\s+'((?:[^']|'')*)')?\s*,?\s*$")
_SECRET_COLUMN = re.compile(r"pass|pwd|secret|token|salt|credential|cookie|authorization", re.I)

_MASKS = (
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~-]{12,}"), "Bearer ***"),
    (re.compile(r'(?i)("?(?:password|passwd|pwd|secret|token|access[_-]?key|authorization|cookie)"?\s*[:=]\s*"?)([^"\s,;&}]+)'), r"\1***"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "<jwt>"),
    (re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"), lambda m: m.group(0)[:4] + "**********" + m.group(0)[-4:]),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), lambda m: m.group(0)[:3] + "****" + m.group(0)[-4:]),
)


class Refused(Exception):
    """The statement is not something this tool runs. Nothing was sent."""


def mask_text(value: str) -> str:
    masked = value
    for pattern, replacement in _MASKS:
        masked = pattern.sub(replacement, masked)
    return masked


def fail(message: str, code: int = 1) -> None:
    print(json.dumps({"ok": False, "error": mask_text(message)[:500]}, ensure_ascii=False, indent=2))
    raise SystemExit(code)


# ---------------------------------------------------------------- statement checks

def blank_out(sql: str) -> str:
    """The statement with literals, quoted identifiers and comments replaced by spaces.

    Same length as the input, so a position found here is a position in the statement.
    """
    out = list(sql)
    i, n = 0, len(sql)
    while i < n:
        if sql[i] in "'\"`":
            quote = sql[i]
            j = i + 1
            while j < n and sql[j] != quote:
                j += 2 if sql[j] == "\\" else 1
            if j >= n:
                raise Refused("SQL 里有没闭合的引号。")
            end = j + 1
        elif (sql.startswith("--", i) and (i + 2 >= n or sql[i + 2].isspace())) or sql[i] == "#":
            end = sql.find("\n", i)
            end = n if end < 0 else end
        elif sql.startswith("/*", i):
            if sql.startswith("/*!", i):
                raise Refused("不支持可执行注释（/*! */）。")
            end = sql.find("*/", i + 2)
            if end < 0:
                raise Refused("SQL 里有没闭合的注释。")
            end += 2
        else:
            i += 1
            continue
        for k in range(i, end):
            out[k] = " "
        i = end
    return "".join(out)


def tokens(code: str) -> Iterator[tuple[str, int, int, bool]]:
    """(token, position, parenthesis depth, inside a function call's parentheses)."""
    stack: list[bool] = []
    previous = "("
    for match in _TOKEN.finditer(code):
        token = match.group(0)
        if token == "(":
            # A word right before the parenthesis that is no keyword names the function.
            stack.append(bool(_IDENTIFIER.match(previous)) and previous.upper() not in _BEFORE_SUBQUERY)
        elif token == ")":
            if not stack:
                raise Refused("括号不配对。")
            stack.pop()
        yield token, match.start(), len(stack), bool(stack and stack[-1])
        previous = token


def _skip_parens(toks: list[tuple[str, int, int, bool]], i: int, stop: int = -1) -> int:
    """Index just past the parenthesis that the token at ``i`` opens."""
    if i >= len(toks) or toks[i][0] != "(":
        return i
    depth, j = 1, i + 1
    while j < len(toks) and depth:
        depth += (toks[j][0] == "(") - (toks[j][0] == ")")
        j += 1
    if depth or (stop >= 0 and j > stop):
        raise Refused("括号不配对。")
    return j


def _after_alias(toks: list[tuple[str, int, int, bool]], i: int) -> tuple[int, str | None]:
    """Skip an optional ``AS alias`` after a table or subquery; return the new index and the alias."""
    if i < len(toks) and toks[i][0].upper() == "AS" and not toks[i][3]:
        i += 1
        if i < len(toks) and _IDENTIFIER.match(toks[i][0]) and toks[i][0].upper() not in _CLAUSE_WORDS:
            return i + 1, toks[i][0]
        return i, None
    if (i < len(toks) and _IDENTIFIER.match(toks[i][0]) and not toks[i][3]
            and toks[i][0].upper() not in _CLAUSE_WORDS and not toks[i][0][0].isdigit()):
        return i + 1, toks[i][0]
    return i, None


def _read_name(toks: list[tuple[str, int, int, bool]], i: int, stop: int) -> tuple[str, int]:
    """A possibly dotted identifier starting at ``i``; (name, index after it)."""
    if i >= stop or not _IDENTIFIER.match(toks[i][0]):
        return "", i
    name, i = toks[i][0], i + 1
    while i + 1 < stop and toks[i][0] == "." and _IDENTIFIER.match(toks[i + 1][0]):
        name, i = f"{name}.{toks[i + 1][0]}", i + 2
    return name, i


def _cte_names(toks: list[tuple[str, int, int, bool]]) -> set[str]:
    """The names defined by a leading WITH clause: they may stand for a table later on."""
    names: set[str] = set()
    if not toks or toks[0][0].upper() != "WITH":
        return names
    i = 2 if len(toks) > 1 and toks[1][0].upper() == "RECURSIVE" else 1
    while i < len(toks):
        if not _IDENTIFIER.match(toks[i][0]) or toks[i][0].upper() in _CLAUSE_WORDS or toks[i][2]:
            raise Refused("WITH 后面只能跟公共表定义（名字 AS (SELECT …)）。")
        names.add(toks[i][0])
        i = _skip_parens(toks, i + 1)
        if i >= len(toks) or toks[i][0].upper() != "AS" or i + 1 >= len(toks) or toks[i + 1][0] != "(":
            raise Refused("公共表要写成「名字 AS (SELECT …)」。")
        i = _skip_parens(toks, i + 1)
        if i < len(toks) and toks[i][0] == ",":
            i += 1
            continue
        break
    return names


def check_tables(code: str) -> list[str]:
    """Every warehouse copy the statement reads, after making sure it names nothing else.

    Two checks hold together. A FROM/JOIN target must be written in full
    (emr_dlf.<schema>.<table>), a common-table expression, or a subquery. And
    every ``x.y`` reference must be bound to an alias or common table that this
    statement defined. So there is no way to name a table outside the copies,
    not even through information_schema or mysql.*.
    """
    toks = list(tokens(code))
    aliases = _cte_names(toks)
    tables: list[str] = []
    ranges = [(0, len(toks))]
    while ranges:
        start, stop = ranges.pop()
        i = start
        while i < stop:
            if toks[i][0].upper() not in ("FROM", "JOIN", "STRAIGHT_JOIN") or toks[i][3]:
                i += 1
                continue
            i += 1
            while i < stop and toks[i][0].upper() in _JOIN_MODIFIERS:
                i += 1
            while True:
                if i >= stop:
                    raise Refused("FROM/JOIN 后面没有表。")
                if toks[i][0] == "(":
                    # A subquery: its alias follows its closing parenthesis. Its body is
                    # scanned as a range of its own once this table list is done.
                    opening, close = i, _skip_parens(toks, i, stop)
                    i, alias = _after_alias(toks, close)
                    if alias:
                        aliases.add(alias)
                    ranges.append((opening + 1, close - 1))
                    if i < stop and toks[i][0] == ",":
                        i += 1
                        continue
                    break
                name, after = _read_name(toks, i, stop)
                if not name or (name not in aliases and not _ALLOWED_TABLE.match(name)):
                    raise Refused(
                        f"表名要写全，且只能是数仓副本表：{CATALOG}.hlj_ods.<表名>（收到 {name[:60] or '空'}；"
                        "业务库对应的表名前缀见 tables 子命令）。")
                if name not in tables and name not in aliases:
                    tables.append(name)
                i = after
                i, alias = _after_alias(toks, i)
                if alias:
                    aliases.add(alias)
                if i < stop and toks[i][0] == ",":
                    i += 1
                    continue
                break
    for match in _DOTTED.finditer(code):
        name = match.group(0)
        if name.count(".") == 2:
            if not _ALLOWED_TABLE.match(name):
                raise Refused(f"只能查 {CATALOG} 下的副本表，{name} 不在范围内。")
            if name not in tables:
                tables.append(name)
        elif name.split(".")[0] not in aliases:
            raise Refused(
                f"{name}：{name.split('.')[0]} 不是本语句里定义过的表别名。引用列请写「别名.列名」，表请写全名。")
    return tables


def clamp_limit(text: str) -> tuple[str, str]:
    """Cap the row count of the statement's own LIMIT, or add one; (statement, note)."""
    toks = [t for t in tokens(blank_out(text)) if t[2] == 0 and not t[3]]
    limit = next((k for k in range(len(toks) - 1, -1, -1) if toks[k][0].upper() == "LIMIT"), None)
    if limit is None:
        return f"{text} LIMIT {MAX_ROWS}", f"未写 LIMIT，已加上 LIMIT {MAX_ROWS}"
    if limit + 1 >= len(toks) or not toks[limit + 1][0].isdigit():
        raise Refused("LIMIT 只支持「LIMIT n」「LIMIT n OFFSET m」或「LIMIT m, n」。")
    count, offset = toks[limit + 1], ("0", 0)
    if limit + 3 < len(toks) and toks[limit + 2][0] in (",", "OFFSET", "offset") and toks[limit + 3][0].isdigit():
        count, offset = toks[limit + 3], toks[limit + 1]
    if int(offset[0]) > MAX_OFFSET:
        raise Refused(f"OFFSET 不能超过 {MAX_OFFSET}，请改成用主键或时间范围缩小查询。")
    if int(count[0]) > MAX_ROWS:
        return f"{text[:count[1]]}{MAX_ROWS}{text[count[1] + len(count[0]):]}", f"LIMIT 已从 {count[0]} 改为 {MAX_ROWS}"
    return text, ""


def prepare(sql: str) -> tuple[str, list[str], str]:
    """Validate one statement; (statement to run, tables it reads, note)."""
    text = sql.strip()
    if not text:
        raise Refused("SQL 为空。")
    if len(text) > MAX_SQL_CHARS:
        raise Refused(f"SQL 超过 {MAX_SQL_CHARS} 字符，请简化。")
    if text.endswith(";"):
        text = text[:-1].rstrip()
    code = blank_out(text)
    if ";" in code:
        raise Refused("一次只能执行一条语句。")
    toks = list(tokens(code))
    head = toks[0][0].upper() if toks else ""
    if head not in ("SELECT", "WITH"):
        raise Refused("只放行 SELECT 查询。找表用 tables 子命令，看字段用 schema 子命令。")
    bad = sorted({t[0].upper() for t in toks} & FORBIDDEN_WORDS)
    if bad:
        raise Refused(f"包含不允许的关键字：{'、'.join(bad)}。")
    for token, _, depth, in_function in toks:
        if depth or in_function:
            continue
        if token.upper() == "SELECT":
            break
        if token.upper() in ("UPDATE", "DELETE", "INSERT", "REPLACE"):
            raise Refused("WITH 后面只能跟 SELECT。")
    tables = check_tables(code)
    text, note = clamp_limit(text)
    code = blank_out(text)
    position = next(t[1] for t in tokens(code) if t[2] == 0 and not t[3] and t[0].upper() == "SELECT") + len("SELECT")
    if not code[position:].lstrip().startswith("/*"):
        text = f"{text[:position]} /*+ SET_VAR(query_timeout={QUERY_TIMEOUT}) */{text[position:]}"
    return text, tables, note


# ---------------------------------------------------------------- warehouse access

def connection_settings() -> dict[str, Any]:
    values = {name: os.environ.get(name, "").strip() for name in ENV_NAMES}
    missing = [name for name in REQUIRED_ENV_NAMES if not values[name]]
    if missing:
        fail("数仓连接未配置：缺少环境变量 " + "、".join(missing) + "。", 3)
    try:
        port = int(values["HLJ_DWS_PORT"] or 9030)
    except ValueError:
        fail("HLJ_DWS_PORT 不是整数。", 3)
    return {"host": values["HLJ_DWS_HOST"], "port": port, "user": values["HLJ_DWS_USER"],
            "password": values["HLJ_DWS_PASSWORD"], "charset": "utf8mb4", "autocommit": True,
            "connect_timeout": 10, "read_timeout": QUERY_TIMEOUT + 10, "write_timeout": 20}


def connect():
    settings = connection_settings()
    try:
        import pymysql
    except ImportError:
        fail("本机 python3 没有 pymysql，请先安装：python3 -m pip install pymysql", 3)
    return pymysql.connect(**settings)


def usage_path() -> Path:
    """Where the calls of this task are counted: the file the caller names, else one in the working directory.

    A caller that runs many tasks from one directory names a file of its own for each, so that the budget of one
    task is never spent by another.
    """
    named = os.environ.get(USAGE_ENV, "").strip()
    return Path(named) if named else Path.cwd() / USAGE_FILE


def count_call() -> int:
    """One call per invocation, kept in this task's own file; a task gets MAX_CALLS_PER_TASK."""
    path = usage_path()
    calls = 0
    try:
        calls = int(json.loads(path.read_text(encoding="utf-8")).get("calls", 0))
    except (OSError, ValueError, AttributeError):
        pass
    calls += 1
    if calls > MAX_CALLS_PER_TASK:
        fail(f"本任务的查表次数已用完（每个任务最多 {MAX_CALLS_PER_TASK} 次），请用已有结果作答并写明。", 4)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"calls": calls}), encoding="utf-8")
    except OSError:
        pass
    return calls


def _load_cache(name: str) -> dict[str, str]:
    try:
        data = json.loads((Path.cwd() / name).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(name: str, cache: dict[str, str]) -> None:
    try:
        (Path.cwd() / name).write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def columns_of(conn, table: str) -> list[tuple[str, str, str]]:
    """(column, type, comment) in table order, from the statement the warehouse shows."""
    with conn.cursor() as cursor:
        cursor.execute(f"SHOW CREATE TABLE {table}")
        row = cursor.fetchone()
    parsed = []
    for line in str(row[1]).splitlines():
        match = _COLUMN_LINE.match(line)
        if match:
            parsed.append((match.group(1), match.group(2), (match.group(3) or "").replace("''", "'")))
    if parsed:
        return parsed
    with conn.cursor() as cursor:
        cursor.execute(f"DESC {table}")
        return [(str(c[0]), str(c[1]), "") for c in cursor.fetchall()]


def freshness(conn, table: str, cache: dict[str, str]) -> str:
    """The newest update time in a table: where its copy of the business data stops."""
    if table not in cache:
        try:
            column = next((c for c, _, _ in columns_of(conn, table) if c in TIME_COLUMNS), "")
            if not column:
                cache[table] = "（没有可用的时间列）"
            else:
                with conn.cursor() as cursor:
                    cursor.execute(f"SELECT /*+ SET_VAR(query_timeout={QUERY_TIMEOUT}) */ MAX(`{column}`) FROM {table}")
                    row = cursor.fetchone()
                cache[table] = str(row[0]) if row and row[0] is not None else "空表"
        except Exception as exc:  # a failed lookup must not hide the rows themselves
            cache[table] = f"未知（{type(exc).__name__}）"
    return cache[table]


def _cell(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    return mask_text(str(value))[:MAX_CELL_CHARS]


def render(rows: list[tuple[Any, ...]], names: list[str]) -> str:
    header = ["| " + " | ".join(names) + " |", "|" + "---|" * len(names)]
    body = ["| " + " | ".join(("***" if _SECRET_COLUMN.search(n) else _cell(v)).replace("|", "\\|").replace("\n", " ") for v, n in zip(row, names)) + " |"
            for row in rows]
    kept, used = [], 0
    for line in body:
        if used + len(line) > MAX_OUTPUT_CHARS:
            break
        kept.append(line)
        used += len(line)
    if len(kept) < len(rows):
        kept.append(f"（结果过大，只显示前 {len(kept)} 行；请加条件或只选需要的列）")
    return "\n".join(header + kept)


def cmd_tables(conn, args: argparse.Namespace) -> str:
    if not args.db and not args.like:
        return ("可用的业务库别名（用 --db 选一个，再用 --like 缩小范围）：\n"
                + "\n".join(f"- {alias}：{prefix}" for alias, prefixes in DB_ALIASES.items() for prefix in prefixes))
    if any(ch in args.like for ch in "'\\"):
        fail("--like 里不能带引号或反斜杠。", 2)
    prefixes = DB_ALIASES[args.db] if args.db else [""]
    lines = []
    for prefix in prefixes:
        like = f"{prefix}{args.like.strip()}" if args.like.strip() else (f"{prefix}%" if prefix else "%")
        with conn.cursor() as cursor:
            cursor.execute(f"SHOW TABLES FROM {CATALOG}.hlj_ods LIKE %s", (like,))
            names = [str(r[0]) for r in cursor.fetchall()]
        label = "/".join(prefixes)
        lines.append(f"{label} 共 {len(names)} 张" + (f"（表名含 {args.like.strip()!r}）" if args.like.strip() else "") + "：")
        lines += [f"{CATALOG}.hlj_ods.{name}" for name in names[:MAX_TABLE_NAMES]]
        if len(names) > MAX_TABLE_NAMES:
            lines.append(f"…还有 {len(names) - MAX_TABLE_NAMES} 张未列出，请用 --like 缩小范围")
        if not names:
            lines.append("（没有匹配的表：换个关键词，或去掉 --db 直接按 --like 找）")
    return "\n".join(lines)


def cmd_schema(conn, args: argparse.Namespace) -> str:
    table = args.table.strip().replace("`", "")
    if not _ALLOWED_TABLE.match(table):
        fail(f"表名要写全：{CATALOG}.hlj_ods.<表名>（收到 {table[:80]}）。", 2)
    cache = _load_cache(FRESHNESS_FILE)
    lines = [f"{table}（最新更新时间 {freshness(conn, table, cache)}）"]
    _save_cache(FRESHNESS_FILE, cache)
    lines += [f"- {name} {kind}" + (f"  {comment}" if comment else "") + ("  [内容已隐藏]" if _SECRET_COLUMN.search(name) else "")
              for name, kind, comment in columns_of(conn, table)]
    return "\n".join(lines)


def cmd_query(conn, args: argparse.Namespace) -> str:
    if args.sql_file:
        sql = Path(args.sql_file).read_text(encoding="utf-8")
    elif args.sql is not None:
        sql = args.sql
    elif not sys.stdin.isatty():
        sql = sys.stdin.read()
    else:
        fail("请用 --sql 给出一条 SELECT（或 --sql-file / 标准输入）。", 2)
    statement, tables, note = prepare(sql)
    with conn.cursor() as cursor:
        cursor.execute(statement)
        rows, names = cursor.fetchall(), [str(d[0]) for d in cursor.description or []]
    cache = _load_cache(FRESHNESS_FILE)
    lines = ["数据截至（数仓每天凌晨同步一次，当天发生的数据看不到）："]
    lines += [f"- {table}：{freshness(conn, table, cache)}" for table in tables]
    _save_cache(FRESHNESS_FILE, cache)
    lines.append(f"共 {len(rows)} 行（单次上限 {MAX_ROWS} 行）" + (f"。{note}" if note else ""))
    return "\n".join(lines) + "\n" + render(rows, names)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dws_query.py", description="数仓副本表只读查询（单条 SELECT）。")
    sub = parser.add_subparsers(dest="command", required=True)
    tables = sub.add_parser("tables", help="列出副本表：先看别名，再按业务库/关键词缩小")
    tables.add_argument("--db", choices=sorted(DB_ALIASES), help="业务库别名")
    tables.add_argument("--like", default="", help="表名片段，可带 %% 通配")
    schema = sub.add_parser("schema", help="列出一张表的字段和注释")
    schema.add_argument("table")
    query = sub.add_parser("query", help="执行一条 SELECT，输出已打码")
    source = query.add_mutually_exclusive_group()
    source.add_argument("--sql", help="一条 SELECT/WITH 语句")
    source.add_argument("--sql-file", help="从文件读这条语句")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        count_call()
        conn = connect()
        try:
            output = {"tables": cmd_tables, "schema": cmd_schema, "query": cmd_query}[args.command](conn, args)
        finally:
            conn.close()
    except Refused as exc:
        fail(str(exc), 2)
    except SystemExit:
        raise
    except Exception as exc:
        fail(f"数仓查询失败：{type(exc).__name__}: {exc}", 1)
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
