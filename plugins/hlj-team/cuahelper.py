#!/usr/bin/env python3
"""The panel's own hand on the cloud computer's window, and the little app that lends it.

macOS lets no process work another app's window without its owner's say-so, and
the system gives that say-so per application: to whichever app it holds
responsible for the process that asks. The panel, started from whatever launched
it, has no name of its own there. So it brings one — a small app, "HLJ Computer
Use", made when it is first needed with the system's own tools and no compiler.
It stands in the list where the owner turns such things on, the way the
computer-use helpers of other tools do; it is the one thing of the panel's that
ever holds the grant.

What it does: it listens on a socket beside the panel and, asked, presses where
it is told — inside the cloud computer's window and nowhere else — or brings
that one window out from under the others, for a picture of it. Every place it
is given is checked against where that window stands on the screen before
anything is pressed; a place outside it, or another window, is refused. It
presses the left button only, one press or one drag at a time, and types
nothing, so it cannot send a message. It answers nobody but the owner's own
account, and it goes away when nobody has asked for a while.

Run as a program with `serve`, it is the helper itself, standing inside that
little app. Imported by the panel, it is the other side: the one that makes the
app if it is not there, starts it, asks whether it holds the grant, and sends it
presses, asks it to raise the window, and — a press through the system's
own mouse having made the cloud computer the front app — to put the app the
owner was in back in front. Where the panel's own process was given the
grant, it does these for itself and the helper is not needed.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import plistlib
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable, Mapping

APP = "HLJ Computer Use"
BUNDLE = "dev.hlj.cua-helper"
# The helper answers to nobody for this long: it goes away, and is started again when needed.
IDLE_EXIT = 30 * 60
LISTEN_WAIT = 5.0  # how long it waits for a request before looking whether it is time to go
LEAST_POINTS, MOST_POINTS = 1, 64
TAP_HOLD = 0.05  # a press held this long is a tap; held long, it opens a menu
DRAG_STEP = 0.02  # how far apart the places of a drag are sent
# The two ways a press can be sent, the quiet one first: "pid" straight to the cloud computer's own process, so the
# keyboard stays where it is; "hid" through the system's own mouse, which lands on whatever window stands topmost at
# that place — the cloud computer's window is brought to the front first, and it is made the front app by the press.
# A viewer that takes the first way is not disturbed at all; one that does not (无影云's does not) gets the second.
WAYS = ("pid", "hid")
EVENT_HOW = WAYS[0]
MOST_LINE = 64 * 1024
NO_TOOL = f"这台机器上没有 osacompile，造不出「{APP}」。"
NOT_MADE = f"没能造出「{APP}」。"
NOT_UP = f"「{APP}」没能起来。"
NOT_GRANTED = f"「{APP}」还没有控制权限：在「系统设置 → 隐私与安全 → 设备控制和数据访问」里把它打开。"
OUTSIDE = "要点的位置不在云电脑的窗口里。"
NOT_WINDOW = "那不是云电脑此刻在屏幕上的窗口。"
NOT_RAISED = "系统没有把云电脑的窗口提到前面。"
NOT_ON_TOP = "云电脑的窗口上面还压着别的窗口，没有点。"
NOT_FRONT = "系统没能把刚才在前面的应用放回前面。"


class _CFRange(ctypes.Structure):
    _fields_ = [("location", ctypes.c_long), ("length", ctypes.c_long)]


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


def _number(value: Any) -> float | None:
    """A number as sent — a number, or digits — and None for anything else."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value) if isinstance(value, (int, float, str)) else float("nan")
    except ValueError:
        return None
    return number if number == number and abs(number) != float("inf") else None


