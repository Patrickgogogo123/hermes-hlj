#!/usr/bin/env python3
"""The watch on the feedback groups: which groups are watched, and one round of watching them.

The watch lives with the panel, not with this conversation: a thread on the
panel takes a screenshot of the screen, hands it to the intake bot's own model
to read the chat list, and every group whose newest message is newer than what
the last round saw becomes an item, made the same way the intake makes them.

Clicking into a group needs the operating system's accessibility grant, which
is a human's to give; until then this reads only what the chat list shows in
its preview — enough to notice that something new was said, not enough to
read a screenshot inside a group. The state of what was last seen is kept in
the home as monitor-state.json, one entry per group.
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import tempfile
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable, Mapping

import botkeys
import botmodel

FILE = "monitor.json"
STATE_FILE = "monitor-state.json"
# 出厂就盯这两个群；页面上随时可以加、可以删。
DEFAULT_GROUPS = ("新云犀-使用反馈群", "门店新系统-反馈群")
# 巡检的节奏，分钟；页面上可改。
DEFAULT_INTERVAL = 20
# 一张截图给模型的开销不小，也挤占它的上下文：比这小的截图原样给，比这大的跳过。
MAX_SHOT_BYTES = 5 * 1024 * 1024
GROUP_NAME = re.compile(r"^.{1,60}$")

_locked = threading.Lock()


def path(config: Mapping[str, Any]) -> Path:
    return Path(config["data_dir"]) / FILE


def state_path(config: Mapping[str, Any]) -> Path:
    return Path(config["data_dir"]) / STATE_FILE


def read(config: Mapping[str, Any]) -> dict[str, Any]:
    """The watch as it is configured: the groups, and the rhythm in minutes.

    没有配置文件时是出厂的两个群；配置文件里列了什么就盯什么——空名单是「不监控」，
    不是回落到出厂。
    """
    doc = botkeys.read_json(path(config))
    if not isinstance(doc, dict) or "groups" not in doc:
        return {"groups": list(DEFAULT_GROUPS), "defaulted": True, "interval": DEFAULT_INTERVAL}
    raw = doc.get("groups")
    groups = [str(entry).strip() for entry in raw if str(entry).strip()] if isinstance(raw, list) else []
    seen: list[str] = []
    for group in groups:
        if GROUP_NAME.fullmatch(group) and group not in seen:
            seen.append(group)
    interval = doc.get("interval")
    minutes = int(interval) if isinstance(interval, int) and not isinstance(interval, bool) and 1 <= interval <= 720 else DEFAULT_INTERVAL
    return {"groups": seen, "defaulted": False, "interval": minutes}


def save(config: Mapping[str, Any], payload: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
    """Keep the watch as the owner set it: the groups, and optionally the rhythm."""
    raw = payload.get("groups")
    if not isinstance(raw, list):
        return {"ok": False, "error": "groups 要是一个列表。"}, 200
    seen: list[str] = []
    for entry in raw:
        group = str(entry).strip()
        if not GROUP_NAME.fullmatch(group):
            return {"ok": False, "error": f"群名「{group[:30]}」不对：1 到 60 个字符。"}, 200
        if group not in seen:
            seen.append(group)
    interval = payload.get("interval")
    minutes = int(interval) if isinstance(interval, int) and not isinstance(interval, bool) and 1 <= interval <= 720 else None
    doc: dict[str, Any] = {"groups": seen}
    if minutes is not None:
        doc["interval"] = minutes
    try:
        botkeys.write_json(path(config), doc)
    except OSError:
        return {"ok": False, "error": "没能写进配置文件。"}, 500
    return {"ok": True, **read(config)}, 200


# ---------------------------------------------------------------- one round of watching

def _screenshot() -> bytes | None:
    """The screen as it stands now, without a shutter sound. None when the capture failed."""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        target = Path(handle.name)
    try:
        done = subprocess.run(["screencapture", "-x", str(target)], capture_output=True, timeout=30)
        if done.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            return None
        data = target.read_bytes()
        return data if len(data) <= MAX_SHOT_BYTES else None
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        with suppress(OSError):
            target.unlink()


def _seen(config: Mapping[str, Any]) -> dict[str, Any]:
    doc = botkeys.read_json(state_path(config))
    return doc.get("groups", {}) if isinstance(doc, dict) and isinstance(doc.get("groups"), dict) else {}


def _keep(config: Mapping[str, Any], seen: Mapping[str, Any]) -> None:
    try:
        botkeys.write_json(state_path(config), {"groups": dict(seen)})
    except OSError:
        pass


def _vision_read(config: Mapping[str, Any], shot: bytes, groups: list[str]) -> dict[str, Any]:
    """Ask the intake's model what the chat list says: per watched group, its newest message."""
    provider_spec = (config.get("triage_providers") or {}).get("zhipu")
    if not isinstance(provider_spec, dict):
        return {"ok": False, "error": "没有配置智谱的服务商。"}
    ask = (
        "这是这台电脑屏幕的截图。里面应该有一个企业微信的聊天列表窗口。"
        "请只看聊天列表，对下面每一个群，从列表里抄出它最新一条消息的发送者和内容（照抄，不要概括；"
        "图片消息写「[图片]」；列表里没有这个群就写 null）。\n"
        "群：\n" + "\n".join("- " + group for group in groups) + "\n"
        '只回一个 JSON 对象，形如 {"群名": {"who": "发送者", "text": "内容"} or null}，不要别的字。'
    )
    message = {
        "role": "user",
        "content": [
            {"type": "text", "text": ask},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(shot).decode("ascii")}},
        ],
    }
    probe = {"id": "monitor", "name": "monitor", "provider": "zhipu", "model": "glm-5.3-flash", "params": {}}
    answer = botmodel.complete(config, probe, [message], timeout=120)
    text = str(answer.get("content") or "").strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {"ok": False, "error": "模型没有按约定回 JSON。"}
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {"ok": False, "error": "模型回的 JSON 读不懂。"}
    return {"ok": True, "read": value if isinstance(value, dict) else {}}


