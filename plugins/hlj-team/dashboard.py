#!/usr/bin/env python3
"""The panel: the team's home on one local page.

Five bots work out of it. The page shows each one's chats, the items they
make of what they read, and what needs the owner; it starts a bot's turn when
the owner writes to it. It listens on 127.0.0.1 only: the page can start
processes and operate a window, so it is never served to a network.

    python3 dashboard.py            # the home's own team
    python3 dashboard.py --demo     # a scripted day in the life of the team
    python3 dashboard.py --snapshot out.html   # the demo page as one file, for review

The task endpoints of the pipeline that ran before the team (/api/tasks)
are kept: nothing on the page calls them.
"""

from __future__ import annotations

import argparse
import base64
import email.parser
import email.policy
import json
import os
import re
import sqlite3
import sys
import tempfile
import urllib.parse
import uuid
from contextlib import closing, suppress
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import botstore  # noqa: E402
import botview  # noqa: E402
import bothost  # noqa: E402
import launcher  # noqa: E402
from panel_page import PAGE  # noqa: E402

HOME = launcher.default_home()
HOST = os.environ.get("HLJ_PANEL_HOST", "127.0.0.1")
PORT = int(os.environ.get("HLJ_PANEL_PORT", "9120"))
DEMO = False
# Set while the demo answers are collected for a snapshot: avatars travel inside the file then.
SNAPSHOT = False
# A page on another site cannot set a custom header, so this one separates the panel's
# own requests from anything a visited page might post to 127.0.0.1.
MARKER = "X-HLJ-Panel"
ARTIFACTS = ("verification", "validation_error", "final_result", "provider_route", "triage", "signal_errors", "mcode_run")
MAX_BODY = 130 * 1024 * 1024  # six screenshots of twenty megabytes, with room for the multipart framing
_NAME = re.compile(r"^[\w.-]{1,120}$")
_UPLOAD = re.compile(r"^[0-9a-f]{12}$")
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
DEMO_DB: Path | None = None


# ---------------------------------------------------------------- what the page is shown

def _config() -> dict[str, Any]:
    return bothost.bot_config(HOME)


def _db() -> Path:
    """The team's store: the demo's own file, or the home's, made if this home has not got one yet."""
    global DEMO_DB
    if DEMO:
        if DEMO_DB is None or not DEMO_DB.exists():
            DEMO_DB = Path(tempfile.mkdtemp(prefix="hlj-demo-")) / "bots.sqlite3"
            import botdemo

            botdemo.write(DEMO_DB)
        return DEMO_DB
    config = _config()
    if not config["bots_db"].exists():
        # An empty home is empty, not an error: the page opens a bot's chat before anything was ever said to it.
        with suppress(OSError):
            bothost.ensure(config)
    return config["bots_db"]


def _alive(pid: Any) -> bool:
    return True if DEMO else launcher.alive(pid)


def _avatar_svg(bot: dict[str, Any]) -> str:
    # A bot.json may give one character to stand for the bot; a name of a picture is looked for in the assets folder instead.
    avatar = str(bot.get("avatar") or "").strip()
    letter = (avatar if len(avatar) == 1 else str(bot.get("name") or "?")[:1]).upper()
    color = str(bot.get("color") or "#b3dbf4")
    # A flat colour with a little light on top and shade below reads as a tile, not a swatch.
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#fff" stop-opacity=".42"/><stop offset=".55" stop-color="#fff" stop-opacity="0"/>'
        '<stop offset="1" stop-color="#000" stop-opacity=".2"/></linearGradient></defs>'
        '<rect width="128" height="128" rx="30" fill="' + color + '"/><rect width="128" height="128" rx="30" fill="url(#g)"/>'
        '<text x="64" y="86" font-family="-apple-system,BlinkMacSystemFont,PingFang SC,sans-serif" font-size="62" font-weight="700" text-anchor="middle" fill="#1f2126">'
        + letter + "</text></svg>"
    )