def _read(object: int) -> Any:
    """A Core Foundation object as Python can read it — the way the system writes it as a property list. None where it
    cannot be read. The object is left to the one who made it."""
    try:
        foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        foundation.CFPropertyListCreateData.restype = ctypes.c_void_p
        foundation.CFPropertyListCreateData.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long, ctypes.c_ulong, ctypes.c_void_p]
        foundation.CFDataGetLength.restype = ctypes.c_long
        foundation.CFDataGetLength.argtypes = [ctypes.c_void_p]
        foundation.CFDataGetBytes.argtypes = [ctypes.c_void_p, _CFRange, ctypes.c_void_p]
        foundation.CFRelease.argtypes = [ctypes.c_void_p]
        data = foundation.CFPropertyListCreateData(None, object, 100, 0, None)
        if not data:
            return None
        try:
            size = foundation.CFDataGetLength(data)
            buffer = ctypes.create_string_buffer(max(size, 1))
            if size > 0:
                foundation.CFDataGetBytes(data, _CFRange(0, size), buffer)
        finally:
            foundation.CFRelease(data)
        if size <= 0:
            return None
        try:
            return plistlib.loads(buffer.raw)
        except Exception:  # noqa: BLE001 - what cannot be read is the same as not there
            return None
    except (OSError, AttributeError, ValueError):
        return None


def listed() -> list[Any]:
    """Every window the system lists, the front ones first — through ctypes, so the panel stays on the
    standard library. None of them on a system that has not got the interfaces."""
    try:
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        graphics.CGWindowListCopyWindowInfo.restype = ctypes.c_void_p
        graphics.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        foundation.CFRelease.argtypes = [ctypes.c_void_p]
        listed_windows = graphics.CGWindowListCopyWindowInfo(0, 0)
    except OSError:
        return []
    if not listed_windows:
        return []
    try:
        rows = _read(listed_windows)
    finally:
        foundation.CFRelease(listed_windows)
    return rows if isinstance(rows, list) else []


def _session() -> Any:
    """What the system says of the owner's session, as a dictionary; None where it will not say."""
    try:
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        graphics.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
        foundation.CFRelease.argtypes = [ctypes.c_void_p]
        copied = graphics.CGSessionCopyCurrentDictionary()
    except OSError:
        return None
    if not copied:
        return None
    try:
        return _read(copied)
    finally:
        foundation.CFRelease(copied)


def locked(session: Any = None) -> bool:
    """Whether the screen is locked. Nothing can be pressed then, whatever the hand: the lock screen stands over
    every window, and a press through the system's own mouse would land on it. Where the system will not say,
    taken as locked."""
    if session is None:
        session = _session()
    return not isinstance(session, dict) or bool(session.get("CGSSessionScreenIsLocked"))


def windows(app: str) -> list[dict[str, Any]]:
    """The windows of `app` that are on the screen now: their numbers, whose they are and where they stand."""
    found: list[dict[str, Any]] = []
    for row in listed():
        if not isinstance(row, dict) or str(row.get("kCGWindowOwnerName") or "") != app or not row.get("kCGWindowIsOnscreen"):
            continue
        bounds = row.get("kCGWindowBounds") if isinstance(row.get("kCGWindowBounds"), dict) else {}
        try:
            left, top = float(bounds.get("X") or 0), float(bounds.get("Y") or 0)
            width, height = float(bounds.get("Width") or 0), float(bounds.get("Height") or 0)
        except (TypeError, ValueError):
            continue
        if width > 0 and height > 0:
            found.append({"number": int(row.get("kCGWindowNumber") or 0), "pid": int(row.get("kCGWindowOwnerPID") or 0),
                          "box": (left, top, left + width, top + height)})
    return found


def front_app(windows: list[Any] | None = None) -> int:
    """The app whose ordinary window stands frontmost — the one the owner is in; 0 where none does."""
    for row in windows if windows is not None else listed():
        if not isinstance(row, dict) or not row.get("kCGWindowIsOnscreen") or int(row.get("kCGWindowLayer") or 0) != 0:
            continue
        bounds = row.get("kCGWindowBounds") if isinstance(row.get("kCGWindowBounds"), dict) else {}
        try:
            if float(bounds.get("Width") or 0) > 1 and float(bounds.get("Height") or 0) > 1:
                return int(row.get("kCGWindowOwnerPID") or 0)
        except (TypeError, ValueError):
            continue
    return 0


def pointer() -> tuple[float, float] | None:
    """Where the pointer stands on the screen, or None."""
    try:
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        graphics.CGEventCreate.restype = ctypes.c_void_p
        graphics.CGEventCreate.argtypes = [ctypes.c_void_p]
        graphics.CGEventGetLocation.restype = _Point
        graphics.CGEventGetLocation.argtypes = [ctypes.c_void_p]
        foundation.CFRelease.argtypes = [ctypes.c_void_p]
        event = graphics.CGEventCreate(None)
        if not event:
            return None
        try:
            place = graphics.CGEventGetLocation(event)
        finally:
            foundation.CFRelease(event)
        x, y = float(place.x), float(place.y)
        return (x, y) if x == x and y == y else None
    except (OSError, AttributeError, ValueError):
        return None


