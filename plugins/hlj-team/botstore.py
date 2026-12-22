"""The bots' store: chats, turns, items and everything said about them.

Its shape follows the item store of the app whose bot mode the panel copies.
An item belongs to one bot, carries one of six statuses, and whatever happens
to it — a report, a verdict, the owner's comment — is an event under it.

Bots never talk to each other in the air. One bot's work ends in this store
and the next one's begins from it, so the order of a job is written down
rather than remembered by a model.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

# Bumped when the schema below changes; stored in the file itself, as in the task store.
_SCHEMA_VERSION = 1

STATUSES = ("planned", "working", "waiting", "needs_you", "done", "canceled")
OPEN_STATUSES = ("planned", "working", "waiting", "needs_you")
CLOSED_STATUSES = ("done", "canceled")
# What a bot still owes for an item, and how far it got. A way out owes an item its delivery: it has a row of its own, under the way out's name.
LINK_ROLES = ("locator", "judge", "fixer", "outlet")
LINK_STATES = ("queued", "running", "done", "failed", "skipped")
FINISHED_LINKS = ("done", "failed", "skipped")
# What part a turn plays: reading the groups, localizing, judging, fixing, or just talking.
TURN_ROLES = ("intake", "locator", "judge", "fixer", "talk")
TURN_STATES = ("queued", "running", "done", "failed", "interrupted")
LIVE_TURN_STATES = ("queued", "running")
ORIGINS = ("owner", "flow", "automation")
# Who wrote a chat row: the owner, the chat's own bot, or the request another bot's work produced.
ROLES = ("owner", "bot", "request")
KINDS = ("message", "tool_call", "turn", "card")
# What a bot asks its owner: a question it cannot answer itself, or a look at what it is about to send.
ASK_KINDS = ("question", "push_confirm")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id(length: int = 32) -> str:
    return uuid.uuid4().hex[:length]


def home_chat_id(bot_id: str) -> str:
    return f"home-{bot_id}"


def item_chat_id(bot_id: str, item_number: int) -> str:
    return f"item-{int(item_number)}-{bot_id}"


def _loads(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _decode(row: sqlite3.Row | None, *fields: str) -> dict[str, Any] | None:
    """A row with its JSON columns read into plain values under the shorter name."""
    if row is None:
        return None
    value = dict(row)
    for field in fields:
        raw = value.pop(f"{field}_json", None)
        default: Any = [] if field == "options" else {}
        value[field] = _loads(raw, default)
    return value


def _connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(str(path), timeout=15, isolation_level="IMMEDIATE")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    # The panel and every turn write here; running the schema on each connection is overhead once the file exists.
    if conn.execute("PRAGMA user_version").fetchone()[0] < _SCHEMA_VERSION:
        _initialize(conn, path)
    return conn


def _initialize(conn: sqlite3.Connection, path: Path) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS chats (
            id TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            item_number INTEGER,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_activity_at TEXT,
            last_asked TEXT,
            last_said TEXT,
            unread INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS chats_bot_idx ON chats(bot_id, kind);

        CREATE TABLE IF NOT EXISTS turns (
            id TEXT PRIMARY KEY,
            chat_id TEXT NOT NULL,
            bot_id TEXT NOT NULL,
            item_number INTEGER,
            role TEXT NOT NULL,
            status TEXT NOT NULL,
            origin TEXT NOT NULL,
            entry_id INTEGER,
            created_at TEXT NOT NULL,
            started_at TEXT,
            ended_at TEXT,
            updated_at TEXT NOT NULL,
            pid INTEGER,
            stop_requested INTEGER NOT NULL DEFAULT 0,
            steps INTEGER NOT NULL DEFAULT 0,
            error_code TEXT,
            error_message TEXT
        );
        CREATE INDEX IF NOT EXISTS turns_chat_idx ON turns(chat_id, created_at);
        CREATE INDEX IF NOT EXISTS turns_status_idx ON turns(status);

        CREATE TABLE IF NOT EXISTS journal (
            id INTEGER PRIMARY KEY,
            chat_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            kind TEXT NOT NULL,
            role TEXT,
            body_json TEXT NOT NULL DEFAULT '{}',
            turn_id TEXT,
            at TEXT NOT NULL,
            UNIQUE(chat_id, seq)
        );

        CREATE TABLE IF NOT EXISTS items (
            number INTEGER PRIMARY KEY AUTOINCREMENT,
            uid TEXT NOT NULL UNIQUE,
            owner_bot_id TEXT NOT NULL,
            source_chat_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            done_means TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK (status IN ('planned','working','waiting','needs_you','done','canceled')),
            made_by TEXT NOT NULL,
            task_type TEXT NOT NULL DEFAULT 'debug',
            question_json TEXT,
            close_note TEXT,
            version INTEGER NOT NULL DEFAULT 1,
            wait_event TEXT,
            wake_at TEXT,
            context_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS items_status_idx ON items(status, number);

        CREATE TABLE IF NOT EXISTS item_events (
            id INTEGER PRIMARY KEY,
            item_number INTEGER NOT NULL,
            kind TEXT NOT NULL,
            actor_json TEXT NOT NULL DEFAULT '{}',
            data_json TEXT NOT NULL DEFAULT '{}',
            at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS item_events_item_idx ON item_events(item_number, id);

        CREATE TABLE IF NOT EXISTS item_links (
            item_number INTEGER NOT NULL,
            bot_id TEXT NOT NULL,
            role TEXT NOT NULL,
            chat_id TEXT NOT NULL,
            state TEXT NOT NULL,
            dispatch_at TEXT,
            finished_at TEXT,
            report_json TEXT,
            error_code TEXT,
            PRIMARY KEY (item_number, bot_id, role)
        );

        CREATE TABLE IF NOT EXISTS asks (
            id TEXT PRIMARY KEY,
            item_number INTEGER,
            bot_id TEXT NOT NULL,
            chat_id TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'question',
            question TEXT NOT NULL,
            options_json TEXT NOT NULL DEFAULT '[]',
            recommended INTEGER,
            status TEXT NOT NULL DEFAULT 'open',
            answer_json TEXT,
            created_at TEXT NOT NULL,
            answered_at TEXT
        );
        CREATE INDEX IF NOT EXISTS asks_open_idx ON asks(status, item_number);

        CREATE TABLE IF NOT EXISTS pushes (
            id INTEGER PRIMARY KEY,
            item_number INTEGER NOT NULL,
            target TEXT NOT NULL,
            content TEXT NOT NULL,
            status TEXT NOT NULL,
            result_json TEXT,
            at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS pushes_item_idx ON pushes(item_number, id);

        CREATE TABLE IF NOT EXISTS automations (
            id TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            label TEXT NOT NULL,
            every_minutes INTEGER NOT NULL,
            active_from TEXT NOT NULL,
            active_to TEXT NOT NULL,
            prompt TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0,
            last_run_at TEXT,
            next_run_at TEXT,
            last_result TEXT
        );
        """
    )
    conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    conn.commit()
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