def avatar(bot: dict[str, Any]) -> tuple[bytes, str]:
    """The bot's picture: a file its owner put in the assets folder, else its initial on its colour."""
    config = _config()
    assets = Path(config["bots_root"]) / "assets"
    for candidate in (assets / f"{bot['id']}.svg", assets / f"{bot['id']}.png", assets / str(bot.get("avatar") or "")):
        name = str(candidate.name)
        if candidate.parent == assets and _NAME.fullmatch(name) and candidate.is_file() and candidate.stat().st_size <= 512 * 1024:
            return candidate.read_bytes(), "image/svg+xml" if candidate.suffix == ".svg" else "image/png"
    return _avatar_svg(bot).encode("utf-8"), "image/svg+xml"


def _avatar_src(bot: dict[str, Any]) -> str:
    if SNAPSHOT:
        data, kind = avatar(bot)
        return f"data:{kind};base64," + base64.b64encode(data).decode("ascii")
    return f"/api/avatars/{bot['id']}"


def _rows(db: Path) -> dict[str, list[dict[str, Any]]]:
    """Everything the overview reads, in four queries."""
    return {
        "live": botstore.turns(db),
        "ended": botstore.turns(db, ("done", "failed", "interrupted")),
        "chats": botstore.chats(db),
        "asks": botstore.asks(db, status=None),
        "items": botstore.items(db, statuses=botstore.OPEN_STATUSES + botstore.CLOSED_STATUSES, limit=200),
        "links": botstore.links(db),
    }