def move_pointer(place: tuple[float, float]) -> bool:
    """The pointer put where it stood before — it touches nothing there: no event comes of it."""
    try:
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        graphics.CGWarpMouseCursorPosition.argtypes = [_Point]
        return graphics.CGWarpMouseCursorPosition(_Point(place[0], place[1])) == 0
    except (OSError, AttributeError, ValueError):
        return False


def activate(pid: int) -> bool:
    """The app `pid` made the front one again, where a press through the system's own mouse made another app
    that — so the owner, coming back, finds the keyboard where they left it. It takes the grant."""
    try:
        access = _access()
        strings = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        if access is None or pid <= 0 or not trusted():
            return False
        access.AXUIElementCreateApplication.restype = ctypes.c_void_p
        access.AXUIElementCreateApplication.argtypes = [ctypes.c_int32]
        access.AXUIElementSetAttributeValue.restype = ctypes.c_int32
        access.AXUIElementSetAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        strings.CFStringCreateWithCString.restype = ctypes.c_void_p
        strings.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        strings.CFRelease.argtypes = [ctypes.c_void_p]
        name = strings.CFStringCreateWithCString(None, b"AXFrontmost", 0x08000100)  # kCFStringEncodingUTF8
        try:
            # kAXErrorSuccess is 0; the value is the system's own true.
            return access.AXUIElementSetAttributeValue(access.AXUIElementCreateApplication(pid), name, _true(strings)) == 0
        finally:
            strings.CFRelease(name)
    except (OSError, AttributeError, ValueError, TypeError):
        return False


def on_top(pid: int, point: tuple[float, float]) -> bool:
    """Whether the window on top of the screen at `point` is the process `pid`'s. The list is front first: the first
    window standing there is the one a press through the system's own mouse would land on."""
    for row in listed():
        if not isinstance(row, dict) or not row.get("kCGWindowIsOnscreen"):
            continue
        bounds = row.get("kCGWindowBounds") if isinstance(row.get("kCGWindowBounds"), dict) else {}
        try:
            left, top = float(bounds.get("X") or 0), float(bounds.get("Y") or 0)
            right, bottom = left + float(bounds.get("Width") or 0), top + float(bounds.get("Height") or 0)
        except (TypeError, ValueError):
            continue
        if right - left > 1 and bottom - top > 1 and left <= point[0] <= right and top <= point[1] <= bottom:
            return int(row.get("kCGWindowOwnerPID") or 0) == pid
    return False


def _access() -> ctypes.CDLL | None:
    for name in ("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices",
                 "/System/Library/Frameworks/ApplicationServices.framework/Frameworks/HIServices.framework/HIServices"):
        with suppress(OSError):
            return ctypes.CDLL(name)
    return None


def trusted() -> bool:
    """Whether the owner has let this process work the interface of other apps — as the system holds an app
    responsible for it; False wherever the system will not say."""
    try:
        access = _access()
        if access is None:
            return False
        access.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(access.AXIsProcessTrusted())
    except (OSError, AttributeError):
        return False


class _KeyCallbacks(ctypes.Structure):
    """The system's own way of holding and comparing the keys of a dictionary (CFDictionaryKeyCallBacks): a version and five functions."""
    _fields_ = [(name, ctypes.c_void_p) for name in ("version", "retain", "release", "copyDescription", "equal", "hash")]


class _ValueCallbacks(ctypes.Structure):
    """The same for its values (CFDictionaryValueCallBacks): a version and four functions."""
    _fields_ = [(name, ctypes.c_void_p) for name in ("version", "retain", "release", "copyDescription", "equal")]


def _true(strings: Any) -> int:
    """The system's own "true" as a Core Foundation object (kCFBooleanTrue): a pointer the system keeps."""
    return int(ctypes.c_void_p.in_dll(strings, "kCFBooleanTrue").value or 0)