def sweep_round(config: Mapping[str, Any], make_item: Callable[..., Any] | None = None,
                screenshot: Callable[[], bytes | None] | None = None,
                vision: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """One round: look, diff against what was last seen, and make items out of what is new.

    `make_item` is how an item is born (the store's create_item, wrapped by the caller);
    without it the round only reports. Whatever happens, the state file keeps the newest
    message per group, so a round that failed midway does not read the same thing twice.
    """
    with _locked:
        watch = read(config)
        groups = watch["groups"]
        if not groups:
            return {"ok": True, "groups": [], "new": [], "note": "没有配置要监控的群。"}
        grab = screenshot or _screenshot
        shot = grab()
        if not shot:
            return {"ok": False, "error": "截屏没有成功。"}
        seen = _seen(config)
        answer = (vision or _vision_read)(config, shot, groups)
        if not answer.get("ok"):
            return {"ok": False, "error": str(answer.get("error"))}
        found: dict[str, dict[str, str]] = {}
        for group in groups:
            entry = (answer.get("read") or {}).get(group)
            if isinstance(entry, dict) and str(entry.get("text") or "").strip():
                found[group] = {"who": str(entry.get("who") or "").strip(), "text": str(entry.get("text") or "").strip()}
        fresh: list[dict[str, str]] = []
        for group, now in found.items():
            before = seen.get(group) or {}
            if now.get("text") and now.get("text") != str(before.get("text") or ""):
                fresh.append({"group": group, "who": now.get("who") or "", "text": now["text"]})
        made: list[int] = []
        if make_item is not None:
            for entry in fresh:
                label = (entry["who"] + "：" if entry["who"] else "") + entry["text"][:60]
                number = make_item(entry["group"], label, entry)
                if number:
                    made.append(int(number))
        for group, now in found.items():
            seen[group] = {"who": now.get("who") or "", "text": now["text"]}
        _keep(config, seen)
        return {"ok": True, "groups": groups, "read": found, "new": fresh, "made": made}


# ---------------------------------------------------------------- the thread that lives with the panel

class Watcher:
    """A quiet thread on the panel: every so often, one round of watching."""

    def __init__(self, config_loader: Callable[[], dict[str, Any]], make_item: Callable[..., Any]):
        self._config_loader = config_loader
        self._make_item = make_item
        self._timer: threading.Timer | None = None
        self._stop = threading.Event()
        self.last: dict[str, Any] = {}

    def start(self) -> None:
        self._stop.clear()
        self._schedule()

    def stop(self) -> None:
        self._stop.set()
        if self._timer is not None:
            self._timer.cancel()

    def _schedule(self) -> None:
        try:
            minutes = read(self._config_loader())["interval"]
        except (OSError, KeyError, ValueError):
            minutes = DEFAULT_INTERVAL
        self._timer = threading.Timer(minutes * 60, self._run)
        self._timer.daemon = True
        self._timer.start()

    def _run(self) -> None:
        if self._stop.is_set():
            return
        try:
            self.last = sweep_round(self._config_loader(), make_item=self._make_item)
        except Exception:  # noqa: BLE001 - a round that fails must not take the panel down
            self.last = {"ok": False, "error": "巡检一轮出了错。"}
        self._schedule()