@contextmanager
def session(path: str | Path) -> Iterator[sqlite3.Connection]:
    conn = _connect(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


# ---------------------------------------------------------------- chats

def chat(path: str | Path, chat_id: str) -> dict[str, Any] | None:
    with session(path) as conn:
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return dict(row) if row else None


def chats(path: str | Path, bot_id: str | None = None, kind: str | None = None) -> list[dict[str, Any]]:
    """Newest activity first. A chat that was never written in counts from when it was made."""
    clauses, args = [], []
    if bot_id:
        clauses.append("bot_id = ?")
        args.append(bot_id)
    if kind:
        clauses.append("kind = ?")
        args.append(kind)
    sql = "SELECT * FROM chats"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY COALESCE(last_activity_at, created_at) DESC, rowid DESC"
    with session(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return [dict(row) for row in rows]


def ensure_home_chats(path: str | Path, bot_ids: Iterable[str]) -> None:
    """Every bot gets one home chat. One that exists already is left alone."""
    stamp = now()
    with session(path) as conn:
        for bot_id in bot_ids:
            conn.execute(
                "INSERT OR IGNORE INTO chats (id, bot_id, kind, title, created_at) VALUES (?, ?, 'home', '主聊天', ?)",
                (home_chat_id(bot_id), bot_id, stamp),
            )


def item_chat(path: str | Path, bot_id: str, item_number: int, title: str | None = None) -> dict[str, Any]:
    """The chat a bot has about one item, made on first use."""
    chat_id = item_chat_id(bot_id, item_number)
    stamp = now()
    with session(path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO chats (id, bot_id, kind, item_number, title, created_at) VALUES (?, ?, 'item', ?, ?, ?)",
            (chat_id, bot_id, int(item_number), title or f"#{item_number}", stamp),
        )
        row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return dict(row)


def mark_read(path: str | Path, chat_id: str) -> None:
    with session(path) as conn:
        conn.execute("UPDATE chats SET unread = 0 WHERE id = ? AND unread <> 0", (chat_id,))


def retitle_chat(path: str | Path, chat_id: str, title: str) -> None:
    with session(path) as conn:
        conn.execute("UPDATE chats SET title = ? WHERE id = ?", (title, chat_id))


# ---------------------------------------------------------------- journal

def _next_seq(conn: sqlite3.Connection, chat_id: str) -> int:
    row = conn.execute("SELECT MAX(seq) FROM journal WHERE chat_id = ?", (chat_id,)).fetchone()
    return int(row[0] or 0) + 1


def _insert(conn: sqlite3.Connection, chat_id: str, kind: str, role: str | None, body: dict[str, Any], turn_id: str | None, stamp: str) -> int:
    seq = _next_seq(conn, chat_id)
    cursor = conn.execute(
        "INSERT INTO journal (chat_id, seq, kind, role, body_json, turn_id, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (chat_id, seq, kind, role, json.dumps(body, ensure_ascii=False), turn_id, stamp),
    )
    return int(cursor.lastrowid)


def _touch(conn: sqlite3.Connection, chat_id: str, stamp: str, asked: str | None = None, said: str | None = None) -> None:
    """Keep the chat's headline: what it was last asked and what it last said."""
    sets, args = ["last_activity_at = ?"], [stamp]
    if asked is not None:
        sets.append("last_asked = ?")
        args.append(asked[:200])
    if said is not None:
        sets.extend(["last_said = ?", "unread = unread + 1"])
        args.append(said[:200])
    conn.execute(f"UPDATE chats SET {', '.join(sets)} WHERE id = ?", [*args, chat_id])


def append(path: str | Path, chat_id: str, kind: str, role: str | None, body: dict[str, Any], turn_id: str | None = None) -> dict[str, Any]:
    """One row in a chat, in the order it happened."""
    if kind not in KINDS:
        raise ValueError(f"unknown journal kind: {kind}")
    if role is not None and role not in ROLES:
        raise ValueError(f"unknown journal role: {role}")
    stamp = now()
    text = str(body.get("text") or "") if isinstance(body, dict) else ""
    with session(path) as conn:
        entry_id = _insert(conn, chat_id, kind, role, body if isinstance(body, dict) else {}, turn_id, stamp)
        if kind == "message" and role == "bot":
            _touch(conn, chat_id, stamp, said=text)
        elif kind == "message":
            _touch(conn, chat_id, stamp, asked=text)
        else:
            _touch(conn, chat_id, stamp)
        row = conn.execute("SELECT * FROM journal WHERE id = ?", (entry_id,)).fetchone()
    return _decode(row, "body") or {}


def journal(path: str | Path, chat_id: str, after: int = 0, limit: int = 2000) -> list[dict[str, Any]]:
    """The rows of a chat after `after`, oldest first."""
    with session(path) as conn:
        rows = conn.execute(
            "SELECT * FROM journal WHERE chat_id = ? AND seq > ? ORDER BY seq LIMIT ?", (chat_id, int(after), int(limit))
        ).fetchall()
    return [_decode(row, "body") or {} for row in rows]


def merge_entry(path: str | Path, entry_id: int, body: dict[str, Any]) -> dict[str, Any] | None:
    """Change what a row says, keeping what it said before."""
    with session(path) as conn:
        row = conn.execute("SELECT * FROM journal WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            return None
        merged = {**_loads(row["body_json"], {}), **body}
        conn.execute("UPDATE journal SET body_json = ? WHERE id = ?", (json.dumps(merged, ensure_ascii=False), entry_id))
        row = conn.execute("SELECT * FROM journal WHERE id = ?", (entry_id,)).fetchone()
    return _decode(row, "body")


# ---------------------------------------------------------------- turns

def turn(path: str | Path, turn_id: str) -> dict[str, Any] | None:
    with session(path) as conn:
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return dict(row) if row else None


def turns(path: str | Path, statuses: Iterable[str] = LIVE_TURN_STATES, chat_id: str | None = None) -> list[dict[str, Any]]:
    wanted = tuple(statuses)
    clauses, args = [], []
    if wanted:
        clauses.append(f"status IN ({','.join('?' * len(wanted))})")
        args.extend(wanted)
    if chat_id:
        clauses.append("chat_id = ?")
        args.append(chat_id)
    sql = "SELECT * FROM turns"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at, rowid"
    with session(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return [dict(row) for row in rows]


def create_turn(path: str | Path, chat_id: str, bot_id: str, role: str, origin: str = "flow", item_number: int | None = None) -> dict[str, Any]:
    """A turn that is waiting to run. Its row in the chat comes first, before anything it says."""
    if role not in TURN_ROLES:
        raise ValueError(f"unknown turn role: {role}")
    if origin not in ORIGINS:
        raise ValueError(f"unknown turn origin: {origin}")
    turn_id, stamp = new_id(), now()
    with session(path) as conn:
        conn.execute(
            """INSERT INTO turns (id, chat_id, bot_id, item_number, role, status, origin, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?)""",
            (turn_id, chat_id, bot_id, item_number, role, origin, stamp, stamp),
        )
        entry_id = _insert(conn, chat_id, "turn", None, {"turn": turn_id}, turn_id, stamp)
        _touch(conn, chat_id, stamp)
        conn.execute("UPDATE turns SET entry_id = ? WHERE id = ?", (entry_id, turn_id))
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return dict(row)


def claim_turn(path: str | Path, turn_id: str, pid: int) -> dict[str, Any] | None:
    """queued -> running. None when the turn is no longer waiting (it was stopped before it started)."""
    stamp = now()
    with session(path) as conn:
        changed = conn.execute(
            "UPDATE turns SET status = 'running', started_at = ?, pid = ?, updated_at = ? WHERE id = ? AND status = 'queued'",
            (stamp, int(pid), stamp, turn_id),
        ).rowcount
        if changed != 1:
            return None
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return dict(row)


def arm_turn(path: str | Path, turn_id: str, pid: int) -> None:
    """Note the process started for a waiting turn, so one that dies before it claims the turn is not left waiting."""
    with session(path) as conn:
        conn.execute("UPDATE turns SET pid = ? WHERE id = ? AND status = 'queued'", (int(pid), turn_id))


def count_step(path: str | Path, turn_id: str) -> None:
    with session(path) as conn:
        conn.execute("UPDATE turns SET steps = steps + 1, updated_at = ? WHERE id = ?", (now(), turn_id))


def finish_turn(path: str | Path, turn_id: str, status: str, *, error_code: str | None = None, error_message: str | None = None) -> dict[str, Any] | None:
    """End a turn that has not ended. A turn that ended already is left as it is."""
    if status not in TURN_STATES:
        raise ValueError(f"unknown turn status: {status}")
    stamp = now()
    with session(path) as conn:
        conn.execute(
            """UPDATE turns SET status = ?, ended_at = ?, error_code = ?, error_message = ?, updated_at = ?
               WHERE id = ? AND status IN ('queued', 'running')""",
            (status, stamp, error_code, error_message, stamp, turn_id),
        )
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return dict(row) if row else None


def request_stop(path: str | Path, turn_id: str) -> dict[str, Any] | None:
    """Ask a running turn to stop; one that has not started yet ends right here. A turn that ended is left alone: None."""
    stamp = now()
    with session(path) as conn:
        changed = conn.execute(
            "UPDATE turns SET stop_requested = 1, updated_at = ? WHERE id = ? AND status IN ('queued', 'running')", (stamp, turn_id)
        ).rowcount
        if changed != 1:
            return None
        conn.execute(
            "UPDATE turns SET status = 'interrupted', ended_at = ?, updated_at = ? WHERE id = ? AND status = 'queued'",
            (stamp, stamp, turn_id),
        )
        row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return dict(row) if row else None


def stop_requested(path: str | Path, turn_id: str) -> bool:
    turn_row = turn(path, turn_id)
    return bool(turn_row and turn_row.get("stop_requested"))


# ---------------------------------------------------------------- items

def item(path: str | Path, number: int) -> dict[str, Any] | None:
    with session(path) as conn:
        row = conn.execute("SELECT * FROM items WHERE number = ?", (int(number),)).fetchone()
    return _decode(row, "question", "context")


def items(path: str | Path, statuses: Iterable[str] | None = None, limit: int = 300) -> list[dict[str, Any]]:
    """Items, newest first; only the open ones unless told otherwise."""
    wanted = tuple(statuses) if statuses is not None else OPEN_STATUSES
    clauses, args = [], []
    if wanted:
        clauses.append(f"status IN ({','.join('?' * len(wanted))})")
        args.extend(wanted)
    sql = "SELECT * FROM items"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY number DESC LIMIT ?"
    args.append(int(limit))
    with session(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return [_decode(row, "question", "context") or {} for row in rows]


def create_item(
    path: str | Path,
    owner_bot_id: str,
    source_chat_id: str,
    title: str,
    description: str = "",
    done_means: str = "",
    context: dict[str, Any] | None = None,
    task_type: str = "debug",
    made_by: str = "bot",
) -> dict[str, Any]:
    stamp = now()
    with session(path) as conn:
        cursor = conn.execute(
            """INSERT INTO items (uid, owner_bot_id, source_chat_id, title, description, done_means, status,
                                   made_by, task_type, context_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?)""",
            (
                new_id(), owner_bot_id, source_chat_id, title.strip()[:300], str(description or "")[:6000],
                str(done_means or "")[:500], made_by, task_type, json.dumps(context or {}, ensure_ascii=False), stamp, stamp,
            ),
        )
        number = int(cursor.lastrowid)
        conn.execute(
            "INSERT INTO item_events (item_number, kind, actor_json, data_json, at) VALUES (?, 'made', ?, ?, ?)",
            (number, json.dumps({"kind": "bot" if made_by == "bot" else "owner", "bot": owner_bot_id}), json.dumps({"title": title.strip()[:300]}), stamp),
        )
        row = conn.execute("SELECT * FROM items WHERE number = ?", (number,)).fetchone()
    return _decode(row, "question", "context") or {}


def set_status(path: str | Path, number: int, status: str, actor: dict[str, Any], note: str = "") -> dict[str, Any] | None:
    """Move an item to a status, bump its version and write the event. The same status again changes nothing."""
    if status not in STATUSES:
        raise ValueError(f"unknown item status: {status}")
    stamp = now()
    with session(path) as conn:
        row = conn.execute("SELECT status, close_note FROM items WHERE number = ?", (int(number),)).fetchone()
        if row is None:
            return None
        if row["status"] == status:
            return item(path, number)
        close_note = row["close_note"]
        if status in CLOSED_STATUSES:
            close_note = note or None
        conn.execute(
            "UPDATE items SET status = ?, version = version + 1, close_note = ?, updated_at = ? WHERE number = ?",
            (status, close_note, stamp, int(number)),
        )
        conn.execute(
            "INSERT INTO item_events (item_number, kind, actor_json, data_json, at) VALUES (?, 'status', ?, ?, ?)",
            (
                int(number), json.dumps(actor, ensure_ascii=False),
                json.dumps({"from": row["status"], "to": status, "note": note}, ensure_ascii=False), stamp,
            ),
        )
        row = conn.execute("SELECT * FROM items WHERE number = ?", (int(number),)).fetchone()
    return _decode(row, "question", "context")


def set_item(path: str | Path, number: int, **fields: Any) -> dict[str, Any] | None:
    """Change an item's text, the question it is asking, or when it wakes up. `context` is merged into what is there."""
    stamp = now()
    plain = {"title", "description", "done_means", "wait_event", "wake_at", "close_note", "task_type"}
    with session(path) as conn:
        row = conn.execute("SELECT * FROM items WHERE number = ?", (int(number),)).fetchone()
        if row is None:
            return None
        sets, args = [], []
        for name, value in fields.items():
            if name in plain:
                sets.append(f"{name} = ?")
                args.append(value)
            elif name == "question":
                sets.append("question_json = ?")
                args.append(json.dumps(value, ensure_ascii=False) if value is not None else None)
            elif name == "context":
                merged = {**_loads(row["context_json"], {}), **(value or {})}
                sets.append("context_json = ?")
                args.append(json.dumps(merged, ensure_ascii=False))
        if sets:
            sets.append("updated_at = ?")
            args.append(stamp)
            conn.execute(f"UPDATE items SET {', '.join(sets)} WHERE number = ?", [*args, int(number)])
        row = conn.execute("SELECT * FROM items WHERE number = ?", (int(number),)).fetchone()
    return _decode(row, "question", "context")


def closers(path: str | Path) -> dict[int, dict[str, Any]]:
    """Who closed each item: the actor of the status change that last moved it into a closed status.

    An item is closed once, so this is one small query over the status changes; an item that is
    still open has no entry.
    """
    found: dict[int, dict[str, Any]] = {}
    with session(path) as conn:
        rows = conn.execute(
            "SELECT item_number, actor_json, data_json FROM item_events WHERE kind = 'status' ORDER BY id"
        ).fetchall()
    for row in rows:
        data = _loads(row["data_json"], {})
        if str((data or {}).get("to") or "") in CLOSED_STATUSES:
            found[int(row["item_number"])] = _loads(row["actor_json"], {}) or {}
    return found


def add_event(path: str | Path, number: int, kind: str, actor: dict[str, Any], data: dict[str, Any] | None = None) -> dict[str, Any]:
    stamp = now()
    with session(path) as conn:
        cursor = conn.execute(
            "INSERT INTO item_events (item_number, kind, actor_json, data_json, at) VALUES (?, ?, ?, ?, ?)",
            (int(number), kind, json.dumps(actor, ensure_ascii=False), json.dumps(data or {}, ensure_ascii=False), stamp),
        )
        conn.execute("UPDATE items SET updated_at = ? WHERE number = ?", (stamp, int(number)))
        row = conn.execute("SELECT * FROM item_events WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return _decode(row, "actor", "data") or {}


def events(path: str | Path, number: int, kinds: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """What happened to an item, oldest first."""
    clauses, args = ["item_number = ?"], [int(number)]
    if kinds:
        wanted = tuple(kinds)
        clauses.append(f"kind IN ({','.join('?' * len(wanted))})")
        args.extend(wanted)
    with session(path) as conn:
        rows = conn.execute(f"SELECT * FROM item_events WHERE {' AND '.join(clauses)} ORDER BY id", args).fetchall()
    return [_decode(row, "actor", "data") or {} for row in rows]


# ---------------------------------------------------------------- what each bot owes

def set_link(
    path: str | Path, number: int, bot_id: str, role: str, chat_id: str, state: str,
    report: dict[str, Any] | None = None, error_code: str | None = None,
) -> dict[str, Any]:
    """Record how far one bot got with an item."""
    if role not in LINK_ROLES or state not in LINK_STATES:
        raise ValueError(f"unknown link: {role} {state}")
    stamp = now()
    with session(path) as conn:
        row = conn.execute("SELECT * FROM item_links WHERE item_number = ? AND bot_id = ? AND role = ?", (int(number), bot_id, role)).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO item_links (item_number, bot_id, role, chat_id, state, dispatch_at, finished_at, report_json, error_code)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (int(number), bot_id, role, chat_id, state, stamp if state != "queued" else None, stamp if state in FINISHED_LINKS else None,
                 json.dumps(report, ensure_ascii=False) if report is not None else None, error_code),
            )
        else:
            conn.execute(
                """UPDATE item_links SET chat_id = ?, state = ?, dispatch_at = COALESCE(dispatch_at, ?),
                       finished_at = ?, report_json = COALESCE(?, report_json), error_code = ?
                   WHERE item_number = ? AND bot_id = ? AND role = ?""",
                (
                    chat_id, state, stamp, stamp if state in FINISHED_LINKS else None,
                    json.dumps(report, ensure_ascii=False) if report is not None else None, error_code,
                    int(number), bot_id, role,
                ),
            )
        row = conn.execute("SELECT * FROM item_links WHERE item_number = ? AND bot_id = ? AND role = ?", (int(number), bot_id, role)).fetchone()
    return _decode(row, "report") or {}


def links(path: str | Path, number: int | None = None, bot_id: str | None = None, states: Iterable[str] | None = None) -> list[dict[str, Any]]:
    clauses, args = [], []
    if number is not None:
        clauses.append("item_number = ?")
        args.append(int(number))
    if bot_id:
        clauses.append("bot_id = ?")
        args.append(bot_id)
    if states:
        wanted = tuple(states)
        clauses.append(f"state IN ({','.join('?' * len(wanted))})")
        args.extend(wanted)
    sql = "SELECT * FROM item_links"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY item_number, rowid"
    with session(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return [_decode(row, "report") or {} for row in rows]


def clear_links(path: str | Path, number: int, states: Iterable[str] | None = None, bot_ids: Iterable[str] | None = None) -> int:
    """Forget how far some nodes got with an item, so that they can be started again: those in the given states, and
    those of the given nodes whichever state they are in. How many were forgotten comes back.

    With neither given nothing is forgotten: an item's links are never all dropped by accident.
    """
    clauses, args = ["item_number = ?"], [int(number)]
    wanted = tuple(states or ())
    if wanted:
        clauses.append(f"state IN ({','.join('?' * len(wanted))})")
        args.extend(wanted)
    nodes = tuple(bot_ids or ())
    if nodes:
        clauses.append(f"bot_id IN ({','.join('?' * len(nodes))})")
        args.extend(nodes)
    if len(clauses) == 1:
        return 0
    with session(path) as conn:
        cursor = conn.execute(f"DELETE FROM item_links WHERE {' AND '.join(clauses)}", args)
        return int(cursor.rowcount or 0)


# ---------------------------------------------------------------- asks

def create_ask(
    path: str | Path, item_number: int | None, bot_id: str, chat_id: str, question: str,
    options: Iterable[str] = (), recommended: int | None = None, kind: str = "question",
) -> dict[str, Any]:
    """A bot's question to its owner. Until it is answered, the item needs the owner."""
    if kind not in ASK_KINDS:
        raise ValueError(f"unknown ask kind: {kind}")
    ask_id, stamp = new_id(16), now()
    options = [str(option)[:200] for option in options][:8]
    with session(path) as conn:
        conn.execute(
            """INSERT INTO asks (id, item_number, bot_id, chat_id, kind, question, options_json, recommended, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)""",
            (ask_id, item_number, bot_id, chat_id, kind, question[:2000], json.dumps(options, ensure_ascii=False),
             int(recommended) if recommended is not None and 0 <= int(recommended) < len(options) else None, stamp),
        )
        row = conn.execute("SELECT * FROM asks WHERE id = ?", (ask_id,)).fetchone()
    return _decode(row, "options", "answer") or {}


def ask(path: str | Path, ask_id: str) -> dict[str, Any] | None:
    with session(path) as conn:
        row = conn.execute("SELECT * FROM asks WHERE id = ?", (ask_id,)).fetchone()
    return _decode(row, "options", "answer")


def asks(path: str | Path, item_number: int | None = None, bot_id: str | None = None, status: str | None = "open") -> list[dict[str, Any]]:
    clauses, args = [], []
    if status:
        clauses.append("status = ?")
        args.append(status)
    if item_number is not None:
        clauses.append("item_number = ?")
        args.append(int(item_number))
    if bot_id:
        clauses.append("bot_id = ?")
        args.append(bot_id)
    sql = "SELECT * FROM asks"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at, rowid"
    with session(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return [_decode(row, "options", "answer") or {} for row in rows]


def resolve_ask(path: str | Path, ask_id: str, status: str, answer: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Close a question with the owner's answer, or withdraw it because a newer one replaced it."""
    if status not in ("answered", "skipped", "superseded"):
        raise ValueError(f"unknown ask status: {status}")
    with session(path) as conn:
        conn.execute(
            "UPDATE asks SET status = ?, answer_json = ?, answered_at = ? WHERE id = ? AND status = 'open'",
            (status, json.dumps(answer, ensure_ascii=False) if answer is not None else None, now(), ask_id),
        )
        row = conn.execute("SELECT * FROM asks WHERE id = ?", (ask_id,)).fetchone()
    return _decode(row, "options", "answer")


def withdraw_asks(path: str | Path, item_number: int, kind: str | None = None, bot_id: str | None = None) -> int:
    """Questions a later step has made moot: none of them is what the owner should answer now."""
    clauses, args = ["item_number = ?", "status = 'open'"], [int(item_number)]
    if kind:
        clauses.append("kind = ?")
        args.append(kind)
    if bot_id:
        clauses.append("bot_id = ?")
        args.append(bot_id)
    with session(path) as conn:
        return conn.execute(f"UPDATE asks SET status = 'superseded', answered_at = ? WHERE {' AND '.join(clauses)}", [now(), *args]).rowcount


# ---------------------------------------------------------------- pushes

def record_push(path: str | Path, number: int, target: str, content: str, status: str, result: dict[str, Any] | None = None) -> dict[str, Any]:
    stamp = now()
    with session(path) as conn:
        cursor = conn.execute(
            "INSERT INTO pushes (item_number, target, content, status, result_json, at) VALUES (?, ?, ?, ?, ?, ?)",
            (int(number), target, content, status, json.dumps(result, ensure_ascii=False) if result is not None else None, stamp),
        )
        row = conn.execute("SELECT * FROM pushes WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return _decode(row, "result") or {}


def set_push(path: str | Path, push_id: int, status: str, result: dict[str, Any] | None = None) -> dict[str, Any] | None:
    with session(path) as conn:
        conn.execute(
            "UPDATE pushes SET status = ?, result_json = COALESCE(?, result_json) WHERE id = ?",
            (status, json.dumps(result, ensure_ascii=False) if result is not None else None, int(push_id)),
        )
        row = conn.execute("SELECT * FROM pushes WHERE id = ?", (int(push_id),)).fetchone()
    return _decode(row, "result")


def pushes(path: str | Path, number: int) -> list[dict[str, Any]]:
    with session(path) as conn:
        rows = conn.execute("SELECT * FROM pushes WHERE item_number = ? ORDER BY id", (int(number),)).fetchall()
    return [_decode(row, "result") or {} for row in rows]


# ---------------------------------------------------------------- automations

def automations(path: str | Path) -> list[dict[str, Any]]:
    with session(path) as conn:
        rows = conn.execute("SELECT * FROM automations ORDER BY rowid").fetchall()
    return [dict(row) for row in rows]


def automation(path: str | Path, automation_id: str) -> dict[str, Any] | None:
    with session(path) as conn:
        row = conn.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
    return dict(row) if row else None


def put_automation(path: str | Path, automation_id: str, bot_id: str, label: str, every_minutes: int, active_from: str, active_to: str, prompt: str, enabled: bool) -> dict[str, Any]:
    """Create the automation or change its schedule; when it last ran is kept."""
    with session(path) as conn:
        conn.execute(
            """INSERT INTO automations (id, bot_id, label, every_minutes, active_from, active_to, prompt, enabled)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET label = excluded.label, every_minutes = excluded.every_minutes,
                   active_from = excluded.active_from, active_to = excluded.active_to, prompt = excluded.prompt,
                   enabled = excluded.enabled""",
            (automation_id, bot_id, label, max(15, int(every_minutes)), active_from, active_to, prompt, 1 if enabled else 0),
        )
        row = conn.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
    return dict(row)


def set_automation(path: str | Path, automation_id: str, **fields: Any) -> dict[str, Any] | None:
    allowed = ("enabled", "last_run_at", "next_run_at", "last_result", "every_minutes", "active_from", "active_to")
    sets, args = [], []
    for name, value in fields.items():
        if name in allowed:
            sets.append(f"{name} = ?")
            args.append(value)
    with session(path) as conn:
        if sets:
            conn.execute(f"UPDATE automations SET {', '.join(sets)} WHERE id = ?", [*args, automation_id])
        row = conn.execute("SELECT * FROM automations WHERE id = ?", (automation_id,)).fetchone()
    return dict(row) if row else None