def _callbacks(strings: Any, name: str) -> Any:
    """Where the system keeps the ways of a dictionary whose keys and values are its own objects."""
    table = {"kCFTypeDictionaryKeyCallBacks": _KeyCallbacks, "kCFTypeDictionaryValueCallBacks": _ValueCallbacks}
    return ctypes.byref(table[name].in_dll(strings, name))


def ask_for_grant(strings: Any = None, access: Any = None, true: Callable[[Any], int] = _true,
                  callbacks: Callable[[Any, str], Any] = _callbacks) -> None:
    """Have the system ask the owner, once, whether this app may control the interface — the option is the system's
    own "true" in a dictionary made the system's own way; a dictionary thrown together from raw pointers is not
    one it can read, and asking with it brings the helper down."""
    try:
        access = _access() if access is None else access
        strings = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation") if strings is None else strings
        if access is None:
            return
        strings.CFStringCreateWithCString.restype = ctypes.c_void_p
        strings.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        strings.CFDictionaryCreate.restype = ctypes.c_void_p
        strings.CFDictionaryCreate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
        strings.CFRelease.argtypes = [ctypes.c_void_p]
        access.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
        access.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
        # The option's name is these very words; the system's own constants for it are not to be had by name.
        key = strings.CFStringCreateWithCString(None, b"AXTrustedCheckOptionPrompt", 0x08000100)  # kCFStringEncodingUTF8
        keys, values = (ctypes.c_void_p * 1)(), (ctypes.c_void_p * 1)()
        keys[0], values[0] = key, true(strings)
        options = strings.CFDictionaryCreate(None, keys, values, 1, callbacks(strings, "kCFTypeDictionaryKeyCallBacks"),
                                             callbacks(strings, "kCFTypeDictionaryValueCallBacks"))
        access.AXIsProcessTrustedWithOptions(options)
        strings.CFRelease(options)
        strings.CFRelease(key)
    except (OSError, AttributeError, ValueError, TypeError):
        pass


def post(pid: int, path: list[tuple[float, float]], how: str = EVENT_HOW, window: int = 0) -> bool:
    """A finger in the cloud computer's window — down at the first place of `path`, through the rest, up at the last. One
    place is a tap. Sent "pid", straight to that app, so the keyboard stays with whoever has it — with the window it is
    meant for (`window`) named in the event, for sent that way an event names none by itself; sent "hid", through the
    system's own mouse, which only lands in the cloud computer's window where that window was brought to the front
    first. It takes the grant; where it was not given, nothing moves and this says False by what the system answers,
    not by what it did."""
    if pid <= 0 or not path or not trusted():
        return False
    try:
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        graphics.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        graphics.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, _Point, ctypes.c_uint32]
        graphics.CGEventSetIntegerValueField.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int64]
        graphics.CGEventPostToPid.argtypes = [ctypes.c_int32, ctypes.c_void_p]
        graphics.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        foundation.CFRelease.argtypes = [ctypes.c_void_p]

        def send(kind: int, x: float, y: float) -> None:
            made = graphics.CGEventCreateMouseEvent(None, kind, _Point(x, y), 0)  # the left button
            graphics.CGEventSetIntegerValueField(made, 1, 1)  # kCGMouseEventClickState
            if how == "hid":
                graphics.CGEventPost(0, made)  # kCGHIDEventTap: through the system's own mouse, and the window comes to the front
            else:
                if window > 0:
                    graphics.CGEventSetIntegerValueField(made, 91, window)  # kCGMouseEventWindowUnderMousePointer
                    graphics.CGEventSetIntegerValueField(made, 92, window)  # kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent
                graphics.CGEventPostToPid(pid, made)
            foundation.CFRelease(made)

        x, y = path[0]
        send(1, x, y)  # kCGEventLeftMouseDown
        if len(path) == 1:
            time.sleep(TAP_HOLD)
        for x, y in path[1:]:
            time.sleep(DRAG_STEP)
            send(6, x, y)  # kCGEventLeftMouseDragged
        send(2, x, y)  # kCGEventLeftMouseUp
        return True
    except (OSError, AttributeError, ValueError):
        return False


