#!/usr/bin/env python3
"""The watch on the feedback groups: which groups are watched, and one round of watching them.

The watch lives with the panel, not with this conversation: a thread on the
panel captures the window the chat list is in — the cloud computer's window,
by its number, so it does not matter what stands in front of it on the
screen — hands the picture to the intake bot's own model to read the chat
list, and every group whose newest message is newer than what the last round
saw is said to the intake bot, as the owner would say it, so that it becomes
an item the way any word to the intake does.

The picture is looked at and let go. What stays of a round is a few lines:
the stages it went through, what it read off the screen and — as it read —
what the model was thinking. They are kept in memory for the page to show
while the round is still going.

The preview in the list is one line, and a message with pictures in it is no
more than "[图片]" there. So a conversation with news is clicked into and read
in full, its pictures opened, and left again for the list — by the panel's own
hand: the little app it brings, "HLJ Computer Use" (see cuahelper), holding
the owner's grant of the accessibility interface, which is a human's to give —
or the panel's own process, where it was given that itself — and never while
the owner is at the keyboard. Without it this reads only the preview: enough
to notice that something new was said, not enough to read a screenshot inside
a group. The state of what was last seen is kept in the home as
monitor-state.json, one entry per group.

A window covered whole by other windows stands still: the player only draws
what can be seen, and a capture of it is the last frame it drew. So before a
round reads a picture it makes sure the window is not covered whole — bringing
it out from under the others if the owner is away from the keyboard — and a
picture exactly like the one the round before read is not taken for now.

The rhythm is by band of the week: often in working hours, slower at night
and at the weekend, never nowhere.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
import traceback
import unicodedata
from datetime import datetime
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable, Mapping

import botkeys
import botmodel
import cuahelper

FILE = "monitor.json"
# 最近几轮的结果留在内存里给页面看；只留最近 ROUNDS_KEPT 轮
ROUNDS_KEPT = 10
STATE_FILE = "monitor-state.json"
# 一轮的过程逐条记给页面看：模型的一段思考或回答再长，也只记这么多字
LOG_CHARS = 20000
# 哪里都没有接上采集 bot 时读屏幕的模型；接上了读的就是采集 bot 自己的，见 reader()。页面的终端上写着它的名字
READER = {"id": "monitor", "name": "monitor", "provider": "zhipu", "model": "glm-5.3-flash", "params": {}}
# 读图用的厂商没配置时怎么说它
_SAID = {"zhipu": "智谱", "dashscope": "通义千问", "minimax": "MiniMax", "moonshot": "Kimi", "deepseek": "DeepSeek",
         "openai": "OpenAI", "anthropic": "Claude", "google": "Gemini", "xai": "Grok"}
# 聊天列表在哪个应用的窗口里：出厂是云电脑的显示窗口。整屏截图里它常被别的窗口挡住，
# 按窗口编号截就不怕挡；但被盖得严严实实时播放器不再出画面，所以截之前先看它有没有被盖严。
# 配置文件里可以换一个应用名。
DEFAULT_APP = "云电脑"
# 比这还小的窗口不可能是聊天列表：菜单栏的条、没打开的面板。
LEAST_WINDOW = 200
# 出厂就盯这两个群；页面上随时可以加、可以删。
DEFAULT_GROUPS = ("新云犀-使用反馈群", "门店新系统-反馈群")
# 巡检的节奏，分钟；没有落到任何时间带时用它。
DEFAULT_INTERVAL = 20
# 巡检的节奏按时间带分：工作时间看得勤，刚下班慢一些，夜里和周末更慢，但没有一刻是不看的。
# 巡检只读每个群最新的一条，间隔越长中间的消息越容易漏看，所以夜里最多也只放到一小时。
DEFAULT_SCHEDULE = (
    {"name": "工作时间", "days": "weekday", "from": "09:00", "to": "19:00", "every": 20},
    {"name": "下班后", "days": "weekday", "from": "19:00", "to": "23:00", "every": 30},
    {"name": "夜里", "days": "weekday", "from": "23:00", "to": "09:00", "every": 60},
    {"name": "周末", "days": "weekend", "every": 60},
)
DAY_WORDS = {"weekday": (1, 2, 3, 4, 5), "weekend": (6, 7), "everyday": (1, 2, 3, 4, 5, 6, 7)}
DAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
# 测试环境把节奏整个换成这个：每几分钟一轮。写在这个环境变量里，配置文件不用动。
TEST_INTERVAL = "HLJ_MONITOR_INTERVAL"
# 没跑完的一轮隔这么久再试，不等下一个节奏点：挡住的原因一消失，很快就补上。
RETRY_MINUTES = 5
# 主人这么久没碰键盘鼠标，才算离开了电脑，巡检才去把云电脑的窗口提到前面。
RAISE_IDLE = 60
# 提到前面以后，最多等这么久看画面动起来。
RAISE_WAIT = 8
RAISE_POLL = 0.6
# 两轮的截图隔了至少这么久还一模一样，就是画面停着：云手机状态栏上的时间至少走过了一分钟。
SHOT_LEAST = 90
# 主人给控制权限的地方；旧一点的系统上，这一页叫「辅助功能」。
WHERE_GRANT = "系统设置 → 隐私与安全 → 设备控制和数据访问"
BUSY = "「{app}」的窗口被完全挡住了，画面停在最后一帧；主人正在用电脑，没有去动它，这一轮不读。"
COVERED = ("「{app}」的窗口被完全挡住了，画面停在最后一帧，这一轮不读。"
           f"在「{WHERE_GRANT}」里把「{cuahelper.APP}」或启动面板的那个应用打开，巡检就能自己把它提出来；也可以别把这个窗口盖严。")
STILL = "「{app}」的窗口提到了前面，画面还是没有动，这一轮不读。"
# 锁屏层压在所有窗口上面：被挡住的窗口提不出来，这和授权无关，等主人回来解锁。
LOCKED_COVERED = "「{app}」的窗口被挡住了，屏幕又锁着，巡检提不出它，这一轮不读；等主人回来解锁。"
# 一张截图给模型的开销不小，也挤占它的上下文：比这小的截图原样给，比这大的跳过。
MAX_SHOT_BYTES = 5 * 1024 * 1024
GROUP_NAME = re.compile(r"^.{1,60}$")

_locked = threading.Lock()


def path(config: Mapping[str, Any]) -> Path:
    return Path(config["data_dir"]) / FILE


def state_path(config: Mapping[str, Any]) -> Path:
    return Path(config["data_dir"]) / STATE_FILE


def _now() -> str:
    return datetime.now().astimezone().strftime("%H:%M:%S")


def _screen(data: bytes, app: str) -> str:
    """The captured window as a line says it: whose window it is, and how big, when its header says."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        return f"截到「{app}」的窗口 {width}×{height}"
    return f"截到「{app}」的窗口（看不出大小）"


def _said(group: str, entry: Mapping[str, Any]) -> str:
    """One message as a line says it: the group, then who spoke, then what was said."""
    who = str(entry.get("who") or "")
    return group + "：" + (who + "：" if who else "") + str(entry.get("text") or "")


# 读出来长得像的字：一轮读成这样、下一轮读成那样，单号还是那个单号
_ALIKE = str.maketrans({"I": "l", "O": "0"})
_CUT = "..."
# 附件的记号，如「[图片]」「[文档]」：列表的预览一张图写一个，点进去读到的是消息本身
_MARK = re.compile(r"\[([^\[\]]{0,12})\]")


def _plain(text: Any) -> str:
    """A reading as what it says: its letters and digits in any script, lowercased, look-alikes folded — and the dots kept,
    as the mark of a preview the model cut short. Nothing of how it was set down is kept: not spaces, not punctuation,
    not brackets; nor a message's attachment marks, where words remain — the list's preview writes one for every
    picture, and a reading inside the conversation says it another way (seen on the real cloud computer, where a
    conversation already read in full was taken for news a second time). Where the marks are all a message says,
    they are what is compared, each kind once."""
    text = unicodedata.normalize("NFKC", str(text or "")).translate(_ALIKE).lower()
    said = "".join(char for char in _MARK.sub("", text) if char.isalnum() or char == ".")
    if said.strip("."):
        return said
    return "".join(char for char in "".join(dict.fromkeys(name.strip() for name in _MARK.findall(text))) if char.isalnum())


def _same(first: str, second: str) -> bool:
    """Whether two readings are of one message.

    What the model copies off the screen wobbles from round to round in the
    way it is set down: a space after a comma, a comma wide in one reading and
    narrow in the next, a bracket one reading puts in and the next leaves out,
    a lowercase l read as a capital I in an order number — and the model that
    reads is not always the same one. All that is let go of. A word or a digit
    read differently is still read as something new being said — "it works
    now" and "it does not work now" are one character apart, and missing that
    costs more than reading one message twice.

    A preview the list cuts short is marked as cut by the model, and not the
    same way each round: a single dot-character one round and three dots the
    next, now here and now a few characters further on (seen on the real cloud
    computer, where one message was handed over a second time for it). A
    reading that is cut says nothing of what stands after the cut, so the
    shorter of two is held against the start of the longer. One read whole
    is held against the whole of the other, as before.
    """
    one, two = sorted((_plain(first), _plain(second)), key=len)
    if not one:
        return False
    cut = one.endswith(_CUT)
    one, two = one.replace(".", ""), two.replace(".", "")
    return bool(one) and two.startswith(one) and (cut or one == two)


def _clock(value: Any) -> int | None:
    """"09:00" as minutes into the day; None for anything else."""
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip()) if isinstance(value, str) else None
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    return hour * 60 + minute if hour <= 24 and minute < 60 else None


def _days_text(days: Any) -> str:
    if days == [1, 2, 3, 4, 5]:
        return "周一到周五"
    if days == [6, 7]:
        return "周六、周日"
    if days == list(range(1, 8)):
        return "每天"
    return "、".join(DAY_NAMES[day - 1] for day in days)


def _band(raw: Any) -> dict[str, Any] | None:
    """One band of the rhythm as it is kept — which days, from when until when, every how many minutes — or None when it is not one.

    `days` is "weekday", "weekend", "everyday" or a list of ISO weekdays (1 is Monday);
    `from` and `to` are "HH:MM", both given or neither, and a band may run past midnight.
    """
    if not isinstance(raw, dict):
        return None
    days = raw.get("days", "everyday")
    days = DAY_WORDS.get(days) if isinstance(days, str) else days
    if not isinstance(days, (list, tuple)) or not days or any(not isinstance(day, int) or isinstance(day, bool) or day not in range(1, 8) for day in days):
        return None
    start, end = (_clock(raw.get(key)) for key in ("from", "to"))  # None when the band has no hours, or when they cannot be read
    if (raw.get("from") is not None and start is None) or (raw.get("to") is not None and end is None):
        return None
    if (start is None) != (end is None) or (start is not None and start == end):
        return None
    every = raw.get("every")
    if not (isinstance(every, int) and not isinstance(every, bool) and 1 <= every <= 720):
        return None
    return {"name": str(raw.get("name") or "")[:20], "days": sorted({int(day) for day in days}), "from": start, "to": end, "every": every}


