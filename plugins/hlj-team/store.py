"""Small, permission-restricted SQLite store for Router/Worker tasks."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Bumped when the schema below changes; stored in the database itself so a
# process that opens an already-initialized file skips the DDL entirely.
_SCHEMA_VERSION = 1


# Eight hours ahead of UTC, with no daylight saving: the clock the consultants and the logs run on.
BEIJING = timezone(timedelta(hours=8))


def beijing_now() -> str:
    """Wall-clock time in Beijing, written the way people write it: 2026-12-01 17:50."""
    return datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M")


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    conn = sqlite3.connect(str(path), timeout=15, isolation_level="IMMEDIATE")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    # Every task writes progress many times; running the schema and the WAL
    # switch on each of those connections is pure overhead once the file exists.
    if conn.execute("PRAGMA user_version").fetchone()[0] < _SCHEMA_VERSION:
        _initialize(conn, path)
    return conn


def _initialize(conn: sqlite3.Connection, path: Path) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            operation TEXT NOT NULL,
            operation_id TEXT NOT NULL,
            platform TEXT NOT NULL,
            chat_id TEXT NOT NULL,
            chat_type TEXT NOT NULL,
            requester_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            request_json TEXT NOT NULL,
            followup_prompt TEXT,
            codex_session_id TEXT,
            terminal_session_id TEXT,
            result_text TEXT,
            result_summary TEXT,
            progress_stage TEXT,
            progress_message TEXT,
            progress_updated_at TEXT,
            progress_history TEXT,
            worker_pid INTEGER,
            worker_started_at TEXT,
            worker_restart_count INTEGER NOT NULL DEFAULT 0,
            failure_code TEXT,
            failure_message TEXT
        );
        CREATE INDEX IF NOT EXISTS tasks_scope_idx
            ON tasks(platform, chat_id, chat_type, created_at);
        """
    )
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    if "result_summary" not in columns:
        _add_column(conn, "result_summary", "TEXT")
    for name, definition in (
        ("progress_stage", "TEXT"),
        ("progress_message", "TEXT"),
        ("progress_updated_at", "TEXT"),
        ("progress_history", "TEXT"),
        ("worker_pid", "INTEGER"),
        ("worker_started_at", "TEXT"),
        ("worker_restart_count", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in columns:
            _add_column(conn, name, definition)
    conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    conn.commit()
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _add_column(conn: sqlite3.Connection, name: str, definition: str) -> None:
    # Two processes may migrate the same file at once; the loser sees the
    # column it was about to add and can stop there.
    try:
        conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")
    except sqlite3.OperationalError as exc:
        if "duplicate column" not in str(exc).lower():
            raise


@contextmanager
def _session(db_path: str | Path):
    conn = _connect(db_path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def create_task(db_path: str | Path, identity: dict[str, str], request: dict[str, Any], operation_id: str) -> dict[str, Any]:
    task_id = f"HLJ-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(8).upper()}"
    now = _now()
    with _session(db_path) as conn:
        conn.execute(
            """INSERT INTO tasks (
                id, status, operation, operation_id, platform, chat_id, chat_type, requester_id,
                created_at, updated_at, request_json
            ) VALUES (?, 'queued', 'dispatch', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task_id, operation_id, identity["platform"], identity["chat_id"], identity["chat_type"],
                identity["user_id"], now, now, json.dumps(request, ensure_ascii=False),
            ),
        )
    return {"id": task_id}


def _row_to_task(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    result["request"] = json.loads(result.pop("request_json"))
    try:
        result["progress_history"] = json.loads(result.get("progress_history") or "[]")
    except (TypeError, json.JSONDecodeError):
        result["progress_history"] = []
    return result


def get_task(db_path: str | Path, task_id: str) -> dict[str, Any] | None:
    with _session(db_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return _row_to_task(row)


def claim_task(db_path: str | Path, task_id: str, operation_id: str) -> dict[str, Any] | None:
    now = _now()
    with _session(db_path) as conn:
        updated = conn.execute(
            """UPDATE tasks SET status = 'running', progress_stage = 'starting',
                progress_message = 'Worker 已启动', progress_updated_at = ?,
                worker_pid = ?, worker_started_at = ?, updated_at = ?
                WHERE id = ? AND status = 'queued' AND operation_id = ?""",
            (now, os.getpid(), now, now, task_id, operation_id),
        ).rowcount
        if updated != 1:
            return None
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return _row_to_task(row)


def requeue_crashed_worker(db_path: str | Path, task_id: str, operation_id: str, message: str) -> bool:
    """Return a task to the queue after its Worker process vanished."""
    now = _now()
    with _session(db_path) as conn:
        updated = conn.execute(
            """UPDATE tasks SET status = 'queued', progress_stage = 'worker_retry',
                progress_message = ?, progress_updated_at = ?, worker_pid = NULL,
                worker_started_at = NULL, worker_restart_count = worker_restart_count + 1,
                updated_at = ? WHERE id = ? AND status = 'running' AND operation_id = ?""",
            (message[:500], now, now, task_id, operation_id),
        ).rowcount
    return updated == 1


def update_progress(db_path: str | Path, task_id: str, operation_id: str, stage: str, message: str) -> None:
    now = _now()
    with _session(db_path) as conn:
        conn.execute(
            """UPDATE tasks SET progress_stage = ?, progress_message = ?,
                progress_updated_at = ?, progress_history = ?, updated_at = ?
                WHERE id = ? AND operation_id = ?""",
            (stage[:80], message[:500], now, _append_progress_history(conn, task_id, stage, message, now), now, task_id, operation_id),
        )


def _append_progress_history(conn: sqlite3.Connection, task_id: str, stage: str, message: str, now: str) -> str:
    row = conn.execute("SELECT progress_history FROM tasks WHERE id = ?", (task_id,)).fetchone()
    try:
        history = json.loads(row[0] or "[]") if row else []
    except (TypeError, json.JSONDecodeError):
        history = []
    if not isinstance(history, list):
        history = []
    history.append({"stage": stage[:80], "message": message[:500], "time": now})
    return json.dumps(history[-100:], ensure_ascii=False)


def queue_followup(db_path: str | Path, task_id: str, operation_id: str, question: str) -> bool:
    now = _now()
    with _session(db_path) as conn:
        updated = conn.execute(
            """UPDATE tasks SET status = 'queued', operation = 'followup', operation_id = ?,
                followup_prompt = ?, updated_at = ?, failure_code = NULL, failure_message = NULL
                WHERE id = ? AND status IN ('succeeded', 'failed')
                  AND codex_session_id IS NOT NULL AND codex_session_id <> ''""",
            (operation_id, question, now, task_id),
        ).rowcount
    return updated == 1


def set_codex_session(db_path: str | Path, task_id: str, operation_id: str, session_id: str) -> None:
    with _session(db_path) as conn:
        conn.execute(
            "UPDATE tasks SET codex_session_id = ?, updated_at = ? WHERE id = ? AND operation_id = ?",
            (session_id, _now(), task_id, operation_id),
        )


def set_terminal_session(db_path: str | Path, task_id: str, operation_id: str, session_id: str) -> None:
    with _session(db_path) as conn:
        conn.execute(
            "UPDATE tasks SET terminal_session_id = ?, updated_at = ? WHERE id = ? AND operation_id = ?",
            (session_id, _now(), task_id, operation_id),
        )


def complete_task(
    db_path: str | Path,
    task_id: str,
    operation_id: str,
    result_text: str,
    result_summary: str,
    session_id: str,
) -> None:
    with _session(db_path) as conn:
        conn.execute(
            """UPDATE tasks SET status = 'succeeded', result_text = ?, result_summary = ?,
                progress_stage = 'completed', progress_message = 'Worker 已完成', progress_updated_at = ?,
                codex_session_id = COALESCE(NULLIF(?, ''), codex_session_id),
                failure_code = NULL, failure_message = NULL, updated_at = ?
                WHERE id = ? AND operation_id = ?""",
            (result_text, result_summary, _now(), session_id, _now(), task_id, operation_id),
        )


def fail_task(db_path: str | Path, task_id: str, operation_id: str, code: str, message: str) -> None:
    with _session(db_path) as conn:
        conn.execute(
            """UPDATE tasks SET status = 'failed', result_summary = NULL, failure_code = ?, failure_message = ?,
                progress_stage = 'failed', progress_message = ?, progress_updated_at = ?, updated_at = ?
                WHERE id = ? AND operation_id = ?""",
            (code[:80], message[:1000], message[:500], _now(), _now(), task_id, operation_id),
        )