class _Extent(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


def lift(pid: int, box: tuple[float, float, float, float] | None) -> str:
    """The app's window standing at `box` brought to the front through the accessibility interface: the
    keyboard stays with whoever had it. It takes the grant; without it nothing moves and this says "".

    The window is told from the other windows of its app by where it stands and how big it is.
    """
    try:
        access = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        strings = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        access.AXIsProcessTrusted.restype = ctypes.c_bool
        if not access.AXIsProcessTrusted() or box is None:
            return ""
        access.AXUIElementCreateApplication.restype = ctypes.c_void_p
        access.AXUIElementCreateApplication.argtypes = [ctypes.c_int32]
        access.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
        access.AXUIElementCopyAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        access.AXValueGetValue.restype = ctypes.c_bool
        access.AXValueGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p]
        access.AXUIElementPerformAction.restype = ctypes.c_int32
        access.AXUIElementPerformAction.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        access.CFArrayGetCount.restype = ctypes.c_long
        access.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        access.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        access.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        strings.CFStringCreateWithCString.restype = ctypes.c_void_p
        strings.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]

        def named(text: str) -> int:
            # The interface's attribute and action names are these very words; the system's own constants for them are not to be had by name.
            return strings.CFStringCreateWithCString(None, text.encode("ascii"), 0x08000100)  # kCFStringEncodingUTF8

        def value(element: int, attribute: str) -> int:
            out = ctypes.c_void_p()
            if access.AXUIElementCopyAttributeValue(element, named(attribute), ctypes.byref(out)) != 0:
                return 0
            return out.value or 0

        def frame(window: int) -> tuple[float, float, float, float] | None:
            place, extent = _Point(), _Extent()
            # kAXValueCGPointType is 1 and kAXValueCGSizeType is 2.
            if not access.AXValueGetValue(value(window, "AXPosition"), 1, ctypes.byref(place)):
                return None
            if not access.AXValueGetValue(value(window, "AXSize"), 2, ctypes.byref(extent)):
                return None
            return place.x, place.y, place.x + extent.width, place.y + extent.height

        windows = value(access.AXUIElementCreateApplication(pid), "AXWindows")
        for index in range(access.CFArrayGetCount(windows)):
            window = access.CFArrayGetValueAtIndex(windows, index)
            standing = frame(window)
            if standing is not None and all(abs(have - want) <= 2 for have, want in zip(standing, box)):
                # kAXErrorSuccess is 0.
                return "辅助功能" if access.AXUIElementPerformAction(window, named("AXRaise")) == 0 else ""
    except (OSError, ValueError, AttributeError):
        return ""
    return ""


# ---------------------------------------------------------------- the helper's side of the socket

def _points(raw: Any) -> list[tuple[float, float]] | None:
    """The places to press, as sent: one to a few dozen pairs of numbers; None for anything else."""
    if not isinstance(raw, list) or not LEAST_POINTS <= len(raw) <= MOST_POINTS:
        return None
    points: list[tuple[float, float]] = []
    for pair in raw:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or _number(pair[0]) is None or _number(pair[1]) is None:
            return None
        points.append((float(pair[0]), float(pair[1])))
    return points