def _listing(config: dict[str, Any], rows: dict[str, list[dict[str, Any]]], now: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    team = bothost.bots(config)
    side = botview.sidebar(team, rows["chats"], rows["live"] + rows["ended"], rows["asks"], now, _alive, rows["links"], rows["items"])
    listing = botview.item_rows(rows["items"], rows["links"], rows["asks"], rows["live"], team, now, _alive)
    return side, listing


def state() -> dict[str, Any]:
    """Everything the side of the page needs, in one answer."""
    config, db = _config(), _db()
    now = datetime.now(timezone.utc).isoformat()
    if not Path(db).exists():
        side = botview.sidebar(bothost.bots(config), [], [], [], now, _alive)
        listing = []
    else:
        side, listing = _listing(config, _rows(db), now)
    for row in side:
        row["avatar_src"] = _avatar_src(row)
    groups = botview.groups(listing, include_closed=True)
    return {
        "now": now,
        "source": {"kind": "demo" if DEMO else "live", "home": None if DEMO else str(HOME)},
        # The demo page shows the team, not this machine: it claims nothing about keys or permissions.
        "ready": {"ready": True, "problems": [], "warnings": [], "push": "ask"} if DEMO else bothost.readiness(config),
        "bots": side, "items": listing,
        "counts": {group["key"]: len(group["items"]) for group in groups},
    }


def bot_view(bot_id: str) -> dict[str, Any] | None:
    """One bot's side panel: its activity, its chats and the schedules it runs on."""
    config, db = _config(), _db()
    team = bothost.bots(config)
    bot = next((entry for entry in team if entry["id"] == bot_id), None)
    if bot is None:
        return None
    now = datetime.now(timezone.utc).isoformat()
    rows = _rows(db) if Path(db).exists() else {"live": [], "ended": [], "chats": [], "asks": [], "items": [], "links": []}
    _side, listing = _listing(config, rows, now)
    return {
        "bot": bothost.public(bot, None if DEMO else config),
        "chats": [chat for chat in rows["chats"] if chat["bot_id"] == bot_id],
        "home": botview.home(bot_id, listing, [row for row in botstore.automations(db) if row["bot_id"] == bot_id] if Path(db).exists() else [], now),
    }


def bot_dialogue(bot_id: str) -> dict[str, Any] | None:
    """One bot's conversations with the other bots, newest item first."""
    config, db = _config(), _db()
    team = bothost.bots(config)
    bot = next((entry for entry in team if entry["id"] == bot_id), None)
    if bot is None:
        return None
    now = datetime.now(timezone.utc).isoformat()
    if Path(db).exists():
        links = botstore.links(db)
        items = botstore.items(db, statuses=botstore.OPEN_STATUSES + botstore.CLOSED_STATUSES, limit=200)
        turns = botstore.turns(db, statuses=botstore.TURN_STATES)
        asks = botstore.asks(db, status=None)
        journals = {str(link["chat_id"]): botstore.journal(db, str(link["chat_id"])) for link in links if link.get("chat_id")}
    else:
        items, links, turns, asks, journals = [], [], [], [], {}
    return {
        "bot": bothost.public(bot, None if DEMO else config),
        "threads": botview.dialogue(bot_id, team, items, links, journals, turns, asks, now, _alive),
        "now": now,
    }


def chat_view(chat_id: str) -> dict[str, Any] | None:
    config, db = _config(), _db()
    chat = botstore.chat(db, chat_id) if Path(db).exists() else None
    if chat is None:
        return None
    bot = next((entry for entry in bothost.bots(config) if entry["id"] == chat["bot_id"]), None)
    now = datetime.now(timezone.utc).isoformat()
    turns = botstore.turns(db, statuses=botstore.TURN_STATES, chat_id=chat_id)
    asks = [row for row in botstore.asks(db, status=None) if row["chat_id"] == chat_id]
    live = next((turn for turn in turns if botview.live(turn, _alive)), None)
    return {
        "chat": chat, "avatar_src": _avatar_src(bot) if bot else "",
        "bot": bothost.public(bot, None if DEMO else config) if bot else None,
        "blocks": botview.transcript(botstore.journal(db, chat_id), turns, asks, now, _alive),
        "live_turn": live["id"] if live else None,
        "now": now,
    }


def item_view(number: int) -> dict[str, Any] | None:
    config, db = _config(), _db()
    item = botstore.item(db, number) if Path(db).exists() else None
    if item is None:
        return None
    now = datetime.now(timezone.utc).isoformat()
    return botview.item_detail(
        item, botstore.events(db, number), botstore.links(db, number), botstore.asks(db, status=None), botstore.pushes(db, number), bothost.bots(config), now,
    )


def upload_ref(config: dict[str, Any], path: str) -> dict[str, str] | None:
    """How the page shows an uploaded picture, beside where it is on disk."""
    root = (Path(config["data_dir"]) / "attachments").resolve()
    try:
        resolved = Path(path).expanduser().resolve(strict=True)
        relative = resolved.relative_to(root)
    except (OSError, ValueError):
        return None
    if len(relative.parts) != 2 or not _UPLOAD.fullmatch(relative.parts[0]) or not _NAME.fullmatch(relative.parts[1]):
        return None
    return {"path": str(resolved), "url": f"/api/files/uploads/{relative.parts[0]}/{relative.parts[1]}"}


def file(parts: list[str]) -> tuple[bytes, str] | None:
    """A picture the page may show: a screenshot kept with an item, or an upload."""
    config = _config()
    if len(parts) == 4 and parts[0] == "items" and parts[1].isdigit() and parts[2] == "shots" and _NAME.fullmatch(parts[3]):
        root, path = Path(config["items_root"]).resolve(), Path(config["items_root"]) / parts[1] / "shots" / parts[3]
    elif len(parts) == 3 and parts[0] == "uploads" and _UPLOAD.fullmatch(parts[1]) and _NAME.fullmatch(parts[2]):
        root, path = (Path(config["data_dir"]) / "attachments").resolve(), Path(config["data_dir"]) / "attachments" / parts[1] / parts[2]
    else:
        return None
    kind = IMAGE_TYPES.get(path.suffix.lower())
    if kind is None:
        return None
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root) or not resolved.is_file() or resolved.stat().st_size > launcher.MAX_IMAGE_BYTES:
            return None
        return resolved.read_bytes(), kind
    except OSError:
        return None


# ---------------------------------------------------------------- what the owner can do