def _clock_text(minutes: int) -> str:
    return "%02d:%02d" % divmod(minutes, 60)


def _bands(raw: Any) -> list[dict[str, Any]] | None:
    """The bands out of a list as they are written in the configuration; None when any of them is not a band."""
    bands = [_band(entry) for entry in raw] if isinstance(raw, list) and raw else None
    return None if bands is None or any(band is None for band in bands) else bands  # type: ignore[return-value]


def _schedule(raw: Any) -> list[dict[str, Any]]:
    """The bands as the page shows them; the factory's when the configuration has none that can be read."""
    bands = _bands(raw)
    if bands is None:
        bands = [_band(entry) for entry in DEFAULT_SCHEDULE]
    return [{"name": band["name"], "days": _days_text(band["days"]), "on": band["days"], "from": band["from"], "to": band["to"], "every": band["every"]}
            for band in bands if band is not None]


def rhythm(schedule: list[dict[str, Any]], now: datetime | None = None) -> tuple[int, str]:
    """How many minutes until the next round by the band of the moment, and that band's name; no minutes and no name when no band has the moment."""
    now = now or datetime.now().astimezone()
    day, minute = now.isoweekday(), now.hour * 60 + now.minute
    for band in schedule:
        if day not in band["on"]:
            continue
        start, end = band["from"], band["to"]
        if start is not None and not (start <= minute < end if start < end else minute >= start or minute < end):
            continue
        return int(band["every"]), str(band["name"])
    return 0, ""


def read(config: Mapping[str, Any]) -> dict[str, Any]:
    """The watch as it is configured: the groups, the rhythm by band of the week and the one of this moment, and the app whose window is read.

    没有配置文件时是出厂的两个群和出厂的节奏；配置文件里列了什么就盯什么——空名单是「不监控」，
    不是回落到出厂。测试环境用环境变量把整个节奏换成固定几分钟。
    """
    doc = botkeys.read_json(path(config))
    if not isinstance(doc, dict) or "groups" not in doc:
        doc = {}
        groups, defaulted = list(DEFAULT_GROUPS), True
    else:
        groups, defaulted = _groups(doc), False
    schedule = _schedule(doc.get("schedule"))
    interval = doc.get("interval")
    interval = int(interval) if isinstance(interval, int) and not isinstance(interval, bool) and 1 <= interval <= 720 else DEFAULT_INTERVAL
    every, name = rhythm(schedule)
    override = os.environ.get(TEST_INTERVAL, "")
    if override.strip().isdigit() and 1 <= int(override) <= 720:
        pace = {"every": int(override), "rule": "测试环境"}
    else:
        pace = {"every": every or interval, "rule": name}
    app = doc.get("app")
    # 有新消息的会话点进去读全文：出厂就开着，配置里明写 false 才关。
    # 暂停：定时的那几轮不跑了；主人手动点的那一轮照跑。
    return {"groups": groups, "defaulted": defaulted, "interval": interval, "app": app if isinstance(app, str) and app.strip() else DEFAULT_APP,
            "schedule": schedule, "rhythm": pace, "deep": doc.get("deep") is not False, "paused": doc.get("paused") is True}


def _groups(doc: Mapping[str, Any]) -> list[str]:
    raw = doc.get("groups")
    groups = [str(entry).strip() for entry in raw if str(entry).strip()] if isinstance(raw, list) else []
    seen: list[str] = []
    for group in groups:
        if GROUP_NAME.fullmatch(group) and group not in seen:
            seen.append(group)
    return seen