def take(request: Mapping[str, Any], app: str, press: Callable[[int, list[tuple[float, float]], str, int], bool] | None = None,
         grant: Callable[[], bool] | None = None, panes: Callable[[str], list[dict[str, Any]]] | None = None,
         prompt: Callable[[], None] | None = None, bring: Callable[[int, Any], str] | None = None,
         topmost: Callable[[int, tuple[float, float]], bool] | None = None, rouse: Callable[[int], bool] | None = None) -> dict[str, Any]:
    """One request as the helper takes it — all of its judgment is here, apart from what the system says.

    `status` says whether it holds the grant and which windows of `app` are on
    the screen; asked to (`ask`), it has the system put its question to the
    owner — the system asks once. `press` is one press or one drag, and
    `raise` brings a window to the front, and only the cloud computer's window:
    it must be `app`'s and on the screen, and every place given must be inside
    it. Without the grant nothing is pressed and nothing moves. A press sent
    "hid", through the system's own mouse, is taken only where that window was
    brought to the front and stands on top at the place pressed — it lands on
    the topmost window there.

    `front` makes an app the front one again, for a press through the system's
    mouse having made the cloud computer that.

    What stands for the system — `press`, `grant`, `panes`, `prompt`, `bring`,
    `topmost`, `rouse` — is the system's own unless given.
    """
    press, grant, panes, prompt, bring, topmost = press or post, grant or trusted, panes or windows, prompt or ask_for_grant, bring or lift, topmost or on_top
    rouse = rouse or activate
    method = str(request.get("method") or "")
    if method == "status":
        granted = bool(grant())
        if not granted and request.get("ask"):
            prompt()
        return {"ok": True, "granted": granted, "app": app, "windows": [pane["number"] for pane in panes(app)]}
    if method == "front":
        # 走系统鼠标的按压会把云电脑变成最前面的应用：把之前在前面的那个放回去。
        target = _number(request.get("pid"))
        if target is None or target != int(target) or target <= 0:
            return {"ok": False, "error": "bad_request", "message": "要放回前面的应用写得不对。"}
        if not grant():
            return {"ok": False, "error": "not_granted", "message": NOT_GRANTED}
        return {"ok": True} if rouse(int(target)) else {"ok": False, "error": "not_front", "message": NOT_FRONT}
    if method not in ("press", "raise"):
        return {"ok": False, "error": "unknown", "message": "这个小助手只会 status、press、raise 和 front。"}
    number = _number(request.get("window"))
    if number is None or number != int(number):
        return {"ok": False, "error": "bad_request", "message": "要点的窗口写得不对。"}
    pane = next((row for row in panes(app) if row["number"] == int(number)), None)
    if pane is None:
        return {"ok": False, "error": "not_window", "message": NOT_WINDOW}
    if not grant():
        return {"ok": False, "error": "not_granted", "message": NOT_GRANTED}
    if method == "raise":
        how = bring(pane["pid"], pane["box"])
        return {"ok": True, "how": how} if how else {"ok": False, "error": "not_raised", "message": NOT_RAISED}
    points = _points(request.get("path"))
    if points is None:
        return {"ok": False, "error": "bad_request", "message": "要点的位置写得不对。"}
    left, top, right, bottom = pane["box"]
    if any(not (left - 0.5 <= x <= right + 0.5 and top - 0.5 <= y <= bottom + 0.5) for x, y in points):
        return {"ok": False, "error": "outside", "message": OUTSIDE}
    how = str(request.get("how") or EVENT_HOW)
    how = how if how in WAYS else EVENT_HOW
    if how == "hid":
        if not bring(pane["pid"], pane["box"]):
            return {"ok": False, "error": "not_raised", "message": NOT_RAISED}
        if not all(topmost(pane["pid"], place) for place in [points[0]] + (points[-1:] if len(points) > 1 else [])):
            return {"ok": False, "error": "not_on_top", "message": NOT_ON_TOP}
    return {"ok": True} if press(pane["pid"], points, how, pane["number"]) \
        else {"ok": False, "error": "not_pressed", "message": "系统没有把这次按压送到云电脑。"}


def _same_account(connection: socket.socket) -> bool:
    """Whether the one who connected is this owner's own account, as the system says of the socket."""
    try:
        libc = ctypes.CDLL(None)
        libc.getpeereid.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)]
    except (OSError, AttributeError):
        return True
    uid, gid = ctypes.c_uint32(), ctypes.c_uint32()
    try:
        if libc.getpeereid(connection.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0:
            return False
    except OSError:
        return False
    return uid.value == os.getuid()


def _reply(connection: socket.socket, app: str) -> dict[str, Any]:
    """The answer to the one line that came in: what the helper makes of the request — or that the line could not be read."""
    data = b""
    with suppress(socket.timeout, OSError):
        while not data.endswith(b"\n") and len(data) < MOST_LINE:
            chunk = connection.recv(4096)
            if not chunk:
                break
            data += chunk
    answer: dict[str, Any] = {"ok": False, "error": "bad_request", "message": "这一句读不懂。"}
    with suppress(ValueError, TypeError):
        request = json.loads(data.decode("utf-8"))
        if isinstance(request, dict):
            answer = take(request, app)
    return answer


def serve(path: str, app: str) -> None:
    """The helper's whole life: listen on `path`, take what the owner's own account sends, and go away when
    nobody has asked for a while. If another helper already holds the socket, this one steps aside."""
    target = Path(path)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.exists():
        with suppress(OSError):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(1)
                probe.connect(str(target))
            return  # another helper is already there
        with suppress(OSError):
            target.unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(target))
    os.chmod(str(target), 0o600)
    server.listen(4)
    server.settimeout(LISTEN_WAIT)
    idle_since = time.monotonic()
    try:
        while time.monotonic() - idle_since < IDLE_EXIT:
            try:
                connection, _ = server.accept()
            except socket.timeout:
                continue
            idle_since = time.monotonic()
            try:
                connection.settimeout(15)
                if _same_account(connection):
                    with suppress(OSError):
                        connection.sendall(json.dumps(_reply(connection, app), ensure_ascii=False).encode("utf-8") + b"\n")
            except OSError:
                pass
            finally:
                with suppress(OSError):
                    connection.close()
    finally:
        with suppress(OSError):
            server.close()
        with suppress(OSError):
            target.unlink()