def post_chat(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    config = _config()
    bot_id = str(payload.get("bot_id") or "").strip()
    team = {bot["id"] for bot in bothost.bots(config)}
    if bot_id not in team:
        return {"ok": False, "error": "没有这个 bot。"}, 404
    wanted = payload.get("paths") if isinstance(payload.get("paths"), list) else []
    paths = launcher.safe_images(config, [str((entry or {}).get("path") if isinstance(entry, dict) else entry) for entry in wanted])
    # Only a picture this home accepted from the page may travel on: where it is, and how it is shown.
    refs = [ref for ref in (upload_ref(config, path) for path in paths) if ref]
    # Which item a turn is about follows from the chat it is in; the page does not name one.
    return bothost.say(config, bot_id, str(payload.get("text") or ""), chat_id=str(payload.get("chat_id") or "") or None, attachments=refs), 200


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def comment(number: int, text: str) -> tuple[dict[str, Any], int]:
    db = _db()
    if botstore.item(db, number) is None:
        return {"ok": False, "error": "没有找到这件事。"}, 404
    words = str(text or "").strip()
    if not words:
        return {"ok": False, "error": "评论不能为空。"}, 200
    if len(words) > 2000:
        return {"ok": False, "error": "评论最多 2000 个字符。"}, 200
    botstore.add_event(db, number, "commented", {"kind": "owner"}, {"text": words})
    return {"ok": True, "number": number}, 200


def close_item(number: int, status: str, note: str = "") -> tuple[dict[str, Any], int]:
    """End an item by the owner's word: its open questions close and whatever is at work on it stops."""
    config, db = _config(), _db()
    item = botstore.item(db, number)
    if item is None:
        return {"ok": False, "error": "没有找到这件事。"}, 404
    if item["status"] in botstore.CLOSED_STATUSES:
        return {"ok": False, "error": "这件事已经结束了。"}, 200
    for turn in botstore.turns(db):
        if turn.get("item_number") == number:
            bothost.stop(config, turn["id"])
    botstore.withdraw_asks(db, number)
    botstore.set_status(db, number, status, {"kind": "owner"}, note)
    return {"ok": True, "number": number, "status": status}, 200


def retry_item(number: int) -> tuple[dict[str, Any], int]:
    """Start again the bots whose link on this item failed."""
    import botflow

    answer = botflow.retry(_config(), number)
    return answer, 200 if answer.get("ok") else 400


def save_uploads(body: bytes, content_type: str) -> tuple[list[str], str | None]:
    """Screenshots sent from the page, stored under the home's upload directory for the next message."""
    config = _config()
    message = email.parser.BytesParser(policy=email.policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    root = Path(config["data_dir"]) / "attachments" / uuid.uuid4().hex[:12]
    saved: list[str] = []
    for part in message.iter_parts():
        filename = part.get_filename()
        payload = part.get_payload(decode=True)
        if not filename or payload is None:
            continue
        suffix = Path(filename).suffix.lower()
        if suffix not in launcher.IMAGE_EXTENSIONS or not 0 < len(payload) <= launcher.MAX_IMAGE_BYTES:
            continue
        if len(saved) >= launcher.MAX_IMAGES:
            break
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        safe = re.sub(r"[^\w.-]+", "_", Path(filename).name, flags=re.UNICODE)[:80] or "screenshot"
        target = root / safe
        target.write_bytes(payload)
        os.chmod(target, 0o600)
        saved.append(str(target))
    if not saved and root.exists():
        root.rmdir()
    return saved, None if saved or not body else "没有可用的图片：只收 png / jpg / jpeg / webp / gif / bmp，每张不超过 20MB，最多 6 张。"


# ---------------------------------------------------------------- the pipeline that ran before the team

def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_config()["db"]), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


_ARTIFACT_CACHE: dict[str, tuple[tuple[int, int], object]] = {}


def _artifact(path: Path) -> object | None:
    """A task artifact, parsed once per (mtime, size)."""
    try:
        stat = path.stat()
    except OSError:
        return None
    key = str(path)
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _ARTIFACT_CACHE.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        value = None
    if len(_ARTIFACT_CACHE) >= 1024:
        _ARTIFACT_CACHE.clear()
    _ARTIFACT_CACHE[key] = (stamp, value)
    return value


def _entries() -> list[tuple[dict, dict]]:
    """Every task with its artifacts, newest first."""
    db = _config()["db"]
    if not db.exists():
        return []
    try:
        with closing(_connect()) as conn, conn:
            rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC, rowid DESC LIMIT 200").fetchall()
    except sqlite3.Error:
        return []
    return [_row_task(row) for row in rows]


def _row_task(row: sqlite3.Row) -> tuple[dict, dict]:
    task = dict(row)
    try:
        task["request"] = json.loads(task.pop("request_json"))
    except (KeyError, json.JSONDecodeError):
        task["request"] = {}
    try:
        task["progress_history"] = json.loads(task.get("progress_history") or "[]")
    except (TypeError, json.JSONDecodeError):
        task["progress_history"] = []
    workdir = _config()["work_root"] / str(task.get("id") or "")
    files = {
        "verification": "verification-attempts.json", "validation_error": "validation-error.json", "final_result": "final-result.json",
        "provider_route": "provider-route.json", "triage": "triage-result.json", "signal_errors": "signal-errors.json", "mcode_run": "mcode-run.json",
    }
    return task, {name: _artifact(workdir / filename) for name, filename in files.items()}


def detail(task_id: str) -> dict | None:
    for task, artifacts in _entries():
        if task.get("id") != task_id:
            continue
        return {
            "id": task_id, "status": task.get("status"), "artifacts": {name: value for name, value in artifacts.items() if value is not None},
            "stale": task.get("status") == "running" and not launcher.alive(task.get("worker_pid")) and not launcher.supervisor_alive(_config(), task_id),
        }
    return None


# ---------------------------------------------------------------- the server

def _json(handler: BaseHTTPRequestHandler, value: object, status: int = 200) -> None:
    body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(body)


def _bytes(handler: BaseHTTPRequestHandler, data: bytes, kind: str, headers: dict[str, str] | None = None) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", kind)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(data)


def _origin_ok(handler: BaseHTTPRequestHandler) -> bool:
    origin = handler.headers.get("Origin")
    if not origin:
        return True
    try:
        host = urllib.parse.urlparse(origin).netloc
    except ValueError:
        return False
    return host == handler.headers.get("Host")


def _body(handler: BaseHTTPRequestHandler) -> bytes | None:
    try:
        length = int(handler.headers.get("Content-Length") or "0")
    except ValueError:
        return None
    if length < 0 or length > MAX_BODY:
        return None
    return handler.rfile.read(length) if length else b""


def _parts(path: str) -> list[str]:
    return [urllib.parse.unquote(part) for part in path.strip("/").split("/")]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        parts = _parts(path)
        try:
            if path == "/api/state":
                if not DEMO:
                    bothost.reap(_config())
                _json(self, state())
                return
            if path == "/api/health":
                _json(self, {"ok": True, "source": "demo" if DEMO else "live", "home": None if DEMO else str(HOME), "port": PORT})
                return
            if len(parts) == 4 and parts[:2] == ["api", "bots"] and parts[3] == "dialogue":
                found = bot_dialogue(parts[2])
                _json(self, found if found else {"error": "没有这个 bot。"}, 200 if found else 404)
                return
            if len(parts) == 3 and parts[:2] == ["api", "bots"]:
                found = bot_view(parts[2])
                _json(self, found if found else {"error": "没有这个 bot。"}, 200 if found else 404)
                return
            if len(parts) == 3 and parts[:2] == ["api", "chats"]:
                found = chat_view(parts[2])
                _json(self, found if found else {"error": "没有找到这段聊天。"}, 200 if found else 404)
                return
            if len(parts) == 3 and parts[:2] == ["api", "items"] and parts[2].isdigit():
                found = item_view(int(parts[2]))
                _json(self, found if found else {"error": "没有找到这件事。"}, 200 if found else 404)
                return
            if len(parts) == 3 and parts[:2] == ["api", "avatars"]:
                team = {bot["id"]: bot for bot in bothost.bots(_config())}
                if parts[2] not in team:
                    _json(self, {"error": "没有这个 bot。"}, 404)
                    return
                data, kind = avatar(team[parts[2]])
                # A picture may be opened on its own: it must not be able to run anything there.
                _bytes(self, data, kind, {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
                return
            if parts and parts[0] == "api" and len(parts) > 1 and parts[1] == "files":
                found = file(parts[2:])
                if found is None:
                    _json(self, {"error": "没有这个文件。"}, 404)
                    return
                _bytes(self, found[0], found[1])
                return
            if path.startswith("/api/tasks/"):
                found = detail(urllib.parse.unquote(path[len("/api/tasks/"):]))
                _json(self, found if found else {"error": "没有找到该任务。"}, 200 if found else 404)
                return
            if path in {"/", "/index.html"}:
                body = PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'none'")
                self.end_headers()
                self.wfile.write(body)
                return
            _json(self, {"error": "not found"}, 404)
        except (OSError, ValueError, KeyError) as exc:
            _json(self, {"ok": False, "error": f"本机读取失败：{type(exc).__name__}"}, 500)

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        # Only the panel's own page can post here: it sets a header no other page can,
        # and its origin always matches the host it was loaded from.
        if self.headers.get(MARKER) != "1" or not _origin_ok(self):
            _json(self, {"ok": False, "error": "只接受面板页面自己发出的请求。"}, 403)
            return
        body = _body(self)
        if body is None:
            _json(self, {"ok": False, "error": "请求体过大或格式不对。"}, 413)
            return
        if DEMO:
            _json(self, {"ok": False, "error": "演示模式只用来查看。去掉 --demo 启动面板，才能真的让 bot 干活。"}, 409)
            return
        if path == "/api/attachments":
            paths, error = save_uploads(body, self.headers.get("Content-Type") or "")
            refs = [ref for ref in (upload_ref(_config(), uploaded) for uploaded in paths) if ref]
            _json(self, {"ok": not error, "paths": paths, "files": refs, "error": error})
            return
        try:
            payload = json.loads(body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            _json(self, {"ok": False, "error": "请求不是合法的 JSON。"}, 400)
            return
        if not isinstance(payload, dict):
            payload = {}
        parts = _parts(path)
        try:
            if path == "/api/chats":
                answer, status = post_chat(payload)
                _json(self, answer, status)
                return
            if len(parts) == 4 and parts[:2] == ["api", "chats"] and parts[3] == "read":
                if not botstore.chat(_db(), parts[2]):
                    _json(self, {"ok": False, "error": "没有找到这段聊天。"}, 404)
                    return
                botstore.mark_read(_db(), parts[2])
                _json(self, {"ok": True})
                return
            if len(parts) == 4 and parts[:2] == ["api", "turns"] and parts[3] == "stop":
                _json(self, bothost.stop(_config(), parts[2]))
                return
            if len(parts) == 3 and parts[:2] == ["api", "asks"]:
                _json(self, bothost.answer(_config(), parts[2], _int(payload.get("choice")), str(payload.get("text") or "")))
                return
            if len(parts) == 4 and parts[:2] == ["api", "items"] and parts[2].isdigit():
                number, action = int(parts[2]), parts[3]
                if action == "comment":
                    answer, status = comment(number, str(payload.get("text") or ""))
                elif action == "cancel":
                    answer, status = close_item(number, "canceled", str(payload.get("reason") or "")[:300])
                elif action == "done":
                    answer, status = close_item(number, "done", "你标记为已完成")
                elif action == "retry":
                    answer, status = retry_item(number)
                else:
                    answer, status = {"ok": False, "error": "没有这个操作。"}, 404
                _json(self, answer, status)
                return
            if path == "/api/tasks":
                _json(self, launcher.dispatch(_config(), payload))
                return
            if len(parts) == 4 and parts[:2] == ["api", "tasks"]:
                task_id, action = urllib.parse.unquote(parts[2]), parts[3]
                if action == "followup":
                    _json(self, launcher.queue_followup(_config(), task_id, str(payload.get("question") or "")))
                    return
                if action == "stop":
                    _json(self, launcher.stop(_config(), task_id))
                    return
                if action == "restart":
                    _json(self, launcher.restart(_config(), task_id))
                    return
        except (OSError, ValueError, KeyError) as exc:
            _json(self, {"ok": False, "error": f"本机操作失败：{type(exc).__name__}"}, 500)
            return
        _json(self, {"error": "not found"}, 404)

    def log_message(self, format: str, *args: object) -> None:
        return


def snapshot(destination: Path) -> None:
    """The demo page as one file: the same HTML, with the demo answers embedded instead of fetched."""
    global SNAPSHOT
    SNAPSHOT = True
    answers: dict[str, object] = {"/api/state": state()}
    db = _db()
    for bot in bothost.bots(_config()):
        answers[f"/api/bots/{bot['id']}"] = bot_view(bot["id"])
        answers[f"/api/bots/{bot['id']}/dialogue"] = bot_dialogue(bot["id"])
    for chat in botstore.chats(db):
        answers[f"/api/chats/{chat['id']}"] = chat_view(chat["id"])
    for number in [item["number"] for item in botstore.items(db, statuses=botstore.OPEN_STATUSES + botstore.CLOSED_STATUSES)]:
        answers[f"/api/items/{number}"] = item_view(number)
    SNAPSHOT = False
    shim = (
        "<script>window.__HLJ_ANSWERS__=" + json.dumps(answers, ensure_ascii=False).replace("</", "<\\/") + ";"
        "window.fetch=function(url,options){var a=window.__HLJ_ANSWERS__;var u=String(url).split('?')[0];"
        "return Promise.resolve({ok:u in a,status:u in a?200:404,json:function(){return Promise.resolve(a[u]||{error:'not found'});}});};</script>"
    )
    destination.write_text(PAGE.replace("<script>\nconst", shim + "\n<script>\nconst", 1), encoding="utf-8")


def main() -> int:
    global DEMO, HOME, HOST, PORT
    parser = argparse.ArgumentParser(description="HLJ 编排面板")
    parser.add_argument("--demo", action="store_true", help="a scripted day of the team instead of the home's own")
    parser.add_argument("--home", default=str(HOME), help="where the team's store and settings live (default: $HLJ_HOME)")
    parser.add_argument("--host", help="address to listen on (default: HLJ_PANEL_HOST or 127.0.0.1)")
    parser.add_argument("--port", type=int, help="port to listen on (default: HLJ_PANEL_PORT or 9120)")
    parser.add_argument("--snapshot", metavar="FILE", help="write the demo page as one HTML file and exit")
    args = parser.parse_args()
    HOME = Path(args.home).expanduser().resolve()
    # The home's own settings come first, so its port is honoured unless the caller named one.
    # An empty line exports nothing: left in the environment it would read as a set, blank key.
    for key, value in launcher.load_env(HOME / ".env").items():
        if value.strip():
            os.environ.setdefault(key, value)
    HOST = args.host or os.environ.get("HLJ_PANEL_HOST", HOST)
    PORT = args.port or int(os.environ.get("HLJ_PANEL_PORT", PORT))
    if args.snapshot:
        DEMO = True
        snapshot(Path(args.snapshot).expanduser().resolve())
        print(f"wrote {args.snapshot}")
        return 0
    DEMO = args.demo
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        raise SystemExit(f"cannot listen on http://{HOST}:{PORT}: {exc}. Set HLJ_PANEL_PORT to a free port.")
    print(f"HLJ panel listening on http://{HOST}:{PORT} ({'demo' if DEMO else str(HOME)})", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
