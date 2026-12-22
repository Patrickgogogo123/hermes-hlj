#!/usr/bin/env python3
"""The panel: the team's home on one local page.

A team of bots works out of it: the five it ships with, or whichever the
owner keeps on the flow. The page shows each one's chats, the items they
make of what they read, and what needs the owner; it starts a bot's turn when
the owner writes to it. It listens on 127.0.0.1 only: the page can start
processes and operate a window, so it is never served to a network.

    python3 dashboard.py            # the home's own team
    python3 dashboard.py --demo     # a scripted day in the life of the team
    python3 dashboard.py --snapshot out.html   # the demo page as one file, for review

"""

from __future__ import annotations

import argparse
import base64
import email.parser
import email.policy
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from contextlib import suppress
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import botgraph  # noqa: E402
import botassist  # noqa: E402
import botgit  # noqa: E402
import botgitlab  # noqa: E402
import botmonitor  # noqa: E402
import mcodetui  # noqa: E402
import mcoderound  # noqa: E402
import botkeys  # noqa: E402
import botmodel  # noqa: E402
import botmodels  # noqa: E402
import botstore  # noqa: E402
import botview  # noqa: E402
import bothost  # noqa: E402
import launcher  # noqa: E402
from bots import catalog  # noqa: E402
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
    """The bot's picture: a file its owner put in the assets folder, else the mark of its model's vendor, else its initial on its colour."""
    config = _config()
    assets = Path(config["bots_root"]) / "assets"
    for candidate in (assets / f"{bot['id']}.svg", assets / f"{bot['id']}.png", assets / str(bot.get("avatar") or "")):
        name = str(candidate.name)
        if candidate.parent == assets and _NAME.fullmatch(name) and candidate.is_file() and candidate.stat().st_size <= 512 * 1024:
            return candidate.read_bytes(), "image/svg+xml" if candidate.suffix == ".svg" else "image/png"
    mark = botmodels.tile(botmodels.vendor_of(bot.get("model")))
    if mark:
        return mark.encode("utf-8"), "image/svg+xml"
    return _avatar_svg(bot).encode("utf-8"), "image/svg+xml"


def _avatar_src(bot: dict[str, Any]) -> str:
    if SNAPSHOT:
        data, kind = avatar(bot)
        return f"data:{kind};base64," + base64.b64encode(data).decode("ascii")
    return f"/api/avatars/{bot['id']}"


def _rows(db: Path) -> dict[str, Any]:
    """Everything the overview reads, in a handful of queries."""
    return {
        "live": botstore.turns(db),
        "ended": botstore.turns(db, ("done", "failed", "interrupted")),
        "chats": botstore.chats(db),
        "asks": botstore.asks(db, status=None),
        "items": botstore.items(db, statuses=botstore.OPEN_STATUSES + botstore.CLOSED_STATUSES, limit=200),
        "links": botstore.links(db),
        "closers": botstore.closers(db),
    }


def _listing(config: dict[str, Any], rows: dict[str, list[dict[str, Any]]], now: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    # The side shows the team as it stands on the flow; an item on its way may still name a bot that was since taken off it.
    side = botview.sidebar(bothost.bots(config), rows["chats"], rows["live"] + rows["ended"], rows["asks"], now, _alive, rows["links"], rows["items"])
    listing = botview.item_rows(rows["items"], rows["links"], rows["asks"], rows["live"], bothost.library(config), now, _alive, rows.get("closers"))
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
    # Whether each bot's key is there is said by name: a card that cannot work says so and asks for it.
    keys = {bot["id"]: bothost.public(bot, config) for bot in bothost.bots(config)}
    for row in side:
        row["avatar_src"] = _avatar_src(row)
        # The demo shows the team, not this machine: it says nothing about keys either.
        row["has_key"] = None if DEMO else bool(keys.get(row["id"], {}).get("has_key"))
        row["key_name"] = "" if DEMO else str(keys.get(row["id"], {}).get("key_name") or "")
    groups = botview.groups(listing, include_closed=True)
    return {
        "now": now,
        "source": {"kind": "demo" if DEMO else "live", "home": None if DEMO else str(HOME)},
        # The demo page shows the team, not this machine: it claims nothing about keys or permissions.
        "ready": {"ready": True, "problems": [], "warnings": [], "push": "ask"} if DEMO else bothost.readiness(config),
        "bots": side, "items": listing,
        "counts": {group["key"]: len(group["items"]) for group in groups},
        # The flow as the page draws it, with whether each way out on it has what it needs, and what the kinds cost.
        "workflow": {**botgraph.public(config), "outlets": _outlets(config), "waykinds": _way_kinds(config)},
        # The watch on the feedback groups, with whether a round is running this instant.
        "monitor": {"groups": [], "interval": botmonitor.DEFAULT_INTERVAL, "running": False, "started_at": "", "last": {}} if DEMO else {**botmonitor.read(config), **_watcher_status()},
    }


def bot_view(bot_id: str) -> dict[str, Any] | None:
    """One bot's side panel: its activity, its chats and the schedules it runs on."""
    config, db = _config(), _db()
    bot = _bot(config, bot_id)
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
    bot = _bot(config, bot_id)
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
        "threads": botview.dialogue(bot_id, bothost.bots(config), items, links, journals, turns, asks, now, _alive),
        "now": now,
    }


def chat_view(chat_id: str) -> dict[str, Any] | None:
    config, db = _config(), _db()
    chat = botstore.chat(db, chat_id) if Path(db).exists() else None
    if chat is None:
        return None
    bot = _bot(config, str(chat["bot_id"]))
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
        item, botstore.events(db, number), botstore.links(db, number), botstore.asks(db, status=None), botstore.pushes(db, number), bothost.library(config), now,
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
    if _bot(config, bot_id) is None:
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