# ---------------------------------------------------------------- the panel's side of it

def socket_path() -> Path:
    return Path(tempfile.gettempdir()) / f"hlj-cua-{os.getuid()}" / "hand.sock"


def app_path(config: Mapping[str, Any]) -> Path:
    return Path(config["data_dir"]) / "tools" / f"{APP}.app"


def call(request: Mapping[str, Any], timeout: float = 10.0) -> dict[str, Any] | None:
    """One request to the helper; None when it does not answer."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect(str(socket_path()))
            connection.sendall(json.dumps(request).encode("utf-8") + b"\n")
            data = b""
            while not data.endswith(b"\n") and len(data) < 1 << 20:
                chunk = connection.recv(65536)
                if not chunk:
                    break
                data += chunk
    except (OSError, ValueError):
        return None
    try:
        answer = json.loads(data.decode("utf-8"))
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def give_front_back(pid: int, how: str) -> bool:
    """The app that was in front before a press through the system's mouse, made the front one again — by the
    panel's own process where it holds the grant, else by the helper."""
    if pid <= 0:
        return False
    if how == "helper":
        return bool((call({"method": "front", "pid": int(pid)}, 15.0) or {}).get("ok"))
    return activate(int(pid))


def status(timeout: float = 10.0, ask: bool = False) -> dict[str, Any] | None:
    """What the helper says of itself: whether it holds the grant and which windows are on the screen; None when it is not there."""
    return call({"method": "status", "ask": bool(ask)}, timeout)


def press(window: int, path: list[tuple[float, float]], how: str = WAYS[0], timeout: float = 15.0) -> dict[str, Any] | None:
    return call({"method": "press", "window": int(window), "path": [[round(x, 3), round(y, 3)] for x, y in path], "how": how}, timeout)


def peek(config: Mapping[str, Any]) -> dict[str, Any]:
    """What is so far, without making or starting anything: is the app there, is it up, does it hold the grant."""
    state: dict[str, Any] = {"installed": (app_path(config) / "Contents" / "MacOS").is_dir(), "running": False, "granted": None}
    if trusted():
        state["granted"] = True  # the panel's own process holds it: no helper is needed
        return state
    answer = status(2.0)
    if answer is not None:
        state["running"] = True
        state["granted"] = bool(answer.get("granted"))
    return state