def save(config: Mapping[str, Any], payload: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
    """Keep the watch as the owner set it: the groups, and optionally the rhythm, its bands, the app whose window is read and whether
    conversations are clicked into. What the payload does not name stays as it was."""
    kept = botkeys.read_json(path(config))
    kept = kept if isinstance(kept, dict) else {}
    if "groups" not in payload:
        seen = _groups(kept) if "groups" in kept else list(DEFAULT_GROUPS)
    elif isinstance(payload["groups"], list):
        seen: list[str] = []
        for entry in payload["groups"]:
            group = str(entry).strip()
            if not GROUP_NAME.fullmatch(group):
                return {"ok": False, "error": f"群名「{group[:30]}」不对：1 到 60 个字符。"}, 200
            if group not in seen:
                seen.append(group)
    else:
        return {"ok": False, "error": "groups 要是一个列表。"}, 200
    interval = payload.get("interval")
    minutes = int(interval) if isinstance(interval, int) and not isinstance(interval, bool) and 1 <= interval <= 720 else None
    doc: dict[str, Any] = {"groups": seen}
    if minutes is not None:
        doc["interval"] = minutes
    # 已配置的应用名和时间带跟着留下来：页面上只动群和节奏，不会把它们冲掉。
    app = payload.get("app", kept.get("app"))
    if isinstance(app, str) and app.strip():
        doc["app"] = app.strip()
    if "deep" in payload or "deep" in kept:
        doc["deep"] = payload["deep"] is not False if "deep" in payload else kept["deep"] is not False
    if "paused" in payload or "paused" in kept:
        doc["paused"] = payload["paused"] is True if "paused" in payload else kept["paused"] is True
    bands = _bands(payload["schedule"]) if "schedule" in payload else _bands(kept.get("schedule"))
    if "schedule" in payload and bands is None:
        return {"ok": False, "error": "schedule 要是一个时间带的列表：每个带 days（weekday、weekend、everyday 或周几的数字）、可选的 from 和 to（HH:MM）、every（分钟）。"}, 200
    if bands:
        doc["schedule"] = [_band_text(band) for band in bands]
    try:
        botkeys.write_json(path(config), doc)
    except OSError:
        return {"ok": False, "error": "没能写进配置文件。"}, 500
    return {"ok": True, **read(config)}, 200


def _band_text(band: Mapping[str, Any]) -> dict[str, Any]:
    """A band as it is written in the configuration file."""
    kept = {key: value for key, value in band.items() if key not in ("from", "to")}
    if band["from"] is not None:
        kept.update({"from": _clock_text(band["from"]), "to": _clock_text(band["to"])})
    return kept


# ---------------------------------------------------------------- one round of watching

def _pick(rows: list[Any], app: str) -> list[dict[str, Any]]:
    """Out of every window the system lists, the ones of `app` that could be the chat list, biggest first.

    The menu bar's strip, a panel that is not open and a window of nothing by
    nothing are left out; so is every other application's window.
    """
    found: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or str(row.get("kCGWindowOwnerName") or "") != app:
            continue
        bounds = row.get("kCGWindowBounds") if isinstance(row.get("kCGWindowBounds"), dict) else {}
        width, height = float(bounds.get("Width") or 0), float(bounds.get("Height") or 0)
        name = str(row.get("kCGWindowName") or "").strip()
        onscreen = bool(row.get("kCGWindowIsOnscreen"))
        if width < LEAST_WINDOW or height < LEAST_WINDOW or not (name or onscreen):
            continue
        found.append({"number": int(row.get("kCGWindowNumber") or 0), "name": name, "onscreen": onscreen,
                      "size": [int(width), int(height)]})
    return sorted(found, key=lambda window: window["size"][0] * window["size"][1], reverse=True)


def _listed() -> list[Any]:
    """Every window the system lists, the front ones first. None of them on a system that has not got the interfaces."""
    return cuahelper.listed()


def _box(row: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    """Where a window stands: left, top, right, bottom. None when the system does not say."""
    bounds = row.get("kCGWindowBounds")
    if not isinstance(bounds, dict):
        return None
    try:
        left, top = float(bounds.get("X") or 0), float(bounds.get("Y") or 0)
        return left, top, left + float(bounds.get("Width") or 0), top + float(bounds.get("Height") or 0)
    except (TypeError, ValueError):
        return None


def _covered(box: tuple[float, float, float, float] | None, front: list[Any]) -> bool:
    """Whether the ordinary windows in front, taken together, cover this rectangle whole.

    Only ordinary windows count — the Dock, the menu bar and the like stand in
    front of everything and do not stop a window from drawing. A corner left
    showing is enough for the window to go on drawing, so nearly whole is not
    whole: a thousandth of the area is let go as rounding.
    """
    if box is None or box[2] <= box[0] or box[3] <= box[1]:
        return False
    covers: list[tuple[float, float, float, float]] = []
    for row in front:
        if not isinstance(row, dict) or (row.get("kCGWindowLayer") or 0) != 0 or not row.get("kCGWindowIsOnscreen"):
            continue
        if float(row.get("kCGWindowAlpha", 1) or 0) < 0.9:
            continue
        standing = _box(row)
        if standing is None:
            continue
        clip = (max(standing[0], box[0]), max(standing[1], box[1]), min(standing[2], box[2]), min(standing[3], box[3]))
        if clip[0] < clip[2] and clip[1] < clip[3]:
            covers.append(clip)
    xs = sorted({box[0], box[2], *(edge for clip in covers for edge in clip[::2])})
    ys = sorted({box[1], box[3], *(edge for clip in covers for edge in clip[1::2])})
    showing = 0.0
    for column in range(len(xs) - 1):
        for line in range(len(ys) - 1):
            middle = ((xs[column] + xs[column + 1]) / 2, (ys[line] + ys[line + 1]) / 2)
            if not any(clip[0] <= middle[0] <= clip[2] and clip[1] <= middle[1] <= clip[3] for clip in covers):
                showing += (xs[column + 1] - xs[column]) * (ys[line + 1] - ys[line])
    return showing <= 1e-3 * (box[2] - box[0]) * (box[3] - box[1])


def _windows(app: str) -> list[dict[str, Any]]:
    """Every window of `app` that could hold the chat list, each with what the system says stands in front of it:
    whose it is, where it stands, and whether other windows cover it whole."""
    listed = _listed()
    found = _pick(listed, app)
    for pane in found:
        index = next((i for i, row in enumerate(listed) if isinstance(row, dict) and row.get("kCGWindowNumber") == pane["number"]), None)
        row = listed[index] if index is not None and isinstance(listed[index], dict) else {}
        pane["pid"] = int(row.get("kCGWindowOwnerPID") or 0)
        pane["box"] = _box(row)
        pane["covered"] = _covered(pane["box"], listed[:index] if index is not None else [])
    return found


def _screenshot(window: int) -> bytes | None:
    """One window as it stands now, captured by its number — whatever stands in front of it —
    without a shutter sound. None when the capture failed."""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        target = Path(handle.name)
    try:
        done = subprocess.run(["screencapture", "-x", "-o", "-l", str(window), str(target)], capture_output=True, timeout=30)
        if done.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            return None
        data = target.read_bytes()
        return data if len(data) <= MAX_SHOT_BYTES else None
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        with suppress(OSError):
            target.unlink()


def _graphics() -> ctypes.CDLL | None:
    try:
        return ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    except OSError:
        return None


def _idle_seconds() -> float | None:
    """Seconds since anyone last touched this computer's keyboard, mouse or trackpad; None where the system will not say."""
    graphics = _graphics()
    if graphics is None:
        return None
    graphics.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
    graphics.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint64]
    idle = graphics.CGEventSourceSecondsSinceLastEventType(1, 0xFFFFFFFFFFFFFFFF)  # kCGEventSourceStateHIDSystemState, kCGAnyInputEventType
    return idle if idle >= 0 else None


def _display_asleep() -> bool:
    graphics = _graphics()
    if graphics is None:
        return False
    graphics.CGMainDisplayID.restype = ctypes.c_uint32
    graphics.CGDisplayIsAsleep.restype = ctypes.c_uint32
    graphics.CGDisplayIsAsleep.argtypes = [ctypes.c_uint32]
    return bool(graphics.CGDisplayIsAsleep(graphics.CGMainDisplayID()))


def _wake_display() -> bool:
    """Light a sleeping screen the way a touch of the keyboard would; whether it is lit now."""
    try:
        subprocess.Popen(["caffeinate", "-u", "-t", "5"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    deadline = time.monotonic() + 6
    while _display_asleep() and time.monotonic() < deadline:
        time.sleep(0.25)
    return not _display_asleep()


def _sleep_display() -> None:
    _quiet("pmset", "displaysleepnow")


def _quiet(*command: str) -> None:
    """Run a system command and let it fail without a word: none of these is worth a round."""
    try:
        subprocess.run(command, capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass


def _digest(shots: list[bytes]) -> str:
    return hashlib.sha256(b"".join(shots)).hexdigest()[:32]


def _raise(pane: Mapping[str, Any]) -> str:
    """Bring the window out from under the others, and say how; "" when it could not be done.

    Only the accessibility interface can do it: the system lets no process
    reorder another's windows, hide another's app or activate it into raising
    its window — not System Events either, which asks for the same grant. It
    is done by the panel's own process where it holds the grant, and otherwise
    by the little app it brings, if that is up and holds it.
    """
    pid = int(pane.get("pid") or 0)
    if pid <= 0:
        return ""
    if cuahelper.trusted():
        return cuahelper.lift(pid, pane.get("box"))
    answer = cuahelper.call({"method": "raise", "window": int(pane.get("number") or 0)}, 15.0) or {}
    return str(answer.get("how") or "") if answer.get("ok") else ""


def _shown(app: str, windows: Callable[[str], list[dict[str, Any]]] | None = None) -> tuple[list[dict[str, Any]], str]:
    """The windows of `app` that are on the screen; or none of them and the reason there is nothing to read."""
    opened = (windows or _windows)(app)
    if not opened:
        return [], f"没找到「{app}」的窗口。"
    shown = [pane for pane in opened if pane["onscreen"]]
    return (shown, "") if shown else ([], f"「{app}」的窗口不在屏幕上。")


def _bring_out(pane: Mapping[str, Any], app: str, grab: Callable[[int], bytes | None]) -> str:
    """Get the window out from under the others and wait for its picture to leave the frame it was stuck on; why not, when it could not be done."""
    idle = _idle_seconds()
    if idle is not None and idle < RAISE_IDLE:
        return BUSY.format(app=app)
    stuck = grab(pane["number"])
    if not _raise(pane):
        return COVERED.format(app=app)
    deadline = time.monotonic() + RAISE_WAIT
    while True:
        time.sleep(RAISE_POLL)
        now = grab(pane["number"])
        if now and now != stuck:
            return ""
        if time.monotonic() >= deadline:
            return STILL.format(app=app)


def _grab(app: str, shown: list[dict[str, Any]], tell: Callable[[str, str], None],
          screenshot: Callable[[int], bytes | None] | None = None, force: bool = False) -> tuple[list[bytes] | None, str, bool]:
    """The windows in `shown` as pictures of now — or None and the reason there is none.

    A window covered whole by other windows stands still, and a capture of it
    is the last frame it drew. So such a window is brought out from under the
    others first, and only a picture that left the frame it was stuck on is
    taken for now. The owner at the keyboard is not disturbed: the round is
    told why and reads nothing instead. With `force` the window is brought out
    whatever the system says covers it — for a picture that has not changed
    since the round before. A sleeping screen is lit for the capture and put
    back to sleep after it. The third answer says whether the window was brought out.
    """
    grab = screenshot or _screenshot
    dark = screenshot is None and _display_asleep()
    lifted = False
    try:
        if dark:
            tell("line", "屏幕睡着了：叫醒它来截一张…")
            _wake_display()
        if force or all(pane.get("covered") for pane in shown):
            if cuahelper.locked():
                return None, LOCKED_COVERED.format(app=app), False
            if not force:
                tell("line", "窗口被完全挡住了，画面停着：把它提到前面…")
            why = _bring_out(shown[0], app, grab)
            if why:
                return None, why, False
            lifted = True
        shots: list[bytes] = []
        for pane in shown:
            shot = grab(pane["number"])
            if not shot:
                return None, "截屏没有成功。", lifted
            shots.append(shot)
        return shots, "", lifted
    finally:
        if dark:
            _sleep_display()


def hand_state(config: Mapping[str, Any]) -> dict[str, Any]:
    """For the page: whether a hand can press now and whose it is — only looked at; nothing is made or started."""
    state = cuahelper.peek(config)
    return {"grant": bool(state["granted"]), "hand": "system" if cuahelper.trusted() else ("helper" if state["granted"] else "")}


def _seen(config: Mapping[str, Any]) -> dict[str, Any]:
    doc = botkeys.read_json(state_path(config))
    return doc.get("groups", {}) if isinstance(doc, dict) and isinstance(doc.get("groups"), dict) else {}


def _shot(config: Mapping[str, Any]) -> dict[str, Any]:
    """The picture the last round read, by fingerprint and moment — nothing before the first round."""
    doc = botkeys.read_json(state_path(config))
    shot = doc.get("shot") if isinstance(doc, dict) else None
    if not isinstance(shot, dict) or not shot.get("digest"):
        return {}
    try:
        return {"digest": str(shot["digest"]), "at": float(shot.get("at") or 0)}
    except (TypeError, ValueError):
        return {}


def _way(config: Mapping[str, Any]) -> str:
    """The way a press is sent that the rounds found the cloud computer takes; the first one until one is found not to."""
    doc = botkeys.read_json(state_path(config))
    way = doc.get("way") if isinstance(doc, dict) else None
    return str(way) if way in cuahelper.WAYS else cuahelper.WAYS[0]


def _remember_way(config: Mapping[str, Any], way: str) -> None:
    """Keep, with the state, the way a press is now sent — the rest of the state as it stands."""
    doc = botkeys.read_json(state_path(config))
    doc = dict(doc) if isinstance(doc, dict) else {}
    doc["way"] = way
    try:
        botkeys.write_json(state_path(config), doc)
    except OSError:
        pass


def _next_way(way: str) -> str:
    """The way after `way`; "" when it was the last."""
    return cuahelper.WAYS[cuahelper.WAYS.index(way) + 1] if way in cuahelper.WAYS and way != cuahelper.WAYS[-1] else ""


def _again(done: int, step: Callable[[], bool]) -> bool:
    """Whether to press once more after one that changed nothing. A press not taken is down to the way it was sent:
    the next way is taken (`step` says whether there was one), and with the last way it is tried once more — the first
    press through the system's mouse may only wake the window."""
    return step() or done < 2


def _keep(config: Mapping[str, Any], seen: Mapping[str, Any], shot: Mapping[str, Any] | None = None, way: str = "",
          pending: list[dict[str, Any]] | None = None) -> None:
    doc: dict[str, Any] = {"groups": dict(seen)}
    if shot:
        doc["shot"] = dict(shot)
    if way in cuahelper.WAYS:
        doc["way"] = way
    if pending:
        doc["pending"] = [dict(row) for row in pending]
    try:
        botkeys.write_json(state_path(config), doc)
    except OSError:
        pass


def _waiting(doc: Any) -> list[dict[str, Any]]:
    """The conversations left waiting for their full text, as the state file keeps them."""
    rows = doc.get("pending") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows if isinstance(row, dict) and str(row.get("group") or "").strip()]


def pending(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Conversations handed over as the preview alone, because no hand could click into them — waiting for one that can:
    the client's, which comes by `read_full`. Each says which group, the newest message as it was handed over, and the
    message before it — the one last handed over whole, from which the reading back is to stop."""
    return _waiting(botkeys.read_json(state_path(config)))


def baseline(config: Mapping[str, Any]) -> dict[str, Any]:
    """What each group last said, as the state file keeps it — for a round that reads the screen elsewhere."""
    return _seen(config)


def keep(config: Mapping[str, Any], seen: Mapping[str, Any], pending: list[dict[str, Any]] | None = None) -> None:
    """Write the baseline back, and the conversations still waiting for their full text."""
    _keep(config, seen, pending=pending)


def reader(config: Mapping[str, Any]) -> dict[str, Any]:
    """The model that reads the screen.

    Reading the screen and taking things in are one thing: what reads is the
    intake bot's own model — the panel sets it in the configuration as
    `reader` — and a bot asking to see the screen reads with its own. The one
    this module brings is read with only where neither is there to say.
    """
    given = config.get("reader")
    if isinstance(given, dict) and str(given.get("model") or "").strip():
        return dict(given)
    return dict(READER)


def _eye(config: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    """The model that reads the screen, and — where its provider is not configured — why it cannot read."""
    eye = reader(config)
    provider = str(eye.get("provider") or "")
    if not isinstance((config.get("triage_providers") or {}).get(provider), dict):
        return {}, "没有配置" + _SAID.get(provider, provider) + "的服务商。"
    return eye, ""


def _vision_read(config: Mapping[str, Any], shot: bytes, groups: list[str],
                 note: Callable[[str, str], None] | None = None) -> dict[str, Any]:
    """Ask the intake's model what the chat list says: per watched group, its newest message and how many messages stand unread.

    With `note`, the reading is asked for as it forms: what the model thinks,
    and then what it answers, is handed over piece by piece before the answer
    is read as a whole.
    """
    eye, why = _eye(config)
    if why:
        return {"ok": False, "error": why}
    ask = (
        "这是云电脑窗口的截图，里面应该是企业微信的聊天列表。"
        "请只看聊天列表，对下面每一个群，从列表里抄出它最新一条消息的发送者和内容（照抄，不要概括；"
        "图片消息写「[图片]」），以及这一行头像上红点里的未读条数（没有红点写 0；列表里没有这个群，这一项整个写 null）。\n"
        "群：\n" + "\n".join("- " + group for group in groups) + "\n"
        '只回一个 JSON 对象，形如 {"群名": {"who": "发送者", "text": "内容", "unread": 5} or null}，不要别的字。'
    )
    message = {
        "role": "user",
        "content": [
            {"type": "text", "text": ask},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(shot).decode("ascii")}},
        ],
    }
    answer = botmodel.complete(config, eye, [message], timeout=120, on_delta=note)
    text = str(answer.get("content") or "").strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {"ok": False, "error": "模型没有按约定回 JSON。"}
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {"ok": False, "error": "模型回的 JSON 读不懂。"}
    return {"ok": True, "read": value if isinstance(value, dict) else {}}


def _ask_screen(config: Mapping[str, Any], shot: bytes, question: str) -> dict[str, Any]:
    """One question about one captured window, put to the model that reads the screen."""
    eye, why = _eye(config)
    if why:
        return {"ok": False, "error": why}
    message = {
        "role": "user",
        "content": [
            {"type": "text", "text": "这是云电脑窗口此刻的截图。只根据这张图回答下面的问题；看不清的、图里没有的，直说，不要猜。\n\n问题："
                                     + str(question or "").strip()},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(shot).decode("ascii")}},
        ],
    }
    try:
        answer = botmodel.complete(config, eye, [message], timeout=120)
    except botmodel.ModelError as exc:
        return {"ok": False, "error": f"读图的模型没有答上来（{exc.code}）。"}
    text = str(answer.get("content") or "").strip()
    return {"ok": True, "text": text} if text else {"ok": False, "error": "读图的模型没有说出看到了什么。"}


# ---------------------------------------------------------------- clicking into a conversation

# 列表里的预览只有一行，带图的消息在预览里只剩「[图片]」，采集拿着它立不了项。所以有新消息的会话，巡检点开它，
# 把比上一轮新的消息读全，图片点开看，再退回列表。这只手只落在三处：会话行上名字那一片、消息里的图片、安卓的返回键；
# 输入框和发送键从来不碰，也从不输入。每动一下之前都先截图、让模型认这一页是什么，认不对就退出去。
# 这只手要主人给过控制权限才伸得出去：给面板自带的小助手「HLJ Computer Use」，或给启动面板的那个应用；主人回到键盘前就停。
DEEP_IMAGES = 4  # 一个会话一轮最多点开这么多张图：每张都是一次点击和两次读图
DEEP_FLIPS = 6  # 会话是从第一条未读打开的，没停在最新一条：最多往最新翻这么多次
DEEP_SCREENS = 3  # 新消息不止这一屏，最多往回翻这么多屏
TOUCH_WAIT = 1.2  # 点一下、翻一下以后，等页面切过去再截图
TOUCH_IDLE = 3  # 主人这么久以内碰过键盘鼠标，就是在用电脑：巡检停手
# 返回键在哪、会话行上点哪里、翻页的手势从哪里拖到哪里，都按窗口截图的宽高各占多少来说。
BACK_AT = (0.21, 0.97)
ROW_X = 0.40  # 名字那一片：离左边的头像远，点头像会打开名片
SWIPE_LOW, SWIPE_HIGH = 0.62, 0.30
NO_GRANT = "只交了列表里的预览：{why}"
# 屏幕锁着：窗口截得到（按窗口编号截），可什么都点不了——锁屏层压在所有窗口上面。不去白试，如实写明，等主人回来解锁。
LOCKED = "屏幕锁着，巡检点不了云电脑"
# 按压怎么送到云电脑：先是只送给它自己进程的那种，不动键盘焦点；它不收（无影云的播放器就不收），就换成走系统鼠标的那种，
# 换之前先把云电脑的窗口提到最前面——走系统鼠标的按压落在那个位置上最上面的窗口上。哪一种管用记在状态文件里，换过以后每一轮都先用它。
WAY_SAID = {"pid": "只送给云电脑自己的进程", "hid": "走系统的鼠标，云电脑的窗口先提到前面"}
OWNER_HERE = "主人正在用电脑：巡检没点进会话，只交了列表里的预览。"
OWNER_STOP = "主人回来用电脑了，巡检停了手"
WAIT_LEFT = "全文等客户端来读 · {group}"
NOT_LIST = "云电脑现在不在消息列表页。"
_COUNT = re.compile(r"[(（]\s*\d+\s*[)）]$")
_PICTURE = re.compile(r"^(图片)+")


class _Halt(Exception):
    """The reading stops here; the message says why."""


def _number(value: Any) -> float | None:
    """A number the model gave — for a number, or as digits — and None for anything else."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str) and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", value):
        number = float(value)
    else:
        return None
    return number if number == number and abs(number) != float("inf") else None


def _png_size(data: bytes | None) -> tuple[int, int] | None:
    """How big a captured window is in pixels, as its header says; None when it does not say."""
    if data and data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    return None


def _title(value: Any) -> str:
    """A conversation's name as the list and as the chat page's title both spell it: its letters, digits and characters only —
    no spaces, no punctuation (a hyphen the title leaves out is no other conversation), no member count on the end."""
    return "".join(re.findall(r"\w+", _COUNT.sub("", str(value or ""))))


def _apart(one: str, two: str, most: int = 12) -> int:
    """How many changes of one character — another put in its place, one left out, one added — turn one word into the other;
    `most` and no more counting when they are further apart than that."""
    if one == two:
        return 0
    if abs(len(one) - len(two)) > most:
        return most + 1
    previous = list(range(len(two) + 1))
    for index, first in enumerate(one, 1):
        current = [index]
        for place, second in enumerate(two, 1):
            current.append(min(previous[place] + 1, current[place - 1] + 1, previous[place - 1] + (first != second)))
        if min(current) > most:
            return most + 1
        previous = current
    return previous[-1]


def _one_apart(one: str, two: str) -> bool:
    """Whether two words differ in one character: one read another way, or one left out or added. Short words do not count."""
    return min(len(one), len(two)) >= 4 and _apart(one, two, 1) == 1


def _same_title(one: Any, two: Any) -> bool:
    """The same name, or one character apart: a small glyph is read one way off the list and another way off the chat page
    ("犀" and "屏", seen on the real cloud computer) — which is no other conversation."""
    first, second = _title(one), _title(two)
    return bool(first) and (first == second or _one_apart(first, second))


def _trusted() -> bool:
    """Whether the owner has let this process work the interface of other apps; False wherever the system will not say."""
    return cuahelper.trusted()


class _Seat:
    """Where the owner was before the first press through the system's own mouse: the pointer's place, and the app in
    front — that press makes the cloud computer the front app, and the pointer is left where it pressed. Put back
    afterwards, so the owner coming back finds everything where they left it."""

    def __init__(self) -> None:
        self.pointer: tuple[float, float] | None = None
        self.front = 0
        self.moved = False

    def note(self) -> None:
        if not self.moved:
            self.pointer, self.front, self.moved = cuahelper.pointer(), cuahelper.front_app(), True


def _presser(how: str, way: Callable[[], str] = lambda: cuahelper.WAYS[0],
             seat: _Seat | None = None) -> Callable[[Mapping[str, Any], list[tuple[float, float]]], bool]:
    """The finger the reading presses with, by which hand there is — asked each time which way a press is sent (`way`),
    for that may change from one press to the next. `seat` is told before the first press through the system's mouse.

    "system": the panel's own process, where the owner gave it the grant.
    "helper": the little app the panel brings, asked over its socket — it checks
    every place against the cloud computer's window before it presses. Anything
    else presses nothing. Sent through the system's own mouse, a press lands on
    the topmost window at that place: the cloud computer's window is brought to
    the front first and stands on top at the place pressed; where either is not
    so, nothing is pressed.
    """
    def press(pane: Mapping[str, Any], path: list[tuple[float, float]]) -> bool:
        pid = int(pane.get("pid") or 0)
        if pid <= 0 or not path:
            return False
        sent = way()
        if how == "system":
            if sent == "hid":
                if seat is not None:
                    seat.note()
                ends = [path[0]] + (path[-1:] if len(path) > 1 else [])  # where the press begins and where it ends
            if sent == "hid" and not (cuahelper.lift(pid, pane.get("box")) and all(cuahelper.on_top(pid, place) for place in ends)):
                return False
            return cuahelper.post(pid, path, sent, int(pane.get("number") or 0))
        if how == "helper":
            window = int(pane.get("number") or 0)
            return window > 0 and bool((cuahelper.press(window, path, sent) or {}).get("ok"))
        return False
    return press


class _Finger:
    """The panel's finger on one window of the cloud computer.

    Where it may touch is given in the pixels of the window's capture; the
    finger turns that into places on the screen and presses. It does not press
    at all while the owner is at the keyboard — `refused` then says "owner".
    """

    def __init__(self, pane: Mapping[str, Any], size: tuple[int, int] | None,
                 press: Callable[[Mapping[str, Any], list[tuple[float, float]]], bool], idle: Callable[[], float | None] | None = None):
        box = pane.get("box")
        self.pane = pane
        self.pid = int(pane.get("pid") or 0)
        self.box = tuple(float(edge) for edge in box) if isinstance(box, (list, tuple)) and len(box) == 4 else None
        self.size = size or (0, 0)
        self.press = press
        self.idle = idle or _idle_seconds
        self.refused = ""

    @property
    def ready(self) -> bool:
        """Whether both are known: where the window stands on the screen, and how big its capture is."""
        return self.pid > 0 and self.box is not None and min(self.size) > 0

    def _at(self, x: float, y: float) -> tuple[float, float]:
        left, top, right, bottom = self.box  # type: ignore[misc]
        return left + x * (right - left) / self.size[0], top + y * (bottom - top) / self.size[1]

    def _go(self, path: list[tuple[float, float]]) -> bool:
        seconds = self.idle()
        if seconds is not None and seconds < TOUCH_IDLE:
            self.refused = "owner"
            return False
        self.refused = ""
        if not self.ready:
            return False
        return bool(self.press(self.pane, path))

    def tap(self, x: float, y: float) -> bool:
        return self._go([self._at(x, y)]) if self.ready else False

    def swipe(self, x: float, y: float, to: float) -> bool:
        if not self.ready:
            return False
        here, there = self._at(x, y), self._at(x, to)
        return self._go([(here[0] + (there[0] - here[0]) * step / 12, here[1] + (there[1] - here[1]) * step / 12) for step in range(13)])

    def back(self) -> bool:
        return self.tap(BACK_AT[0] * self.size[0], BACK_AT[1] * self.size[1])


def _question(width: int, height: int, what: str) -> str:
    """What to ask about one captured window: which page it is, and — as `what` says — where the list's rows stand,
    what the chat's messages say, or what a picture shows."""
    fields = ['"page": "list、chat、image、other 之一"',
              '"title": "chat 页是顶部的会话名；list 页写「消息」；别的页写 null"',
              '"at_bottom": "chat 页是不是已经滚到最底下、看得见最新的一条：true 或 false；别的页写 null"']
    more = ""
    if what == "rows":
        fields.append('"rows": [{"name": "会话名", "y": 这一行会话名那一行中心的纵坐标, "unread": 未读条数，没有红点写 0}]')
        more = "rows 从上到下照列表的顺序写，每一行会话一条。\n"
    if what == "chat":
        fields.append('"messages": [{"who": "发送人", "text": "这一条的文字，逐字照录；图片消息写「[图片]」", '
                      '"images": [{"x": "图片缩略图中心的横坐标", "y": "纵坐标"}]}]')
        more = "messages 从上到下写，只抄这一屏看得见的，每一条消息一项；一条消息里有几张图，images 里就写几项。\n"
    if what == "image":
        # 抄全一张密密麻麻的截图要半分钟；采集要的是报错原文和关键字段，二十行够了。画面上的网速悬浮球不是图片的内容。
        fields.append('"content": "图片里的文字逐字照录，先抄报错原文、标题、按钮和关键字段，最多 20 行；没有文字就说明图里画了什么"')
        more = "画面上的网速悬浮球（毫秒数和帧数）不是图片的内容，不要抄。\n"
    # 看图页没有标题、没有输入框，图可大可小：说清楚了模型才认得出它。这段话只在点过图片之后才问，
    # 别的时候页面怎么分说短一点——每多一句，核对一次就慢上几秒。
    pages = (
        "chat 是聊天页（最底下有输入框）；image 是看图页：整屏是黑色或深色的底，中间放着一张图片（不管大小、是不是被裁切），"
        "没有输入框也没有会话名——只要是这样就是 image，不是 other；都不是就是 other。\n"
        if what == "image" else
        "list 是消息列表（有「全部」「日程」这类筛选的那一页）；chat 是一个会话的聊天页（顶部是会话名，最底下有输入框）；"
        "别的页都是 other。\n"
    )
    return (
        f"这是云手机里企业微信的截图，宽 {width} 像素、高 {height} 像素；最上面那条电脑系统的标题栏不算手机屏幕。"
        "坐标一律用这张截图上的像素，左上角是 (0, 0)。\n" + pages
        + "看清它停在哪一页，只回一个 JSON 对象，不要别的字：\n{\n" + ",\n".join(fields) + "\n}\n" + more
        + "看不清或图里没有的写 null，不要猜。"
    )


def _see(config: Mapping[str, Any], shot: bytes, what: str = "page") -> dict[str, Any]:
    """What the window shows, as the model that reads the screen reads it: which page and its title — and, as `what` asks,
    the list's rows, the chat's messages or a picture's content — as `{"ok": True, "read": {...}}`."""
    eye, why = _eye(config)
    if why:
        return {"ok": False, "error": why}
    width, height = _png_size(shot) or (0, 0)
    message = {
        "role": "user",
        "content": [
            {"type": "text", "text": _question(width, height, what)},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(shot).decode("ascii")}},
        ],
    }
    try:
        answer = botmodel.complete(config, eye, [message], timeout=120)
    except botmodel.ModelError as exc:
        return {"ok": False, "error": f"读图的模型没有答上来（{exc.code}）。"}
    text = str(answer.get("content") or "").strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return {"ok": False, "error": "模型没有按约定回 JSON。"}
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {"ok": False, "error": "模型回的 JSON 读不懂。"}
    return {"ok": True, "read": value if isinstance(value, dict) else {}}


def _messages(page: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The messages the model read on a chat page, oldest first: who said what, and where the pictures in it stand.
    Anything that is not a message, or that has neither words nor a picture, is left out."""
    rows = page.get("messages")
    kept: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        pictures = []
        for picture in row.get("images") if isinstance(row.get("images"), list) else []:
            if isinstance(picture, dict) and _number(picture.get("x")) is not None and _number(picture.get("y")) is not None:
                pictures.append({"x": _number(picture["x"]), "y": _number(picture["y"])})  # type: ignore[dict-item]
        text = str(row.get("text") or "").strip()
        if text or pictures:
            kept.append({"who": str(row.get("who") or "").strip(), "text": text, "images": pictures})
    return kept


def _core(text: Any) -> str:
    """A message's text as the list's preview and as the message itself can be held against each other: its words and
    numbers only — no spaces, no punctuation (the list's preview leaves some out), no picture marks in front."""
    return _PICTURE.sub("", "".join(re.findall(r"\w+", str(text or ""))))


def _alike(one: Mapping[str, Any], two: Mapping[str, Any]) -> bool:
    """Whether two readings are of one message, as the model copies it off the screen: said by the same who — or by no one
    it could name either time — and the same words, or words a character or two apart in the way a small glyph is read one
    way on one screen and another way on the next — one character in ten at most, for two other words are
    another message. A few words have to be the same exactly."""
    who, other = _core(one.get("who")), _core(two.get("who"))
    if who and other and who != other:
        return False
    mine, theirs = _core(one.get("text")), _core(two.get("text"))
    if mine == theirs:
        return True
    allowed = max(1, min(len(mine), len(theirs)) // 12)
    return len(mine) >= 10 and len(theirs) >= 10 and _apart(mine, theirs, allowed) <= allowed


def _is_the_one(message: Mapping[str, Any], before: Mapping[str, Any]) -> bool:
    """Whether a message read in the conversation is the one whose preview the list showed before: said by the same who,
    and the preview is how its text begins — give or take a character read another way."""
    preview = _core(before.get("text")).rstrip(".…")
    who, said = _core(before.get("who")), _core(message.get("who"))
    if not preview or (who and said and who != said):
        return False
    mine = _core(message.get("text"))
    if mine.startswith(preview):
        return True
    head = mine[:len(preview)]
    allowed = max(1, len(preview) // 12)
    return len(preview) >= 10 and _apart(head, preview, allowed) <= allowed


def _place(messages: list[dict[str, Any]], before: Mapping[str, Any]) -> int | None:
    """Where in what was read the message of the last round stands — the last such one, for the same words may be said twice;
    None when it is not among them."""
    return next((index for index in range(len(messages) - 1, -1, -1) if _is_the_one(messages[index], before)), None)


def _key(message: Mapping[str, Any]) -> tuple[str, str]:
    return _core(message.get("who")), _core(message.get("text"))


def _join(older: list[dict[str, Any]], newer: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two screens of one conversation as one list, the older above the newer: the messages both show are kept once."""
    for size in range(min(len(older), len(newer)), 0, -1):
        if all(_alike(above, below) for above, below in zip(older[-size:], newer[:size])):
            return older[:-size] + newer
    # 一条消息一半在上一屏的底下、一半在这一屏的顶上：同一个人，上面那屏只读到它的开头，或者只读到它的图。
    if older and newer:
        above, below = _key(older[-1]), _key(newer[0])
        if above[0] and above[0] == below[0] and (not above[1] or below[1].startswith(above[1])):
            return older[:-1] + newer
    return older + newer


def _fold(screens: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Screens of one conversation, oldest first, as one list of messages."""
    merged: list[dict[str, Any]] = []
    for screen in screens:
        merged = _join(merged, screen)
    return merged


def _align(screen: list[dict[str, Any]], merged: list[dict[str, Any]], after: int) -> int | None:
    """Where in the whole of what was read a screen begins when it is read again: the first place past `after` where its
    messages are — the whole screen, or else its first one. None when they cannot be found."""
    if not screen:
        return None
    for start in range(after + 1, len(merged) - len(screen) + 1):
        if all(_alike(above, below) for above, below in zip(merged[start:start + len(screen)], screen)):
            return start
    for start in range(after + 1, len(merged)):
        if _alike(merged[start], screen[0]):
            return start
    return None


def _deeper(read: Mapping[str, Any]) -> str:
    """What was read inside the conversation, as it is said to the intake after the preview: the new messages in full,
    then what their pictures show."""
    lines: list[str] = []
    messages = read.get("messages") or []
    if messages:
        lines.append(f"点进会话读到的全文（从旧到新，共 {len(messages)} 条）：")
        lines += ["- " + (str(message.get("who") or "") + "：" if message.get("who") else "") + str(message.get("text") or "")
                  for message in messages]
    pictures = read.get("pictures") or []
    if pictures:
        lines.append("点开图片看到的内容：")
        lines += [f"- 第 {number} 张（{picture.get('who') or '谁发的没看清'}）：{picture.get('text') or '没看出内容'}"
                  for number, picture in enumerate(pictures, 1)]
    return "\n".join(lines)


def _deep_read(config: Mapping[str, Any], pane: Mapping[str, Any], grab: Callable[[int], bytes | None],
                press: Callable[[Mapping[str, Any], list[tuple[float, float]]], bool], entry: Mapping[str, Any], tell: Callable[[str, str], None],
                ask: Callable[..., dict[str, Any]] | None = None, idle: Callable[[], float | None] | None = None,
                sleep: Callable[[float], None] = time.sleep, step: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Open the conversation that has news, read what is newer than the last round saw — its pictures opened and read — and come
    back to the list. What was read is the answer's messages and pictures; what kept it from being read, its error.

    A press that changes nothing (`step` says whether there is another way to
    send it) is sent again another way, and with the last way once more.

    Every step looks before the next one: the window is captured and the model
    says which page it is, and a page that is not the one meant is left at
    once. The row is tapped where the model says it stands, and the page it
    opens must carry the conversation's name. The owner back at the keyboard
    stops the hand then and there: the cloud computer is left where it stands,
    and a later round brings it back to the list. A conversation opened and
    found to hold nothing newer than the preview the last round saw answers
    `quiet` — unless its preview did change, for then not reading the message
    is not having looked.
    """
    ask, sleep, step = ask or _see, sleep or time.sleep, step or (lambda: False)
    group = str(entry.get("group") or "")
    # opened：这个会话到底被点开过没有——点开过，列表上的红点就消了。
    answer: dict[str, Any] = {"ok": False, "opened": False, "messages": [], "pictures": [], "error": ""}
    shot = grab(pane["number"])
    size = _png_size(shot)
    if not size:
        return {**answer, "error": "截屏没有成功。" if not shot else "截图看不出大小。"}
    wide, high = size
    finger = _Finger(pane, size, press, idle)
    inside = False
    last: dict[str, Any] = {"page": None}

    def see(what: str = "page") -> tuple[dict[str, Any], str]:
        data = grab(pane["number"])
        if not data:
            return {}, "截屏没有成功。"
        read = ask(config, data, what)
        if not read.get("ok"):
            return {}, str(read.get("error") or "模型没有答上来。")
        last["page"] = read["read"] if isinstance(read.get("read"), dict) else {}
        return last["page"], ""

    def in_chat(page: Mapping[str, Any]) -> bool:
        return page.get("page") == "chat" and _same_title(page.get("title"), group)

    def touch(done: bool, failed: str) -> None:
        if not done:
            raise _Halt(OWNER_STOP if finger.refused == "owner" else failed)

    def leave() -> str:
        """Back out to the list — each step looked at, twice at most — and why not, when it did not get there.

        A second back is pressed only while the window still shows this very
        conversation: on a page that is not known, one more step back might
        walk out of the chat app altogether. A back that changed nothing is
        pressed again — another way, or once more with the last way.
        """
        done = pressed = 0
        while pressed < 4:
            was = (last["page"] or {}).get("page")
            pressed += 1
            if not finger.back():
                return OWNER_STOP if finger.refused == "owner" else "退不动云电脑的窗口。"
            sleep(TOUCH_WAIT)
            page, why = see()
            if why:
                return why
            if page.get("page") == "list":
                return ""
            if page.get("page") != was:
                # 退了一步：只有还是这个会话才再退。
                if not in_chat(page):
                    break
                done = 0
            else:
                # 按了没有反应：换一种送法再按；已是最后一种，就再按一次。
                done += 1
                if not _again(done, step):
                    break
        return "云电脑没有回到消息列表页。"

    def back_out() -> None:
        nonlocal inside
        left = leave()
        # 退过了，退不回去就不再退；只有主人回来打断，云电脑才会被留在会话里。
        inside = bool(left) and finger.refused == "owner"
        if left:
            raise _Halt(left)

    try:
        page, why = see("rows")
        if why:
            raise _Halt(why)
        if page.get("page") != "list":
            raise _Halt(NOT_LIST)
        rows = [item for item in (page.get("rows") if isinstance(page.get("rows"), list) else [])
                if isinstance(item, dict) and _same_title(item.get("name"), group)]
        if not rows:
            raise _Halt(f"列表里没找到「{group}」这一行。")
        # 名字只差标点的两行分不出是哪一行：哪一行都不点。
        if len(rows) > 1:
            raise _Halt(f"列表里有 {len(rows)} 行都叫「{group}」，分不出是哪一行。")
        if _number(rows[0].get("y")) is None:
            raise _Halt(f"列表里没找到「{group}」这一行。")
        done = 0
        while True:
            touch(finger.tap(ROW_X * wide, _number(rows[0]["y"]) or 0), "点不进云电脑的窗口。")  # type: ignore[index]
            sleep(TOUCH_WAIT)
            page, why = see()
            if not why and page.get("page") == "list":
                # 页面切得慢：再等一会儿。以为没点开、其实一会儿才打开，云电脑就停在了没人知道的会话里。
                sleep(TOUCH_WAIT)
                page, why = see()
            if why or page.get("page") != "list":
                break
            # 点了没有反应：换一种送法再点；已是最后一种，就再点一次——走系统鼠标的第一下可能只是把窗口叫醒。
            done += 1
            if not _again(done, step):
                break
        # 点过之后看不清是什么页，就当它点开了什么：多退一步无害，少退一步云电脑回不到列表。
        inside = True
        if why:
            raise _Halt(why)
        inside = page.get("page") != "list"
        answer["opened"] = inside
        if not inside:
            raise _Halt(f"点了「{group}」这一行，会话没有打开。")
        if not in_chat(page):
            raise _Halt(f"点开的不是「{group}」" + (f"（是「{page['title']}」）" if page.get("title") else ""))
        for _ in range(DEEP_FLIPS):
            if page.get("at_bottom") is not False:
                break
            touch(finger.swipe(wide / 2, high * SWIPE_LOW, high * SWIPE_HIGH), "翻不动云电脑的窗口。")
            sleep(TOUCH_WAIT)
            page, why = see()
            if why:
                raise _Halt(why)
            if not in_chat(page):
                raise _Halt(f"往最新翻的时候离开了「{group}」")
        page, why = see("chat")
        if why:
            raise _Halt(why)
        if not in_chat(page):
            raise _Halt(f"翻着翻着离开了「{group}」")
        # 读过的每一屏，从旧到新；第一屏就是此刻窗口显示的那一屏。图片的位置只在读到它的那一屏上作数。
        screens = [_messages(page)]
        before = entry.get("before") or {}
        unread = int(_number(entry.get("unread")) or 0)
        for _ in range(DEEP_SCREENS):
            read = _fold(screens)
            # 上一轮那条就在读到的里面，新消息就齐了；不然按未读的条数往回翻。
            if not read or len(read) >= unread or _place(read, before) is not None:
                break
            touch(finger.swipe(wide / 2, high * SWIPE_HIGH, high * SWIPE_LOW), "翻不动云电脑的窗口。")
            sleep(TOUCH_WAIT)
            page, why = see("chat")
            if why:
                raise _Halt(why)
            if not in_chat(page):
                raise _Halt(f"往回翻的时候离开了「{group}」")
            older = _messages(page)
            if len(_fold([older, *screens])) <= len(read):
                break
            screens.insert(0, older)
        read = _fold(screens)
        place = _place(read, before)
        fresh = read[place + 1:] if place is not None else read
        if not fresh:
            if _same(str(entry.get("text") or ""), str(before.get("text") or "")):
                back_out()
                return {**answer, "ok": True, "quiet": True}
            raise _Halt(f"点进了「{group}」，没读到比上一轮新的消息。")
        # 图片在读到它的那一屏上点：从此刻显示的这一屏起，一屏一屏往最新翻回去。
        pictures: list[dict[str, str]] = []
        tried: set[int] = set()
        screen, start = screens[0], 0
        halted = False
        while not halted:
            for offset, message in enumerate(screen):
                index = start + offset
                if index in tried or not message["images"] or (place is not None and index <= place):
                    continue
                tried.add(index)
                for picture in message["images"]:
                    if len(pictures) >= DEEP_IMAGES:
                        halted = True
                        break
                    number = len(pictures) + 1
                    touch(finger.tap(picture["x"], picture["y"]), "点不进云电脑的窗口。")
                    sleep(TOUCH_WAIT)
                    page, why = see("image")
                    if why:
                        raise _Halt(why)
                    content = str(page.get("content") or "").strip()
                    # 看图页没有标题也没有输入框，模型有时把它归到别的页：点的是缩略图，落到一个说得出内容的别的页，那就是图打开了。
                    opened = page.get("page") == "image" or (page.get("page") == "other" and bool(content))
                    if not opened:
                        tell("line", f"第 {number} 张点开的不是图片" + (f"（是「{page['title']}」）" if page.get("title") else "") + "：退回去，后面的图不点了。")
                        halted = True
                        touch(finger.back(), "退不回去。")
                        sleep(TOUCH_WAIT)
                        page, why = see()
                        if why:
                            raise _Halt(why)
                        if not in_chat(page):
                            raise _Halt(f"从第 {number} 张退出来以后不在「{group}」里")
                        break
                    pictures.append({"who": str(message.get("who") or ""), "text": content})
                    touch(finger.back(), "退不回去。")
                    sleep(TOUCH_WAIT)
                    page, why = see()
                    if why:
                        raise _Halt(why)
                    if not in_chat(page):
                        raise _Halt(f"看完第 {number} 张图不在「{group}」里")
                if halted:
                    break
            if halted or page.get("at_bottom") is not False:
                break
            touch(finger.swipe(wide / 2, high * SWIPE_LOW, high * SWIPE_HIGH), "翻不动云电脑的窗口。")
            sleep(TOUCH_WAIT)
            page, why = see("chat")
            if why:
                raise _Halt(why)
            if not in_chat(page):
                raise _Halt(f"往最新翻回来的时候离开了「{group}」")
            found = _align(_messages(page), read, start)
            if found is None:
                tell("line", "往最新翻回来的时候对不上读过的消息：这一屏的图不点了。")
                break
            screen, start = _messages(page), found
        back_out()
        return {**answer, "ok": True, "messages": fresh, "pictures": pictures}
    except _Halt as halt:
        # 停在会话里就退回列表；主人回来了就不碰，下一轮主人离开时再退。
        left = leave() if inside and finger.refused != "owner" else ""
        base = str(halt).rstrip("。")
        if str(halt) == OWNER_STOP:
            answer["error"] = base + (f"，云电脑先停在「{group}」里，下一轮主人离开时先退回列表。" if inside else "，只交了列表里的预览。")
        else:
            answer["error"] = base + ("，已经退回列表。" if inside and not left else (("；" + left) if left else "。"))
        return answer


def _read_deeper(config: Mapping[str, Any], pane: Mapping[str, Any], grab: Callable[[int], bytes | None], fresh: list[dict[str, Any]],
                 seen: Mapping[str, Any], tell: Callable[[str, str], None], stage: Callable[[str], None] | None = None,
                 press: Callable[[Mapping[str, Any], list[tuple[float, float]]], bool] | None = None, ask: Callable[..., dict[str, Any]] | None = None,
                 idle: Callable[[], float | None] | None = None, sleep: Callable[[float], None] = time.sleep,
                 hand: tuple[str, str] | None = None, way: Callable[[], str] | None = None,
                 step: Callable[[], bool] | None = None, seat: _Seat | None = None) -> None:
    """Click into each conversation with news and read it in full; what was read hangs on that news, for the hand-over.

    `way` says how a press is sent; `step` moves on to the next way and says
    whether there was one.

    Nothing is touched without a hand — the owner's grant, to the panel's own
    process or to the little app it brings — and nothing while the owner is at
    the keyboard: the round is told which, and the news goes on as the preview
    alone. A conversation read and found to hold nothing newer is dropped from
    the news, `quiet` on it; one that could not be read stays, and the reason
    is said.
    """
    say = stage or (lambda word: None)
    how, why = hand if hand is not None else cuahelper.ready(config)
    if not how:
        tell("line", NO_GRANT.format(why=why.rstrip("。") + "。"))
        return
    seconds = (idle or _idle_seconds)()
    if seconds is not None and seconds < RAISE_IDLE:
        tell("line", OWNER_HERE)
        return
    for entry in fresh:
        say("点开会话读全文…")
        tell("line", f"点开「{entry['group']}」读全文…")
        entry["before"] = dict(seen.get(entry["group"]) or {})
        read = _deep_read(config, pane, grab, press or _presser(how, way, seat), entry, tell, ask=ask, idle=idle, sleep=sleep, step=step)
        if read.get("opened"):
            # 点开过，会话里的消息就都算读过了，列表上的红点也消了。
            entry["unread"] = 0
        if read.get("ok"):
            if read.get("quiet"):
                entry["quiet"] = True
                tell("line", f"点进「{entry['group']}」看了：没有比上一轮更新的消息。")
            else:
                entry["more"] = _deeper(read)
                tell("line", f"读到全文 {len(read['messages'])} 条、图片 {len(read['pictures'])} 张 · {entry['group']}")
        else:
            tell("line", "没读成全文：" + str(read.get("error") or ""))


def _back_to_list(config: Mapping[str, Any], pane: Mapping[str, Any], grab: Callable[[int], bytes | None], tell: Callable[[str, str], None],
                  touch: bool = True, press: Callable[[Mapping[str, Any], list[tuple[float, float]]], bool] | None = None,
                  ask: Callable[..., dict[str, Any]] | None = None, idle: Callable[[], float | None] | None = None,
                  sleep: Callable[[float], None] = time.sleep, hand: tuple[str, str] | None = None,
                  way: Callable[[], str] | None = None, step: Callable[[], bool] | None = None,
                  seat: _Seat | None = None) -> tuple[str, bool]:
    """Why the round cannot read the chat list, "" when it is what the cloud computer shows — and whether that is
    a standing state, not to be retried before the next round of the rhythm (nothing was touched, or could not be)
    or something to come back for in a while (it was touched, and did not come back).

    `way` says how a press is sent; `step` moves on to the next way and says
    whether there was one.

    A round that stopped inside a conversation, because the owner came back to
    the keyboard, leaves it there; the next round finds it there. With
    `touch`, a hand — which and why not is `hand`, asked of the system when
    not given — and the owner away, the cloud computer is brought back to the
    list by the back key, and the round is told to leave the reading to the
    round after it. "" when the list is what is shown.
    """
    ask, sleep, step = ask or _see, sleep or time.sleep, step or (lambda: False)
    shot = grab(pane["number"])
    if not shot:
        return "", False
    read = ask(config, shot, "page")
    if not read.get("ok"):
        # 看不清是哪一页就不乱动：列表那一读自己会说读不成。
        return "", False
    page = read.get("read") if isinstance(read.get("read"), dict) else {}
    if page.get("page") == "list":
        return "", False
    stuck, stuck_title = str(page.get("page") or ""), page.get("title")
    where = f"云电脑停在「{page['title']}」里" if page.get("title") else "云电脑停在别的页面"
    # 头三种是「现在就是动不了」，短时间内重试也不会变：等下一个节奏点；后面的是动了没成，5 分钟后再试。
    if not touch:
        return where + "，巡检不动它：这一轮读不了聊天列表。", True
    how, why = hand if hand is not None else cuahelper.ready(config)
    if not how:
        return where + "，巡检退不回消息列表：" + why.rstrip("。") + "。", True
    seconds = (idle or _idle_seconds)()
    if seconds is not None and seconds < RAISE_IDLE:
        return where + "，主人正在用电脑，巡检没有去动它。", True
    tell("line", where + "：退回消息列表…")
    finger = _Finger(pane, _png_size(shot), press or _presser(how, way, seat), idle)
    pressed = done = 0
    while True:
        pressed += 1
        if not finger.back():
            return where + "，巡检退不回消息列表。", False
        sleep(TOUCH_WAIT)
        shot = grab(pane["number"])
        read = ask(config, shot, "page") if shot else {"ok": False}
        if not read.get("ok"):
            return "云电脑退了一步，但读不清它停在哪一页：这一轮不读了，稍后再来。", False
        page = read.get("read") if isinstance(read.get("read"), dict) else {}
        if page.get("page") == "list":
            return "云电脑刚才停在别的页面，已经退回消息列表：这一轮不读了，稍后再来。", False
        if page.get("page") != stuck or (page.get("title") or None) != (stuck_title or None):
            # 退了一步，到了别的页面：最多再退一步。
            if pressed >= 2:
                break
            continue
        # 按了没有反应：换一种送法再按；已是最后一种，就再按一次——走系统鼠标的第一下可能只是把窗口叫醒。
        done += 1
        if not _again(done, step):
            break
    return "云电脑没有回到消息列表页。", False


def look(config: Mapping[str, Any], question: str,
         windows: Callable[[str], list[dict[str, Any]]] | None = None,
         screenshot: Callable[[int], bytes | None] | None = None,
         vision: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """What the cloud computer's window shows, as the model's answer to one question about it.

    This is for a bot that asked to see the screen. What it is shown is the
    window itself, captured by its number — not the whole screen, on which the
    window usually stands behind another. A window covered whole does not go on
    drawing, so it is brought out from under the others first — as long as the
    owner is away from the keyboard, else the look says so and shows nothing.
    Nothing is clicked and nothing is typed: a look is all this is.
    """
    app = read(config)["app"]
    shown, why = _shown(app, windows)
    if not shown:
        return {"ok": False, "error": why}
    pictures, why, _ = _grab(app, shown, lambda kind, text: None, screenshot)
    if pictures is None:
        return {"ok": False, "error": why}
    shots: list[dict[str, Any]] = []
    answers: list[str] = []
    for pane, data in zip(shown, pictures):
        answer = (vision or _ask_screen)(config, data, question)
        if not answer.get("ok"):
            return {"ok": False, "error": str(answer.get("error"))}
        answers.append(str(answer.get("text") or "").strip())
        shots.append({"number": pane["number"], "name": pane["name"], "data": data})
    return {"ok": True, "shots": shots, "text": "\n\n".join(piece for piece in answers if piece)}


def sweep_round(config: Mapping[str, Any], hand_over: Callable[[list[dict[str, str]]], dict[str, Any]] | None = None,
                screenshot: Callable[[int], bytes | None] | None = None,
                vision: Callable[..., dict[str, Any]] | None = None,
                stage: Callable[[str], None] | None = None,
                note: Callable[[str, str], None] | None = None,
                windows: Callable[[str], list[dict[str, Any]]] | None = None,
                press: Callable[[Mapping[str, Any], list[tuple[float, float]]], bool] | None = None,
                see: Callable[..., dict[str, Any]] | None = None,
                idle: Callable[[], float | None] | None = None,
                sleep: Callable[[float], None] = time.sleep,
                hand: Callable[[Mapping[str, Any]], tuple[str, str]] | None = None) -> dict[str, Any]:
    """One round: look, diff against what was last seen, and hand what is new to the team.

    The looking is a capture of each window the configured app shows on the
    screen (`windows` finds them, `screenshot` takes one by its number), read
    by the model. A window that is not there says so: the round fails with the
    reason, instead of reading a screen that does not hold the chat list. Nor
    is a picture that stood still read as now: a window covered whole is
    brought out first, and one exactly like the round before is not read.

    A message is news when its words are new, or when the unread count on its
    row grew — the same words may be said twice. Each conversation with news
    is then clicked into and read in full, as far as `press` — the finger on
    the cloud computer's window — may go: it takes a hand holding the owner's
    grant, and the owner to be away from the keyboard. `hand` says which hand
    there is — "(how, why not)" asked of it once a round; `see` is the eye that
    says which page the window shows, `idle` says how long the owner has been
    away, `sleep` is time passing; all of them the system's own unless given.

    `hand_over` is how what is new reaches the team — on the panel, it is said
    to the intake bot, as the owner would say it. It is given all of this
    round's new messages at once and answers `{"ok": True}` or
    `{"ok": False, "error": why}`; without it the round only reports. The state
    file keeps the newest message per group, so a round that failed midway
    does not read the same thing twice — except news that did not get through,
    which stays new for the next round.
    `stage` says where the round is, so the page can watch it. `note` is told each thing
    the round sees and does as `note(kind, text)` — and, while the screen is being read,
    each piece of the model's thinking and of its answer — for the page to show the
    round as it happens.
    """
    say = stage or (lambda word: None)
    tell = note or (lambda kind, text: None)
    with _locked:
        watch = read(config)
        groups = watch["groups"]
        if not groups:
            return {"ok": True, "groups": [], "new": [], "note": "没有配置要监控的群。"}
        app = watch["app"]
        # 哪只手能点、点不动是为什么，一轮只问一次，答案记在这一轮里；小助手只认这一个应用的窗口，没有别的手时才把它造出来、叫起来。
        maker = lambda config: (hand or cuahelper.ready)({**config, "touch_app": app})  # noqa: E731 - one line, used twice below
        grip = ("", "")
        if watch["deep"]:
            grip = maker(config)
            if grip[0] and cuahelper.locked():
                grip = ("", LOCKED)
        # 按压怎么送：先用之前管用的那种；按了没反应就换下一种，换过的记到状态文件里，下一轮直接用它。
        way = _way(config)
        # 走系统鼠标之前主人坐在哪里：指针在哪、哪个应用在前。这一轮的手收了，就放回去。
        seat = _Seat()

        def seated(touch: Callable[[], Any]) -> Any:
            try:
                return touch()
            finally:
                if seat.moved:
                    if seat.front and seat.front != int((shown[0] if shown else {}).get("pid") or 0):
                        cuahelper.give_front_back(seat.front, grip[0])
                    if seat.pointer:
                        cuahelper.move_pointer(seat.pointer)
                    seat.moved = False

        def step_up() -> bool:
            nonlocal way
            following = _next_way(way)
            if not following:
                return False
            way = following
            # 这一轮可能到不了收尾（比如退回列表就不读了）：换过的送法当场记下。
            _remember_way(config, way)
            tell("line", "按了没有反应：换一种送法再按——" + WAY_SAID[way] + "。")
            return True
        say("截屏…")
        shown, why = _shown(app, windows)
        if not shown:
            return {"ok": False, "error": why}
        def unread(why: str) -> dict[str, Any]:
            # 屏幕锁着时没读成：过五分钟还是锁着，等下一个节奏点。
            return {"ok": False, "error": why, **({"waits": True} if cuahelper.locked() else {})}

        shots, why, lifted = _grab(app, shown, tell, screenshot)
        if shots is None:
            return unread(why)
        # 两轮之间画面纹丝不动，就是它停着（云手机状态栏上的时间至少走过一分钟）：再提出来看一次，还一样就不读。
        before = _shot(config)
        if not lifted and before and time.time() - before["at"] >= SHOT_LEAST and _digest(shots) == before["digest"]:
            tell("line", "这一帧和上一轮一模一样，画面停着：把它提到前面再看一次…")
            shots, why, _ = _grab(app, shown, tell, screenshot, force=True)
            if shots is None:
                return unread(why)
        for shot in shots:
            tell("line", _screen(shot, app))
        seen = _seen(config)
        # What the baseline said before this round moved it: where a conversation handed over as the preview alone is to be read back to.
        was_seen = {str(group): dict(row) for group, row in seen.items() if isinstance(row, dict)}
        say("让模型读聊天列表…")
        readings: dict[str, Any] = {}
        for shot in shots:
            answer = _vision_read(config, shot, groups, note) if vision is None else vision(config, shot, groups)
            if not answer.get("ok"):
                return {"ok": False, "error": str(answer.get("error"))}
            for group in groups:
                # A group read in one window is read: the next one does not say it over.
                if group not in readings and isinstance((answer.get("read") or {}).get(group), dict):
                    readings[group] = answer["read"][group]
        found: dict[str, dict[str, Any]] = {}
        for group in groups:
            entry = readings.get(group)
            if isinstance(entry, dict) and str(entry.get("text") or "").strip():
                found[group] = {"who": str(entry.get("who") or "").strip(), "text": str(entry.get("text") or "").strip()}
                if _number(entry.get("unread")) is not None:
                    found[group]["unread"] = int(_number(entry["unread"]))  # type: ignore[arg-type]
                tell("line", _said(group, found[group]))
            else:
                tell("line", group + "：列表里没有")
        if not found:
            # 一个群都没读到：云电脑多半停在上一轮读到一半的会话里。退得回去就退，这一轮不读了。
            away, waits = seated(lambda: _back_to_list(config, shown[0], screenshot or _screenshot, tell, touch=watch["deep"], press=press, hand=grip, ask=see,
                                                        idle=idle, sleep=sleep, way=lambda: way, step=step_up, seat=seat))
            if away:
                return {"ok": False, "error": away, "waits": True} if waits else {"ok": False, "error": away}
        say("比对基线…")
        fresh: list[dict[str, Any]] = []
        for group, now in found.items():
            before = seen.get(group) or {}
            was, has = _number(before.get("unread")), _number(now.get("unread"))
            # 字变了是新消息；字没变、头像上的未读数涨了也是——同一句话会被说两遍。
            if now.get("text") and (not _same(now["text"], str(before.get("text") or ""))
                                    or (was is not None and has is not None and has > was)):
                fresh.append({"group": group, "who": now.get("who") or "", "text": now["text"], **({"unread": int(has)} if has is not None else {})})
        for entry in fresh:
            tell("line", "新消息 · " + _said(entry["group"], entry))
        touched = list(fresh)
        settled: set[str] = set()
        if fresh and watch["deep"]:
            seated(lambda: _read_deeper(config, shown[0], screenshot or _screenshot, fresh, seen, tell, say, press=press, hand=grip, ask=see, idle=idle,
                                        sleep=sleep, way=lambda: way, step=step_up, seat=seat))
            settled = {str(entry["group"]) for entry in fresh if entry.get("quiet")}
            fresh = [entry for entry in fresh if not entry.get("quiet")]
        if not fresh:
            tell("line", "没有新消息")
        made: list[str] = []
        trouble = ""
        if fresh and hand_over is not None:
            # What is new is handed over in one go: a bot answers one turn at a time, and a second message right behind the first would be turned away.
            try:
                answer = hand_over(fresh)
            except Exception as exc:  # noqa: BLE001 - news that could not be handed over waits for the next round; it is not lost
                answer = {"ok": False, "error": type(exc).__name__}
            if isinstance(answer, dict) and answer.get("ok"):
                made = [entry["group"] for entry in fresh]
                for entry in fresh:
                    tell("line", "交给采集 · " + _said(entry["group"], entry))
            else:
                trouble = str((answer.get("error") if isinstance(answer, dict) else "") or "采集没有收下")
                tell("fail", "没能交给采集：" + trouble.rstrip("。") + "。下一轮再交。")
        # A group whose news did not get through stays where it was in the baseline, so the next round reads it as new again.
        held = {entry["group"] for entry in fresh} if trouble else set()
        news = {entry["group"] for entry in fresh}
        # 点开过的会话，列表上的红点已经消了：基线里的未读数跟着走。
        counts = {str(entry["group"]): entry["unread"] for entry in touched if _number(entry.get("unread")) is not None}
        for group, now in found.items():
            if group in held:
                continue
            count = _number(counts.get(group, now.get("unread")))
            # Only news, once it is through, moves the baseline — and a reading that merely wobbled is not written over the first one, so the wobble does not add up.
            if group in news or group not in seen or group in settled:
                kept = {"who": now.get("who") or "", "text": now["text"]}
                if count is not None:
                    kept["unread"] = int(count)
                seen[group] = kept
            elif count is not None and count != _number((seen.get(group) or {}).get("unread")):
                # 字没变，未读数变了（主人在云手机上读了）：基线只跟着改未读数，不动字。
                seen[group] = {**seen[group], "unread": int(count)}
        # 只交了预览的会话在等一只点得进去的手——客户端的（见 read_full）；这一轮读了全文的、或点进去看过没有新消息的，不用等了。
        waiting = _waiting(botkeys.read_json(state_path(config)))
        read_now = {str(entry["group"]) for entry in touched if entry.get("more") or entry.get("quiet")}
        waiting = [row for row in waiting if str(row["group"]) not in read_now]
        if watch["deep"]:
            for entry in fresh:
                if entry["group"] in made and not entry.get("more"):
                    waiting = [row for row in waiting if str(row["group"]) != str(entry["group"])]
                    waiting.append({"group": str(entry["group"]), "who": str(entry.get("who") or ""), "text": str(entry.get("text") or ""),
                                    "after": str((was_seen.get(str(entry["group"])) or {}).get("text") or ""), "since": time.time()})
                    tell("line", WAIT_LEFT.format(group=entry["group"]))
        _keep(config, seen, {"digest": _digest(shots), "at": time.time()}, way=way, pending=waiting)
        result: dict[str, Any] = {"ok": True, "groups": groups, "read": found, "new": fresh, "made": made, "waiting": [str(row["group"]) for row in waiting]}
        if trouble:
            result["handover"] = trouble
        return result


def read_full(config: Mapping[str, Any], entry: Mapping[str, Any], hand_over: Callable[[list[dict[str, str]]], dict[str, Any]]) -> dict[str, Any]:
    """What a hand that could click into the cloud computer read in a conversation left waiting — the client's, come by the panel.

    It is handed over as the round would have handed it: the preview, and behind it the full text. Once the team has it,
    the conversation stops waiting, and its newest message as read is where the baseline stands — the next round does not
    hand the same words over again.
    """
    group = str(entry.get("group") or "").strip()
    said = {"group": group, "who": str(entry.get("who") or "").strip(), "text": str(entry.get("text") or "").strip(), "more": str(entry.get("more") or "").strip()}
    if not group or not said["more"]:
        return {"ok": False, "error": "要写清是哪个群、读到了什么。"}
    with _locked:
        if not any(str(row["group"]) == group for row in pending(config)):
            return {"ok": False, "error": f"「{group}」不在等读全文的会话里。"}
        answer = hand_over([said])
        if not (isinstance(answer, dict) and answer.get("ok")):
            return answer if isinstance(answer, dict) else {"ok": False, "error": "采集没有收下"}
        doc = botkeys.read_json(state_path(config))
        doc = dict(doc) if isinstance(doc, dict) else {}
        doc["pending"] = [row for row in _waiting(doc) if str(row["group"]) != group]
        if said["text"]:
            doc["groups"] = {**(doc.get("groups") if isinstance(doc.get("groups"), dict) else {}), group: {"who": said["who"], "text": said["text"], "unread": 0}}
        try:
            botkeys.write_json(state_path(config), doc)
        except OSError:
            pass
    return {"ok": True, "group": group}


# ---------------------------------------------------------------- the thread that lives with the panel

class Watcher:
    """A quiet thread on the panel: every so often, one round of watching."""

    def __init__(self, config_loader: Callable[[], dict[str, Any]], hand_over: Callable[[list[dict[str, str]]], dict[str, Any]],
                 round_fn: Callable[..., dict[str, Any]] | None = None):
        self._config_loader = config_loader
        self._hand_over = hand_over
        # 一轮怎么做：面板自己读屏幕的那一套（sweep_round），或交给别的程序去做的一轮（mcode 的 TUI）。
        self._round_fn = round_fn
        self._timer: threading.Timer | None = None
        self._stop = threading.Event()
        self.last: dict[str, Any] = {}
        self.running = False
        self.round_started_at = ""
        self.stage = ""
        self.next_at = 0.0
        # What the round — the one going on, or the last one — saw and thought, a line at a time.
        self.log: list[dict[str, str]] = []
        self.history: list[dict[str, Any]] = []

    def _note(self, kind: str, text: str) -> None:
        """One line of the round as it happens; the model's thinking and its answer grow in place, not a line per piece."""
        text = str(text or "")
        last = self.log[-1] if self.log else None
        if kind in ("think", "say") and last is not None and last["kind"] == kind:
            room = LOG_CHARS - len(last["text"])
            if room > 0:
                last["text"] += text[:room]
            return
        self.log.append({"t": _now(), "kind": kind, "text": text[:LOG_CHARS]})

    def start(self) -> None:
        self._stop.clear()
        self._schedule()

    def stop(self) -> None:
        self._stop.set()
        self.next_at = 0.0
        if self._timer is not None:
            self._timer.cancel()

    def reschedule(self) -> None:
        """The wait for the next round starts again, by the rhythm and the pause of the moment."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self._stop.is_set():
            self._schedule()

    def _schedule(self) -> None:
        """The next round by the rhythm of the band of the moment; a round that did not finish comes back sooner —
        unless what stopped it is a standing state (the owner at the keyboard, the screen locked, no hand), which
        retrying in five minutes will not change."""
        try:
            watch = read(self._config_loader())
            minutes = watch["rhythm"]["every"]
        except (OSError, KeyError, ValueError):
            watch, minutes = {}, DEFAULT_INTERVAL
        if self.last and not self.last.get("ok") and not self.last.get("waits"):
            minutes = min(minutes, RETRY_MINUTES)
        # 暂停时不定下一轮：页面上不再显示下一轮的时间；定时器照旧留着，恢复时重新排。
        self.next_at = 0.0 if watch.get("paused") else time.time() + minutes * 60
        self._timer = threading.Timer(minutes * 60, self._run)
        self._timer.daemon = True
        self._timer.start()

    def run_now(self, force: bool = False) -> dict[str, Any]:
        """One round by hand, on the caller's thread; the panel's page sees it as 巡检中 while it lasts."""
        config = self._config_loader()
        self.log = []
        self.running = True
        self.stage = "准备截屏…"
        self.round_started_at = _now()
        started = time.monotonic()

        def stage(word: str) -> None:
            self.stage = word
            self._note("stage", word)

        try:
            if self._round_fn is not None:
                result = self._round_fn(config, stage=stage, note=self._note, force=force)
            else:
                result = sweep_round(config, hand_over=self._hand_over, stage=stage, note=self._note)
        except Exception:  # noqa: BLE001 - a round that fails must not take the panel down
            traceback.print_exc()
            result = {"ok": False, "error": "巡检一轮出了错。"}
        finally:
            self.running = False
            self.stage = ""
        at = datetime.now().astimezone().strftime("%H:%M")
        seconds = round(time.monotonic() - started, 1)
        result.setdefault("at", at)
        result["seconds"] = seconds
        if not result.get("ok"):
            self._note("fail", "本轮没有跑完：" + str(result.get("error") or ""))
        elif result.get("note"):
            self._note("done", str(result["note"]))
        else:
            count, made = len(result.get("new") or []), len(result.get("made") or [])
            label = str(result.get("made_label") or "交给采集")
            self._note("done", f"本轮结束：新消息 {count} · {label} {made} 条 · {seconds:g} 秒")
        self.last = result
        self.history = [{"at": at, "ok": bool(result.get("ok")), "error": str(result.get("error") or result.get("handover") or ""),
                         "new": len(result.get("new") or []), "made": len(result.get("made") or []),
                         "groups": list(result.get("groups") or []), "seconds": seconds},
                        *self.history][:ROUNDS_KEPT]
        return result

    def _run(self) -> None:
        if self._stop.is_set():
            return
        try:
            paused = bool(read(self._config_loader()).get("paused"))
        except (OSError, KeyError, ValueError):
            paused = False
        # 暂停只停定时的这一轮；主人点的那一轮走 run_now，照跑。
        if not paused:
            self.run_now()
        self._schedule()