def set_type(number: int, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Change what kind of matter an item is. Whoever stood aside for the old kind gets its turn for the new one.

    Once anything has left the flow for an item, its kind is what it was: to change it then would be to send it somewhere else.
    """
    import botflow

    config, db = _config(), _db()
    item = botstore.item(db, number)
    if item is None:
        return {"ok": False, "error": "没有找到这件事。"}, 404
    task_type = str(payload.get("task_type") or "").strip()
    if task_type not in catalog.TASK_TYPES:
        return {"ok": False, "error": "事项只能是排障、使用咨询或需求。"}, 200
    if item["status"] in botstore.CLOSED_STATUSES:
        return {"ok": False, "error": "这件事已经关了，类型不能再改。"}, 200
    if botflow.delivered(config, number):
        return {"ok": False, "error": "这件事已经有东西送出去了，类型不能再改。"}, 200
    was = str(item.get("task_type") or "debug")
    state: dict[str, Any] = {}
    if task_type != was:
        botstore.set_item(db, number, task_type=task_type)
        botstore.add_event(
            db, number, "status", {"kind": "owner"},
            {"from": botview.TASK_LABEL.get(was, was), "to": botview.TASK_LABEL[task_type], "note": "改了类型"},
        )
        if item["status"] != "planned":
            # Whoever stood aside is forgotten, and what is at the top and has no link is begun again; the rest the flow works out.
            botstore.clear_links(db, number, states=("skipped",))
            botstore.set_status(db, number, "working", {"kind": "owner"}, note="改了类型")
            botstore.set_item(db, number, wait_event=None)
            botflow.revive(config, number)
            state = botflow.converge(config, number)
    return {"ok": True, "item": number, "task_type": task_type, "state": state}, 200


# How long a soul may be: a page of instructions, not a book.
SOUL_CHARS = 20000


def soul_of(bot_id: str) -> tuple[dict[str, Any], int]:
    """A bot's words in both layers: the level's, and its own on top of them when there are any."""
    if _bot(_config(), bot_id) is None:
        return {"ok": False, "error": "没有这个 bot。"}, 404
    config = _config()
    text, mine = catalog.soul_of(config, bot_id)
    return {
        "ok": True, "soul": text, "overridden": mine,
        "level": catalog.level_soul(config, bot_id), "own": catalog.own_soul(config, bot_id),
    }, 200


def save_soul(bot_id: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Write the bot's own layer of words from the page, kept in its folder in the home; the repository is never touched.

    The level's words stay underneath whatever is written here. An empty text takes the own layer
    away: the bot goes back to its level's words alone. A turn already running goes on with the
    words it started with; the next one starts with these.
    """
    config = _config()
    if _bot(config, bot_id) is None:
        return {"ok": False, "error": "没有这个 bot。"}, 404
    text = str(payload.get("soul") or "").strip()
    if len(text) > SOUL_CHARS:
        return {"ok": False, "error": f"提示词太长了，最多 {SOUL_CHARS} 个字符。"}, 200
    if text and not text.lstrip().startswith("#"):
        return {"ok": False, "error": "要用 Markdown 写，第一行起个标题，例如「# 只看支付域的日志」。"}, 200
    if text and text.strip() == catalog.level_soul(config, bot_id).strip():
        # 抄一遍层级的话没有意义：当作没写，回到只用层级提示词。
        text = ""
    path = Path(config["bots_root"]) / bot_id / "SOUL.md"
    try:
        if text:
            botkeys.write_private(path, text + "\n")
        else:
            with suppress(OSError):
                path.unlink()
    except OSError:
        return {"ok": False, "error": "没能写进 bot 的文件夹。"}, 500
    after = catalog.soul_of(_config(), bot_id)
    return {"ok": True, "overridden": bool(text), "soul": after[0], "own": catalog.own_soul(_config(), bot_id), "level": catalog.level_soul(_config(), bot_id)}, 200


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


# ---------------------------------------------------------------- a bot's key

def _bot(config: dict[str, Any], bot_id: str) -> dict[str, Any] | None:
    """A bot by its id, among all there are: one only in the library still has its chats, its key and its settings."""
    return next((entry for entry in bothost.library(config) if entry["id"] == bot_id), None)


def _key_name(bot: dict[str, Any], config: dict[str, Any]) -> str:
    return str(bothost.public(bot, config).get("key_name") or "")


def key_status(bot_id: str) -> tuple[dict[str, Any], int]:
    """What the page may know about a bot's key: its variable's name, whether it holds something, who else answers with it."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    config = _config()
    bot = _bot(config, bot_id)
    if bot is None:
        return {"ok": False, "error": "没有这个 bot。"}, 404
    name = _key_name(bot, config)
    # A key belongs to a provider, so every bot on that provider answers with the same one.
    shared = [entry["name"] for entry in bothost.library(config) if entry["id"] != bot_id and name and _key_name(entry, config) == name]
    return {"ok": True, "bot_id": bot_id, **botkeys.status(config.get("values") or {}, name), "shared_with": shared}, 200


def save_key(bot_id: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Keep the key the owner typed, under the name this bot's provider names. The answer says the name, never the value."""
    config = _config()
    bot = _bot(config, bot_id)
    if bot is None:
        return {"ok": False, "error": "没有这个 bot。"}, 404
    name = _key_name(bot, config)
    if not name:
        return {"ok": False, "error": "这个 bot 的服务商没有说密钥放在哪个变量里。"}, 200
    try:
        botkeys.save(HOME, name, payload.get("value"))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 200
    except OSError:
        return {"ok": False, "error": "没能写进 .env。"}, 500
    # A value the panel started with would stand over the file until a restart: the new one takes its place now.
    os.environ[name] = botkeys.value_of(payload.get("value"))
    answer, status = key_status(bot_id)
    return {**answer, "ok": True}, status


# What a refused check means, in words; the rest come from the table the chat uses.
_CHECK_LABELS = {"MODEL_NO_CREDENTIAL": "没有配置密钥", "MODEL_BAD_RESPONSE": "模型没有返回消息", "CHECK_FAILED": "没能验证"}


def check_key(bot_id: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Whether a key opens this bot's model: one call of a single token, and nothing written anywhere."""
    config = _config()
    bot = _bot(config, bot_id)
    if bot is None:
        return {"ok": False, "error": "没有这个 bot。"}, 404
    name = _key_name(bot, config)
    try:
        value = botkeys.value_of(payload.get("value"))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 200
    probe = {**config, "values": {**(config.get("values") or {}), name: value}}
    try:
        botmodel.complete(probe, {**bot, "params": {"max_tokens": 1}}, [{"role": "user", "content": "ping"}], timeout=20)
    except botmodel.ModelError as exc:
        return {"ok": False, "code": exc.code, "label": _CHECK_LABELS.get(exc.code) or botview.reason(exc.code)}, 200
    except Exception:  # noqa: BLE001 - whatever the gateway did, the owner gets a word and not a traceback
        return {"ok": False, "code": "CHECK_FAILED", "label": _CHECK_LABELS["CHECK_FAILED"]}, 200
    return {"ok": True}, 200


# ---------------------------------------------------------------- the ways out and what they need of this machine

# Which variable each way out's secret is kept under. spec.md writes a file of this machine and needs nothing.
_OUTLET_ENVS: dict[str, tuple[str, ...]] = {"gitlab": (botgitlab.TOKEN_ENV,), "webhook": botgraph.WEBHOOK_ENVS, "spec": ()}


def _outlet_env(way: str, payload: dict[str, Any]) -> tuple[str | None, str]:
    """The variable one way out's secret goes under, from what the dialog sent. (None, why) when the name is no good."""
    envs = _OUTLET_ENVS.get(way)
    if not envs:
        return None, ""
    if len(envs) == 1:
        return envs[0], ""
    env = str(payload.get("env") or "").strip()
    if env not in envs:
        return None, "要用反馈群或研发群的地址变量。"
    return env, ""


def _webhook_url(value: str) -> str | None:
    """A group robot's address as it will be sent to, or why it cannot be one. Only its shape is judged here."""
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return "群机器人地址要以 http 或 https 开头，还要有主机名。"
    return None


def save_outlet_key(way: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Keep what the owner pasted for a way out, under its variable's name. The answer says the name, never the value."""
    env, why = _outlet_env(way, payload)
    if env is None:
        return {"ok": False, "error": why or "这个出口不用配密钥。"}, 404 if way not in _OUTLET_ENVS else 200
    try:
        value = botkeys.value_of(payload.get("value"))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 200
    if way == "webhook":
        why = _webhook_url(value)
        if why:
            return {"ok": False, "error": why}, 200
    try:
        botkeys.save(HOME, env, value)
    except OSError:
        return {"ok": False, "error": "没能写进 .env。"}, 500
    # A value the panel started with would stand over the file until a restart: the new one takes its place now.
    os.environ[env] = value
    return {"ok": True, "name": env, "from_shell": env in launcher.SHELL_ENV}, 200


def check_outlet_key(way: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Whether what was pasted would work, tried without writing anything anywhere.

    GitLab is asked for /user with the token as typed; a group robot's address is only judged by its
    shape here — pinging it would put a message in the group, and that is the owner's send, not a check.
    """
    env, why = _outlet_env(way, payload)
    if env is None:
        return {"ok": False, "error": why or "这个出口不用配密钥。"}, 404 if way not in _OUTLET_ENVS else 200
    try:
        value = botkeys.value_of(payload.get("value"))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 200
    if way == "webhook":
        why = _webhook_url(value)
        if why:
            return {"ok": False, "error": why}, 200
        return {"ok": True, "message": "地址格式没问题。真的通不通，要等第一次推送才知道。"}, 200
    try:
        answer = botgitlab.check_token(_config(), value)
    except botgitlab.GitlabError as exc:
        return {"ok": False, "error": exc.message}, 200
    return {"ok": True, "message": answer["message"]}, 200


# ---------------------------------------------------------------- the assistant, and the doors it may use

def save_secret(name: Any, value: str) -> tuple[dict[str, Any], int]:
    """Keep a secret under a variable the panel itself reads: a provider's key, a group robot's address, a GitLab token.

    The name is judged against the variables this home actually names — nothing
    else may be written, so the assistant cannot use this door to leave itself
    a note in the environment. The answer says the name, never the value.
    """
    config = _config()
    wanted = str(name or "").strip()
    known = {str(spec.get("auth_env") or "") for spec in (config.get("triage_providers") or {}).values()}
    known |= set(botgraph.WEBHOOK_ENVS) | {botgitlab.TOKEN_ENV}
    known.discard("")
    if wanted not in known:
        return {"ok": False, "error": "这个变量名不属于面板要用的密钥或地址。"}, 200
    try:
        clean = botkeys.value_of(value)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 200
    if wanted in botgraph.WEBHOOK_ENVS:
        why = _webhook_url(clean)
        if why:
            return {"ok": False, "error": why}, 200
    try:
        botkeys.save(HOME, wanted, clean)
    except OSError:
        return {"ok": False, "error": "没能写进 .env。"}, 500
    os.environ[wanted] = clean
    return {"ok": True, "name": wanted, "from_shell": wanted in launcher.SHELL_ENV}, 200


def try_provider_key(provider: str, value: str) -> tuple[dict[str, Any], int]:
    """Whether a pasted key would open one of the provider's models, tried without writing anything anywhere."""
    config = _config()
    spec = (config.get("triage_providers") or {}).get(str(provider or "").strip())
    if not isinstance(spec, dict):
        return {"ok": False, "error": "没有这个服务商。"}, 200
    try:
        clean = botkeys.value_of(value)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 200
    vendor = botmodels.vendor_named(str(provider or "").strip())
    model = str(((vendor or {}).get("models") or [{}])[0].get("model") or "")
    probe = {**config, "values": {**(config.get("values") or {}), str(spec.get("auth_env") or ""): clean}}
    try:
        botmodel.complete(probe, {"id": "probe", "name": "probe", "provider": provider, "model": model, "params": {"max_tokens": 1}}, [{"role": "user", "content": "ping"}], timeout=20)
    except botmodel.ModelError as exc:
        return {"ok": False, "code": exc.code, "label": _CHECK_LABELS.get(exc.code) or botview.reason(exc.code)}, 200
    except Exception:  # noqa: BLE001 - whatever the gateway did, the owner gets a word and not a traceback
        return {"ok": False, "code": "CHECK_FAILED", "label": _CHECK_LABELS["CHECK_FAILED"]}, 200
    return {"ok": True, "message": "这把密钥能通。"}, 200


def _assist_overview() -> dict[str, Any]:
    """The panel as the assistant should see it: the team, the flow, the doors out, and the newest items."""
    config = _config()
    db = _db()
    listed = []
    for bot in catalog.definitions(config):
        shown = bothost.public(bot, None if DEMO else config)
        listed.append({key: shown.get(key) for key in ("id", "name", "role", "model", "provider", "has_key", "key_name")})
    items = []
    if db.exists():
        rows = botstore.items(db, statuses=botstore.OPEN_STATUSES, limit=20)
        items = [{"number": row.get("number"), "title": str(row.get("title") or "")[:60], "status": row.get("status"), "type": row.get("task_type")} for row in rows]
    providers_answer, _status = providers()
    return {
        "bots": listed,
        "edges": botgraph.load(config)["edges"],
        "outlets": _outlets(config),
        "waykinds": _way_kinds(config),
        "providers": providers_answer.get("providers") or [],
        "items": items,
    }


def _assist_items(status: str) -> dict[str, Any]:
    """The items, light: enough to talk about progress, not enough to act on here."""
    db = _db()
    if not db.exists():
        return {"ok": True, "items": []}
    statuses = botstore.OPEN_STATUSES + botstore.CLOSED_STATUSES if status == "all" else botstore.OPEN_STATUSES
    rows = botstore.items(db, statuses=statuses, limit=50)
    return {"ok": True, "items": [{"number": row.get("number"), "title": str(row.get("title") or "")[:60], "status": row.get("status"), "type": row.get("task_type")} for row in rows]}


def _clip(value: Any, limit: int = 400) -> Any:
    """The same value with its long text cut short: enough for the assistant to read, never the whole report."""
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, list):
        return [_clip(entry, limit) for entry in value[:20]]
    if isinstance(value, dict):
        return {str(key): _clip(entry, limit) for key, entry in value.items()}
    return value


def _report_line(report: Any) -> str:
    """The one sentence a locator's report boils down to, cut short."""
    data = report if isinstance(report, dict) else {}
    return _clip(data.get("summary") or data.get("root_cause") or data.get("note") or "", 400)


def _assist_item_detail(item: dict[str, Any], stage_word: str) -> dict[str, Any]:
    """One item as the assistant reads it: the page's view cut down to what answers 「到哪一步了」."""
    number = int(item["number"])
    view = item_view(number) or {}
    verdict_row = view.get("verdict") if isinstance(view.get("verdict"), dict) else None
    return {
        "number": number,
        "title": _clip(view.get("title") or item.get("title") or "", 200),
        "status": view.get("status") or item.get("status"),
        "status_label": view.get("status_label") or "",
        "task_type": view.get("task_type") or item.get("task_type") or "",
        "task_label": view.get("task_label") or "",
        "stage": stage_word,
        "owner": view.get("owner_name") or "",
        "reports": [
            {"name": entry.get("name") or entry.get("bot") or "", "state": entry.get("state") or "", "summary": _report_line(entry.get("report"))}
            for entry in view.get("reports") or []
        ],
        "verdict": None if verdict_row is None else {
            "decision": verdict_row.get("decision") or "",
            "summary": _clip(verdict_row.get("summary") or "", 400),
            "insufficient": bool(verdict_row.get("insufficient")),
            "missing": [str(gap)[:200] for gap in (verdict_row.get("missing") or [])][:10],
        },
        "fix": _clip(view.get("fix") or {}),
        "outlets": [
            {
                "name": entry.get("name") or "", "state": entry.get("state") or "", "label": entry.get("label") or "",
                "result": _clip(entry.get("result") or {}),
            }
            for entry in view.get("outlets") or []
        ],
        "asks": [
            {"id": str(entry.get("id") or ""), "kind": entry.get("kind") or "", "question": _clip(entry.get("question") or "", 400)}
            for entry in view.get("asks") or []
        ],
        "comments": [
            {"text": _clip(entry.get("text") or "", 400), "who": entry.get("who") or "", "clock": entry.get("clock") or ""}
            for entry in (view.get("comments") or [])[-5:]
        ],
        "timeline": [
            {"line": _clip(entry.get("line") or "", 400), "clock": entry.get("clock") or ""}
            for entry in (view.get("timeline") or [])[-8:]
        ],
    }


def _assist_item_progress(query: str) -> dict[str, Any]:
    """Where an item stands, for the assistant: by number, or by words in its title or description.

    One match comes back with the whole picture in short; several come back as at most five rows to
    pick from; nothing found says so.
    """
    words = str(query or "").strip()
    nothing: dict[str, Any] = {"ok": True, "items": [], "detail": None}
    if not words:
        return {**nothing, "note": "要给事项编号，或者给一个关键词。"}
    config, db = _config(), _db()
    if not db.exists():
        return {**nothing, "note": "还没有任何事项。"}
    if words.isdigit():
        found = botstore.item(db, int(words))
        matches = [found] if found is not None else []
        if not matches:
            return {**nothing, "note": f"没有编号为 {words} 的事项。"}
    else:
        needle = words.lower()
        matches = [
            row for row in botstore.items(db)
            if needle in str(row.get("title") or "").lower() or needle in str(row.get("description") or "").lower()
        ]
        if not matches:
            return {**nothing, "note": f"没有找到标题或描述里有「{words}」的事项。"}
    names = {bot["id"]: str(bot.get("name") or bot["id"]) for bot in bothost.library(config)}
    rows: list[dict[str, Any]] = []
    stages: list[str] = []
    for row in matches[:5]:
        number = int(row["number"])
        stage_word = botview.stage(row, botstore.links(db, number), botstore.asks(db, item_number=number, status="open"), names)
        stages.append(stage_word)
        rows.append({
            "number": number, "title": _clip(row.get("title") or "", 100), "status": row.get("status"),
            "status_label": botview.STATUS_LABEL.get(str(row.get("status")), ""), "stage": stage_word,
        })
    if len(matches) > 1:
        more = "，先列前 5 件" if len(matches) > 5 else ""
        return {"ok": True, "items": rows, "detail": None, "note": f"找到 {len(matches)} 件相符的事项{more}；要哪一件请给编号。"}
    return {"ok": True, "items": rows, "detail": _assist_item_detail(matches[0], stages[0])}


def _intake_bot(config: dict[str, Any] | None = None) -> str:
    """The bot on the flow that takes things in; "" when the flow has none."""
    config = _config() if config is None else config
    shape = botgraph.load(config)
    roles = botgraph.parts(config, shape)
    return next((str(node.get("id") or "") for node in shape["nodes"] if roles.get(str(node.get("id") or "")) == "intake"), "")


def _assist_create_item(text: str) -> dict[str, Any]:
    """Say something to the intake bot on the flow, as the owner would, so the team takes it on as an item."""
    config = _config()
    bot_id = _intake_bot(config)
    if not bot_id:
        return {"ok": False, "error": "流程图上没有采集 bot。"}
    answer = bothost.say(config, bot_id, str(text or "").strip())
    result: dict[str, Any] = {
        "ok": bool(answer.get("ok")), "bot": bot_id,
        "turn_id": str(answer.get("turn_id") or ""), "started": bool(answer.get("started")),
    }
    if answer.get("error"):
        result["error"] = str(answer["error"])
    return result


def _assist_answer_ask(ask_id: str, choice: Any, text: str, confirmed: Any) -> tuple[dict[str, Any], int]:
    """Answer a bot's question, or settle a push or merge request, which only goes through on the owner's clear word."""
    key = str(ask_id or "").strip()
    row = botstore.ask(_db(), key)
    if row is None:
        return {"ok": False, "error": "没有找到这个提问。"}, 200
    if row.get("kind") != "question" and not confirmed:
        return {"ok": False, "error": "这是对外动作：先把要发出去的内容告诉主人，等主人明确确认后再试。"}, 200
    return bothost.answer(_config(), key, _int(choice), str(text or "")), 200


def _assist_stop_turn(turn_id: str) -> tuple[dict[str, Any], int]:
    """Stop a running turn, as the page's stop button does."""
    return bothost.stop(_config(), str(turn_id or "")), 200


def _assist_gitlab_account(action: str, host: str = "", token: str = "", root: str = "") -> dict[str, Any]:
    """GitLab account status, a token check or a save; the token goes straight to botgit and is never kept here."""
    return botgit.account(_config(), str(action or "status"), str(host or ""), str(token or ""), str(root or ""))


def assist_history() -> tuple[dict[str, Any], int]:
    """The main chat's talk so far, kept under the home."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    return {"ok": True, "history": botassist.history(_config())}, 200


def assist_clear() -> tuple[dict[str, Any], int]:
    """Forget the main chat's talk."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    botassist.clear_history(_config())
    return {"ok": True}, 200


def gitlab_account_view() -> tuple[dict[str, Any], int]:
    """What this home knows about its GitLab account: never the token itself."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    return botgit.account(_config(), "status"), 200


def gitlab_account_save(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Check or keep a GitLab account from what the owner typed. The token lives only in this request and botgit's hands."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    host = str(payload.get("host") or "").strip()
    token = str(payload.get("token") or "")
    root = str(payload.get("root") or "").strip()
    action = "verify" if payload.get("verify_only") else "save"
    return botgit.account(_config(), action, host, token, root), 200


def gitlab_dirs_view(path: str) -> tuple[dict[str, Any], int]:
    """The folders under a path, so that the owner can pick where the snapshots go without typing the whole path."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    return botgit.list_dirs(_config(), str(path or "")), 200


def gitlab_pull_view() -> tuple[dict[str, Any], int]:
    """How the pull of the account's repositories stands."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    return botgit.pull_status(_config()), 200


def gitlab_pull_start() -> tuple[dict[str, Any], int]:
    """Start pulling every repository of the GitLab account into the code snapshots."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    return botgit.start_pull(_config()), 200


def assist_view() -> tuple[dict[str, Any], int]:
    """What the page opens the assistant with: the model it answers with, and whether its key is there."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    config = _config()
    chosen = botassist.settings(config)
    spec = (config.get("triage_providers") or {}).get(chosen["provider"]) or {}
    status = botkeys.status(config.get("values") or {}, spec.get("auth_env"))
    return {"ok": True, **chosen, "key_name": str(status.get("key_name") or ""), "has_key": bool(status.get("has_key")), "from_shell": bool(status.get("from_shell"))}, 200


def assist_run(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """One exchange with the assistant: the owner's words in, its answer and its deeds out.

    The talk is kept under the home, so the page's own history is no longer read (None lets botassist use and record it).
    """
    text = str(payload.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": "想让我做什么，说一句。"}, 200
    answer, status = botassist.run(_config(), text[:8000], None, {
        "overview": _assist_overview,
        "make_bot": make_bot,
        "save_settings": save_settings,
        "save_soul": save_soul,
        "save_secret": save_secret,
        "try_key": try_provider_key,
        "list_items": _assist_items,
        "monitor_list": lambda: monitor_view()[0],
        "monitor_change": monitor_groups_change,
        "item_progress": _assist_item_progress,
        "create_item": _assist_create_item,
        "comment": comment,
        "retry_item": retry_item,
        "close_item": close_item,
        "set_type": set_type,
        "answer_ask": _assist_answer_ask,
        "stop_turn": _assist_stop_turn,
        "gitlab_account": _assist_gitlab_account,
        "gitlab_pull_start": lambda: botgit.start_pull(_config()),
        "gitlab_pull_status": lambda: botgit.pull_status(_config()),
    })
    return answer, status


def assist_settings(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    return botassist.save_settings_file(_config(), payload)


# ---------------------------------------------------------------- 监控群与面板自己的巡检

_WATCHER: botmonitor.Watcher | None = None


def _watch_hand_over(news: list[dict[str, Any]]) -> dict[str, Any]:
    """巡检读到的新消息，像主人那样说给流程上的采集 bot：由它切成事项，按现在的流程派下去。

    一轮里的新消息合成一句说。采集一次只答一轮，紧跟在后面的话会被它挡回来；
    被挡回来的这一轮就不算交出去，巡检留着这些群下一轮再说。
    """
    bot_id = _intake_bot()
    if not bot_id:
        return {"ok": False, "error": "流程图上没有采集 bot。"}
    # 点进会话读到的全文和图片内容接在预览后面：采集立不立得了项，看的是它们。
    text = "\n\n".join(
        "群：" + str(entry.get("group") or "") + "\n"
        + (str(entry.get("who")) + ": " if entry.get("who") else "") + str(entry.get("text") or "")
        + ("\n" + str(entry["more"]) if entry.get("more") else "")
        for entry in news)
    answer = bothost.say(_config(), bot_id, text)
    return {"ok": bool(answer.get("ok")), "error": str(answer.get("error") or "")}


def _intake_model() -> dict[str, Any]:
    """读图和采集是一件事：读屏幕的就是流程上采集 bot 自己的模型，采集的设置里是哪个，读的就是哪个。
    流程上没有采集 bot、或它没写模型时是 {}：巡检就用它自带的那一个。"""
    bot_id = _intake_bot()
    bot = next((entry for entry in bothost.bots(_config()) if entry.get("id") == bot_id), None)
    return dict(bot) if bot and str(bot.get("model") or "").strip() else {}


def _watch_config() -> dict[str, Any]:
    """面板的配置，带上读屏幕的模型：巡检的每一轮、页面上巡检的那一块，都从这里拿。"""
    config = _config()
    return {**config, "reader": _intake_model()}


def _make_items(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 mcode 巡检切成的事项建进团队，并派给流程里排在前面的 bot。

    采集不再接模型：事项是 mcode 读屏、读全文之后切好的，这里只负责落库和派发。
    同一件事（同名、同反馈人）只建一次。
    """
    import botflow

    config, db = _config(), _db()
    bot_id = _intake_bot(config)
    if not bot_id:
        return []
    chat_id = botstore.home_chat_id(bot_id)
    made: list[dict[str, Any]] = []
    for entry in entries:
        title = str(entry.get("title") or "").strip()[:300]
        description = str(entry.get("description") or "").strip()[:6000]
        if not title or not description:
            continue
        asker = str(entry.get("asker") or "").strip()[:64]
        if any(row["title"] == title and str((row.get("context") or {}).get("asker") or "") == asker for row in botstore.items(db)):
            continue
        said = str(entry.get("task_type") or "debug")
        context: dict[str, Any] = {"source": "mcode"}
        if asker:
            context["asker"] = asker
        item = botstore.create_item(
            db, bot_id, chat_id, title, description, str(entry.get("done_means") or "")[:500],
            context=context, task_type=said if said in catalog.TASK_TYPES else "debug", made_by="bot",
        )
        number = int(item["number"])
        botstore.append(db, chat_id, "card", None, {"card": "item", "item": number, "title": title, "status": item["status"]})
        botstore.set_status(db, number, "working", {"kind": "bot", "bot": bot_id}, note="派出去了")
        started = botflow.dispatch(config, number, from_bot=bot_id)
        made.append({"number": number, "title": title, "dispatched": started})
    return made


def _watch_round(config: dict[str, Any], stage: Any = None, note: Any = None, force: bool = False) -> dict[str, Any]:
    """一轮巡检：读屏、点会话、切成事项都交给 mcode 的 TUI 去做，面板只收结果。"""
    return mcoderound.run(config, make_items=_make_items, stage=stage, note=note, force=force)


def _housekeeping() -> None:
    """Every half minute: close what was left open, and give a ruling that failed a check back to its judge.

    Nobody has to press anything for a ruling that did not pass the checks to be tried again.
    """
    import botflow
    while True:
        time.sleep(30)
        try:
            config = _config()
            bothost.reap(config)
            botflow.resume_stuck(config)
        except Exception as exc:
            # Said in the log, not swallowed: a thread that fails quietly is a thread that is not there.
            print(f"housekeeping: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def watcher() -> botmonitor.Watcher:
    """面板常驻的那条巡检线程；第一次被用到时才起。"""
    global _WATCHER
    if _WATCHER is None:
        _WATCHER = botmonitor.Watcher(_watch_config, _watch_hand_over, round_fn=_watch_round)
        _WATCHER.start()
    return _WATCHER


def _watcher_status() -> dict[str, Any]:
    """巡检此刻在不在跑、跑到哪一步、下一轮几点，这一轮到现在看了什么想了什么，以及最近几轮跑成什么样。"""
    w = _WATCHER
    next_at = w.next_at if w and w.next_at else 0.0
    return {"running": bool(w and w.running), "started_at": str(w.round_started_at) if w and w.running else "",
            "stage": str(w.stage) if w else "", "model": botmonitor.reader(_watch_config())["model"],
            "next": datetime.fromtimestamp(next_at).strftime("%H:%M") if next_at else "",
            "log": [dict(entry) for entry in w.log] if w else [],
            "history": (list(w.history) if w else []), "last": (w.last if w else {}) or {}}


def monitor_view() -> tuple[dict[str, Any], int]:
    # grant、hand：此刻有没有能点的手、是谁的（面板自己的进程，或它自带的小助手）——有，巡检才点得进会话、提得出被盖住的窗口。只看，不装也不叫。
    # pending：巡检点不进去、只交了预览的会话，等客户端来读全文。
    return {"ok": True, **botmonitor.read(_config()), **botmonitor.hand_state(_config()), "pending": botmonitor.pending(_config()),
            "mcode": mcodetui.state(_config()), **_watcher_status()}, 200


def monitor_save(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """两种写法都收：直接给 groups 列表，或给 {action: add|remove, group: 名字} 动一个名字。"""
    if payload.get("action") in ("add", "remove"):
        return monitor_groups_change(str(payload.get("action")), str(payload.get("group") or "").strip())
    answer, status = botmonitor.save(_config(), payload)
    if answer.get("ok") and "paused" in payload:
        # 暂停或恢复之后，下一轮按新的状态重新排。
        watcher().reschedule()
    return answer, status


def monitor_groups_change(action: str, group: str) -> tuple[dict[str, Any], int]:
    """助手的加群/删群：在现有名单上动一个名字，其余不动。"""
    config = _config()
    groups = list(botmonitor.read(config)["groups"])
    if action == "add":
        if group in groups:
            return {"ok": True, **botmonitor.read(config), "note": "已经在监控了。"}, 200
        groups.append(group)
    elif action == "remove":
        if group not in groups:
            return {"ok": False, "error": "监控名单里没有这个群。"}, 200
        groups = [entry for entry in groups if entry != group]
    else:
        return {"ok": False, "error": "action 只能是 add 或 remove。"}, 200
    return botmonitor.save(config, {"groups": groups})


def monitor_round() -> tuple[dict[str, Any], int]:
    """手动跑一轮巡检，不等下一次定时。主人点了「立即巡检」，这一轮不等他离开键盘。"""
    return watcher().run_now(force=True), 200


def monitor_read(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """客户端替巡检点进会话读到的全文——哪个群、它最新的那条、读到的全文——像巡检自己读到的那样交给采集。"""
    return botmonitor.read_full(_watch_config(), payload if isinstance(payload, dict) else {}, _watch_hand_over), 200


# ---------------------------------------------------------------- a bot's model and name, and a bot made on the page

_BAD_MODEL = "模型 ID 只能用字母、数字和 . - _ : @，最多 120 个字符。"


def providers() -> tuple[dict[str, Any], int]:
    """The providers a bot may answer on: where each one is, the name of the variable that holds its key, and whether it does."""
    if DEMO:
        return {"ok": False, "error": "演示模式只用来查看。"}, 409
    config = _config()
    values = config.get("values") or {}
    listed = []
    for alias, spec in (config.get("triage_providers") or {}).items():
        if isinstance(spec, dict):
            vendor = botmodels.vendor_named(alias)
            listed.append({
                "alias": alias, "name": vendor["name"] if vendor else "", "base_url": str(spec.get("base_url") or ""),
                **botkeys.status(values, spec.get("auth_env")),
            })
    return {"ok": True, "providers": listed}, 200


def _logo_src(vendor: str) -> str:
    """Where the page finds a vendor's mark: the panel serves it, and a snapshot carries it inside its file."""
    if SNAPSHOT:
        return "data:image/svg+xml;base64," + base64.b64encode(botmodels.tile(vendor).encode("utf-8")).decode("ascii")
    return botmodels.LOGO_ROUTE + vendor


def models() -> tuple[dict[str, Any], int]:
    """The vendors and the models there are to choose from, each with whether it can be called from this home.

    The demo shows what there is to choose, and says nothing about this machine's keys.
    """
    shown = botmodels.presets(None if DEMO else _config())
    for vendor in shown:
        vendor["logo"] = _logo_src(vendor["id"])
        if DEMO:
            vendor.update(ready=True, has_key=None, key_name="")
    return {"ok": True, "vendors": shown, "note": botmodels.NOTE}, 200


def model_name(model: str, bot_id: str = "") -> tuple[dict[str, Any], int]:
    """What a bot would be called with this model, and whose mark it would wear. One place decides, and the page asks rather than guessing.

    A shipped bot keeps its shipped name for as long as it runs its shipped model, so the answer depends on who asks.
    """
    model = str(model or "").strip()[:200]
    valid = bool(catalog.MODEL_NAME.fullmatch(model))
    shipped = next((entry for entry in catalog.BOTS if entry["id"] == bot_id), None)
    name = str(shipped["name"]) if shipped is not None and valid and shipped["model"] == model else catalog.model_label(model)
    vendor = botmodels.vendor_of(model) if valid else ""
    return {"ok": True, "valid": valid, "name": name if valid else "", "vendor": vendor, "logo": _logo_src(vendor) if vendor else ""}, 200


def settings_of(bot_id: str) -> tuple[dict[str, Any], int]:
    """What the settings dialog opens on: the bot's model, its provider, its part, the name its owner gave it, and its parameters."""
    config = _config()
    bot = _bot(config, bot_id)
    if bot is None:
        return {"ok": False, "error": "没有这个 bot。"}, 404
    saved = catalog.saved_of(config, bot_id)
    role = str(bot.get("role") or "")
    return {
        "ok": True, "model": str(bot.get("model") or ""), "provider": str(bot.get("provider") or ""), "name": str(saved.get("name") or "").strip()[:80],
        "role": role, "params": dict(bot.get("params") or {}),
        # What this part's parameters are when nobody has said: the 高级 pane's 恢复默认 fills its controls from here.
        "defaults": dict(catalog.DEFAULTS.get(role, {}).get("params") or {}),
        # Who made the model, so that the dialog opens on that vendor's models.
        "vendor": botmodels.vendor_of(bot.get("model")),
    }, 200


def save_settings(bot_id: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Change a bot from the page: the model that answers for it, the provider it answers on, the name it goes by.

    It is written to the bot's own bot.json, so it outlives the panel. Nothing else about the bot moves.
    """
    config = _config()
    if _bot(config, bot_id) is None:
        return {"ok": False, "error": "没有这个 bot。"}, 404
    saved = dict(catalog.saved_of(config, bot_id))
    updates: dict[str, Any] = {}
    if "model" in payload:
        model = str(payload.get("model") or "").strip()
        if not catalog.MODEL_NAME.fullmatch(model):
            return {"ok": False, "error": _BAD_MODEL}, 200
        updates["model"] = model
    if "provider" in payload:
        provider = str(payload.get("provider") or "").strip()
        if provider not in (config.get("triage_providers") or {}):
            return {"ok": False, "error": "没有这个服务商。"}, 200
        updates["provider"] = provider
    if "name" in payload:
        # An empty name is no name: the bot goes back to being called after its model.
        name = str(payload.get("name") or "").strip()[:80]
        if name:
            updates["name"] = name
        else:
            saved.pop("name", None)
    if "params" in payload:
        if not isinstance(payload["params"], dict):
            return {"ok": False, "error": "模型参数必须是一个对象。"}, 200
        updates["params"] = payload["params"]
    if "role" in payload:
        # A bot may change the part it plays, and with it the band it sits in; intake is the entry itself and does not move.
        role = str(payload.get("role") or "").strip()
        if role not in ("locator", "judge", "fixer"):
            return {"ok": False, "error": "角色只能是定位、裁定或修复；采集是流程的入口，不在这里改。"}, 200
        if str((_bot(config, bot_id) or {}).get("role") or "") == "intake":
            return {"ok": False, "error": "采集是流程的入口，不能改成别的角色。"}, 200
        updates["role"] = role
    botkeys.write_json(Path(config["bots_root"]) / bot_id / "bot.json", {**saved, **updates})
    if "model" in updates:
        # A model named in .env would stand over the one chosen here, while the panel runs and after it restarts.
        name = f"HLJ_BOT_{bot_id.upper()}_MODEL"
        botkeys.unset(HOME, name)
        os.environ.pop(name, None)
    config = _config()
    dropped: list[str] = []
    if "role" in updates:
        # A bot that changed parts can leave lines behind that would now run uphill: those are taken out and named,
        # so the flow on file is always one the engine can run.
        shape = botgraph.load(config)
        roles = botgraph.parts(config, shape)
        names = {bot["id"]: str(bot.get("name") or bot["id"]) for bot in catalog.definitions(config)}
        names.update({node["id"]: botview.OUTLET_NAME.get(str(node.get("outlet") or ""), node["id"]) for node in shape["nodes"] if node["id"] not in names})
        keep = [edge for edge in shape["edges"] if botgraph._downhill(str(roles.get(edge["from"]) or ""), str(roles.get(edge["to"]) or ""))]
        fallen = [edge for edge in shape["edges"] if edge not in keep]
        if fallen:
            botgraph.save(config, {"nodes": shape["nodes"], "edges": keep})
            dropped = [f"{names.get(edge['from'], edge['from'])} → {names.get(edge['to'], edge['to'])}" for edge in fallen]
    return {"ok": True, "bot": bothost.public(_bot(config, bot_id) or {}, config), **({"dropped": dropped} if dropped else {})}, 200


def make_bot(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """A bot made on the page: a folder of its own under the home with a bot.json in it, and nothing in the repository."""
    config = _config()
    role = str(payload.get("role") or "")
    model = str(payload.get("model") or "").strip()
    provider = str(payload.get("provider") or "").strip()
    if role not in catalog.ROLES:
        return {"ok": False, "error": "节点只能是采集、定位、裁定或修复。"}, 200
    if not catalog.MODEL_NAME.fullmatch(model):
        return {"ok": False, "error": _BAD_MODEL}, 200
    if provider not in (config.get("triage_providers") or {}):
        return {"ok": False, "error": "没有这个服务商。"}, 200
    taken = {bot["id"] for bot in catalog.definitions(config)} | {node["id"] for node in botgraph.load(config)["nodes"]}
    # The id is read off the model's name, within the letters and digits an id may have; a taken one gets a number.
    stem = re.sub(r"[^a-z0-9]", "", catalog.model_label(model).lower())[:16]
    # The names of the ways out are taken: a bot may not be called one of them.
    if not catalog.BOT_ID.fullmatch(stem) or stem in botgraph.OUTLETS:
        stem = (role[0] + stem)[:16]
    bot_id, serial = stem, 1
    while bot_id in taken:
        serial += 1
        bot_id = f"{stem[:14]}{serial}"
    params = payload.get("params")
    definition: dict[str, Any] = {"role": role, "model": model, "provider": provider, "params": params if isinstance(params, dict) else dict(catalog.DEFAULTS[role]["params"])}
    name = str(payload.get("name") or "").strip()[:80]
    if name:
        definition["name"] = name
    purpose = str(payload.get("purpose") or "").strip()[:200]
    if purpose:
        definition["purpose"] = purpose
    botkeys.write_json(Path(config["bots_root"]) / bot_id / "bot.json", definition)
    # It stands on the flow from the start, joined to nobody: the owner draws the lines from there.
    shape = botgraph.load(config)
    _kept, problems = botgraph.save(config, {"nodes": [*shape["nodes"], {"id": bot_id, "x": None, "y": None}], "edges": shape["edges"]})
    # Its own chat is there before anything is ever said in it, as every other bot's is.
    bothost.ensure(config)
    bot = _bot(_config(), bot_id)
    if bot is None:
        return {"ok": False, "error": "没能建上这个 bot。"}, 500
    answer: dict[str, Any] = {"ok": True, "id": bot_id, "bot": bothost.public(bot, _config()), "placed": not problems}
    if problems:
        answer["warning"] = f"建好了，但没能放到流程图上：{problems[0]}"
    return answer, 200


# ---------------------------------------------------------------- the flow

def _card(bot: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """What the page needs to draw a bot as a card: how it looks, and whether it can work."""
    shown = bothost.public(bot, None if DEMO else config)
    return {
        "id": bot["id"], "name": bot["name"], "role": bot["role"], "model": bot["model"], "provider": bot["provider"],
        "color": bot.get("color") or "", "avatar": bot.get("avatar") or "", "avatar_src": _avatar_src(bot), "types": list(bot.get("types") or []),
        "has_key": None if DEMO else bool(shown["has_key"]), "key_name": "" if DEMO else str(shown.get("key_name") or ""),
    }


def _ready_ways(config: dict[str, Any]) -> dict[str, tuple[Any, str, tuple[str, ...]]]:
    """What each kind of way out still needs of this machine: the name of a variable, never what is in it.

    The demo says nothing about this machine, so there each is left open.
    """
    values = None if DEMO else (config.get("values") or {})
    envs = botgraph.WEBHOOK_ENVS
    return {
        "webhook": (any(str(values.get(env) or "").strip() for env in envs) if values is not None else None, "群机器人地址（" + envs[0] + "）", envs),
        "gitlab": (bool(values and str(values.get(botgitlab.TOKEN_ENV) or "").strip()) if values is not None else None, botgitlab.TOKEN_ENV, (botgitlab.TOKEN_ENV,)),
        # A file on this machine needs nothing but the item's own folder.
        "spec": (None if DEMO else True, "事项目录下的 spec.md", ()),
    }


def _outlet_card(node: dict[str, Any], way: str, ready: dict[str, tuple[Any, str, tuple[str, ...]]]) -> dict[str, Any]:
    """One way-out node on the flow, as its card is drawn: which way it is, what it takes, and whether it is ready.

    Two nodes of the same way differ in what they take and, for a message to a group, in which robot's address they use.
    """
    settings = node.get("settings") or {}
    configured, detail, envs = ready[way]
    if way == "webhook" and str(settings.get("env") or "") in botgraph.WEBHOOK_ENVS:
        detail = "群机器人地址（" + str(settings["env"]) + "）"
    return {"id": node["id"], "way": way, "name": botview.OUTLET_NAME[way], "types": list(node.get("types") or botgraph.OUTLET_TYPES[way]), "configured": configured, "detail": detail,
            # A variable the shell already holds would stand over the file after a restart; the dialog says so.
            "from_shell": None if configured is None else any(env in launcher.SHELL_ENV for env in envs)}


def _outlets(config: dict[str, Any]) -> list[dict[str, Any]]:
    """The way-out nodes the flow carries now, each as its card is drawn. A flow may carry any number of each kind."""
    ready = _ready_ways(config)
    return [_outlet_card(node, botgraph.way_of(node), ready) for node in botgraph.load(config)["nodes"] if botgraph.way_of(node)]


def _way_kinds(config: dict[str, Any]) -> list[dict[str, Any]]:
    """The kinds of way out there are, for the dialog that puts another one on the flow."""
    ready = _ready_ways(config)
    return [{"way": way, "name": botview.OUTLET_NAME[way], "types": list(botgraph.OUTLET_TYPES[way]), "configured": ready[way][0], "detail": ready[way][1]} for way in botgraph.WAY_NAMES]


def workflow_view() -> tuple[dict[str, Any], int]:
    """The flow as it is drawn, every bot that is not on it yet, the providers a new one may answer on, and the ways out."""
    config = _config()
    shape = botgraph.public(config)
    on_flow = {node["id"] for node in shape["nodes"]}
    return {
        "ok": True, **shape,
        "library": [_card(bot, config) for bot in bothost.library(config) if bot["id"] not in on_flow],
        "providers": [] if DEMO else (providers()[0].get("providers") or []),
        "outlets": _outlets(config),
        "waykinds": _way_kinds(config),
    }, 200


def save_workflow(payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Keep the flow as the owner drew it. What is wrong with it comes back in words, and nothing is kept then."""
    kept, problems = botgraph.save(_config(), payload)
    if problems:
        return {"ok": False, "error": problems[0], "problems": problems}, 200
    # A bot newly put on the flow gets its folder and its own chat, as every other bot has.
    bothost.ensure(_config())
    return workflow_view()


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
            if path == "/api/assist":
                _json(self, *assist_view())
                return
            if path == "/api/assist/history":
                _json(self, *assist_history())
                return
            if path == "/api/gitlab/account":
                _json(self, *gitlab_account_view())
            if path == "/api/gitlab/dirs":
                asked = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                _json(self, *gitlab_dirs_view((asked.get("path") or [""])[0]))
                return
            if path == "/api/gitlab/pull":
                _json(self, *gitlab_pull_view())
                return
            if path == "/api/monitor":
                _json(self, *monitor_view())
                return
            if path == "/api/health":
                _json(self, {"ok": True, "source": "demo" if DEMO else "live", "home": None if DEMO else str(HOME), "port": PORT})
                return
            if path == "/api/providers":
                _json(self, *providers())
                return
            if path == "/api/model-name":
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                _json(self, *model_name((query.get("model") or [""])[0], (query.get("bot") or [""])[0]))
                return
            if path == "/api/workflow":
                _json(self, *workflow_view())
                return
            if path == "/api/models":
                _json(self, *models())
                return
            if len(parts) == 3 and parts[:2] == ["api", "logos"]:
                picture = botmodels.tile(parts[2])
                if not picture:
                    _json(self, {"error": "没有这个厂商的图标。"}, 404)
                    return
                _bytes(self, picture.encode("utf-8"), "image/svg+xml", {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
                return
            if len(parts) == 4 and parts[:2] == ["api", "bots"] and parts[3] == "dialogue":
                found = bot_dialogue(parts[2])
                _json(self, found if found else {"error": "没有这个 bot。"}, 200 if found else 404)
                return
            if len(parts) == 4 and parts[:2] == ["api", "bots"] and parts[3] == "key":
                _json(self, *key_status(parts[2]))
                return
            if len(parts) == 4 and parts[:2] == ["api", "bots"] and parts[3] == "settings":
                _json(self, *settings_of(parts[2]))
                return
            if len(parts) == 4 and parts[:2] == ["api", "bots"] and parts[3] == "soul":
                _json(self, *soul_of(parts[2]))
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
                team = {bot["id"]: bot for bot in bothost.library(_config())}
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
            if path == "/api/assist":
                _json(self, *assist_run(payload))
                return
            if path == "/api/assist/clear":
                _json(self, *assist_clear())
                return
            if path == "/api/gitlab/account":
                _json(self, *gitlab_account_save(payload))
                return
            if path == "/api/gitlab/pull":
                _json(self, *gitlab_pull_start())
                return
            if path == "/api/assist/settings":
                _json(self, *assist_settings(payload))
                return
            if path == "/api/monitor":
                _json(self, *monitor_save(payload))
                return
            if path == "/api/monitor/round":
                _json(self, *monitor_round())
                return
            if path == "/api/monitor/read":
                _json(self, *monitor_read(payload))
                return
            if len(parts) == 4 and parts[:2] == ["api", "bots"] and parts[3] == "key":
                _json(self, *save_key(parts[2], payload))
                return
            if len(parts) == 5 and parts[:2] == ["api", "bots"] and parts[3:] == ["key", "check"]:
                _json(self, *check_key(parts[2], payload))
                return
            if len(parts) == 4 and parts[:2] == ["api", "bots"] and parts[3] == "settings":
                _json(self, *save_settings(parts[2], payload))
                return
            if len(parts) == 4 and parts[:2] == ["api", "bots"] and parts[3] == "soul":
                _json(self, *save_soul(parts[2], payload))
                return
            if len(parts) == 4 and parts[:2] == ["api", "outlets"] and parts[3] == "key":
                _json(self, *save_outlet_key(parts[2], payload))
                return
            if len(parts) == 5 and parts[:2] == ["api", "outlets"] and parts[3:] == ["key", "check"]:
                _json(self, *check_outlet_key(parts[2], payload))
                return
            if path == "/api/bots":
                _json(self, *make_bot(payload))
                return
            if path == "/api/workflow":
                _json(self, *save_workflow(payload))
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
                elif action == "type":
                    answer, status = set_type(number, payload)
                else:
                    answer, status = {"ok": False, "error": "没有这个操作。"}, 404
                _json(self, answer, status)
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
    answers: dict[str, object] = {"/api/state": state(), "/api/workflow": workflow_view()[0], "/api/models": models()[0]}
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
    if not DEMO:
        # 面板常驻的巡检线程：按 monitor.json 的节奏盯配置好的群。
        watcher()
        # And a thread of its own: what was left open is closed, and a ruling that failed a check is given back.
        threading.Thread(target=_housekeeping, name="hlj-housekeeping", daemon=True).start()
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        raise SystemExit(f"cannot listen on http://{HOST}:{PORT}: {exc}. Set HLJ_PANEL_PORT to a free port.")
    print(f"HLJ panel listening on http://{HOST}:{PORT} ({'demo' if DEMO else str(HOME)})", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