def _script_literal(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _applescript(command: str) -> str:
    # `do shell script` gives up after two minutes unless told to wait; the helper is meant to stand for hours.
    # Should the helper fail, the applet says nothing about it on the screen and goes away all the same — an applet that
    # stopped on an error stays open, and a fresh one could not be started in its place.
    return ("on run\n\ttry\n\t\twith timeout of 86400 seconds\n\t\t\tdo shell script " + _script_literal(command)
            + "\n\t\tend timeout\n\tend try\n\tquit\nend run\n")


def _command(config: Mapping[str, Any], target: Path) -> str:
    log = Path(config["data_dir"]) / "logs" / "hand.log"
    program = target / "Contents" / "Resources" / "hand.py"
    return " ".join([shlex.quote(sys.executable or "python3"), shlex.quote(str(program)), "serve",
                     "--socket", shlex.quote(str(socket_path())), "--app", shlex.quote(str(config.get("touch_app") or "云电脑")),
                     ">>", shlex.quote(str(log)), "2>&1"])


def _stamp(config: Mapping[str, Any]) -> str:
    """What the little app is made of: this file, the Python that runs it and the app whose window it may touch.
    When any changes, the app is made again."""
    source = Path(__file__).read_bytes() if Path(__file__).exists() else b""
    return hashlib.sha256(source + (sys.executable or "").encode("utf-8") + str(config.get("touch_app") or "云电脑").encode("utf-8")).hexdigest()


def install(config: Mapping[str, Any]) -> str:
    """Make the little app where it is not, or where it is not made of this; "" when it stands, why not otherwise.

    Made again, the app is another app to the system, and the owner's grant has
    to be given again — so it is made again only when what it is made of changed.
    """
    target = app_path(config)
    stamp = target / "Contents" / "Resources" / "hand.stamp"
    with suppress(OSError, UnicodeDecodeError):
        if stamp.read_text("ascii") == _stamp(config):
            return ""
    if not shutil.which("osacompile"):
        return NO_TOOL
    target.parent.mkdir(parents=True, exist_ok=True)
    # osacompile makes an app only out of a name ending in .app; while it is being made, it is hidden and marked as such.
    building = target.with_name(f"{target.stem}.making-{os.getpid()}.app")
    for stale in target.parent.glob(f"{target.stem}.making-*.app"):  # one left by a panel that went away while making it
        with suppress(OSError):
            shutil.rmtree(stale)
    try:
        source = building.with_suffix(".applescript")
        source.write_text(_applescript(_command(config, target)), "utf-8")
        made = subprocess.run(["osacompile", "-o", str(building), str(source)], capture_output=True, text=True, timeout=60)
        if made.returncode != 0 or not (building / "Contents" / "MacOS" / "applet").exists():
            return NOT_MADE
        info = building / "Contents" / "Info.plist"
        doc = plistlib.loads(info.read_bytes())
        doc.update({"CFBundleIdentifier": BUNDLE, "CFBundleName": APP, "CFBundleDisplayName": APP, "LSUIElement": True})
        info.write_bytes(plistlib.dumps(doc))
        resources = building / "Contents" / "Resources"
        shutil.copyfile(Path(__file__).resolve(), resources / "hand.py")
        (resources / "hand.stamp").write_text(_stamp(config), "ascii")
        if shutil.which("codesign"):
            # The app was changed after it was made; its seal has to be made again, or the system will not trust the grant to it.
            subprocess.run(["codesign", "--force", "--sign", "-", "--identifier", BUNDLE, str(building)], capture_output=True, timeout=60)
        if target.exists():
            shutil.rmtree(target)
        os.rename(building, target)
    except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException):
        return NOT_MADE
    finally:
        with suppress(OSError):
            shutil.rmtree(building)
        with suppress(OSError):
            source.unlink()
    return ""


def start(config: Mapping[str, Any]) -> str:
    """Have the system start the little app — as an app of its own, so that the grant it is given is its own."""
    target = app_path(config)
    try:
        subprocess.run(["open", "-g", "-a", str(target)], capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return NOT_UP
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if status(2.0) is not None:
            return ""
        time.sleep(0.3)
    return NOT_UP


def ensure(config: Mapping[str, Any]) -> str:
    """The helper up and answering; "" when it is, and why not when it is not."""
    if status(2.0) is not None:
        return ""
    why = install(config)
    return start(config) if not why else why


def ready(config: Mapping[str, Any]) -> tuple[str, str]:
    """Which hand presses for the panel, and why not when none can.

    "system" where the panel's own process was given the grant; "helper" where
    the little app stands and holds it; "" and the reason otherwise — the news
    then goes on as the preview alone. Nothing is pressed here: a helper that is
    not up is started, and one that was never made is made.
    """
    if trusted():
        return "system", ""
    why = ensure(config)
    if why:
        return "", why
    answer = status(ask=True) or {}  # the one place the system is asked to put its question to the owner
    if answer.get("granted"):
        return "helper", ""
    return "", str(answer.get("message") or NOT_GRANTED)


if __name__ == "__main__" and len(sys.argv) >= 2 and sys.argv[1] == "serve":
    import argparse

    parser = argparse.ArgumentParser(description="The panel's hand: serve presses inside one app's window.")
    parser.add_argument("serve", nargs="?")
    parser.add_argument("--socket", default=str(socket_path()))
    parser.add_argument("--app", default="云电脑")
    serve(parser.parse_args().socket, parser.parse_args().app)
