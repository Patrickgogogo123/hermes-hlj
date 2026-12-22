#!/usr/bin/env python3
"""面板自带的小助手「HLJ Computer Use」：只肯在云电脑的窗口里点、拖、提窗口，别的窗口、窗外的地方一律不碰；
面板这一侧会把它造出来、叫起来、问它有没有控制权限，再把巡检的手交给它。"""

from __future__ import annotations

import json
import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import cuahelper  # noqa: E402

APP = "云电脑"
# 云电脑此刻在屏幕上的窗口，和别的应用的另一个窗口，都按系统报出来的样子。
CLOUD = {"number": 1680, "pid": 29638, "box": (893.0, 82.0, 1319.0, 869.0)}
ELSEWHERE = {"number": 77, "pid": 4242, "box": (0.0, 0.0, 400.0, 300.0)}
TAP = [[1000.0, 500.0]]
SWIPE = [[1106.0, 570.0], [1106.0, 400.0]]
NOWHERE: dict[str, Any] = {"data_dir": Path("/nowhere"), "triage_providers": {}, "values": {}}

# osacompile 和 codesign 的替身：只搭出一个 applet 的样子来，把它收到的脚本原样存着。
FAKE_OSACOMPILE = """#!/bin/sh
out= src=
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    -*) shift ;;
    *) src="$1"; shift ;;
  esac
done
[ -n "$HLJ_FAKE_FAIL" ] && exit 1
rm -rf "$out"
mkdir -p "$out/Contents/MacOS" "$out/Contents/Resources"
: > "$out/Contents/MacOS/applet"
cat > "$out/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.apple.ScriptEditor.id.scratch</string>
<key>CFBundleName</key><string>scratch</string></dict></plist>
EOF
cp "$src" "$out/Contents/Resources/source.applescript"
echo "osacompile $out" >> "$HLJ_FAKE_LOG"
"""
FAKE_CODESIGN = """#!/bin/sh
echo "codesign $*" >> "$HLJ_FAKE_LOG"
"""


def home(tmp: Path) -> dict:
    (tmp / "hlj-team" / "logs").mkdir(parents=True, exist_ok=True)
    return {"data_dir": tmp / "hlj-team", "triage_providers": {}, "values": {}}


class TakeTest(unittest.TestCase):
    """小助手收到一句话怎么判：只认云电脑此刻在屏幕上的窗口，只点窗口里面，没有控制权限什么都不动。"""

    def setUp(self) -> None:
        self.pressed: list[tuple[int, list, str]] = []
        self.lifted: list[tuple[int, Any]] = []
        self.topped: list[tuple[int, tuple[float, float]]] = []
        self.prompts = 0

    def take(self, request: dict, granted: bool = True, topmost: Any = None) -> dict:
        def press(pid: int, points: list, how: str, window: int) -> bool:
            self.pressed.append((pid, points, how, window))
            return True

        return cuahelper.take(request, APP, press=press, grant=lambda: granted, panes=lambda app: [CLOUD],
                              prompt=lambda: setattr(self, "prompts", self.prompts + 1), bring=lambda pid, box: self.lifted.append((pid, box)) or "辅助功能",
                              topmost=topmost or (lambda pid, place: self.topped.append((pid, place)) or True))

    def test_status_says_whether_it_holds_the_grant_and_which_windows_are_there_and_asks_only_when_told(self) -> None:
        self.assertEqual(self.take({"method": "status"}), {"ok": True, "granted": True, "app": APP, "windows": [1680]})
        self.assertEqual(self.take({"method": "status"}, granted=False), {"ok": True, "granted": False, "app": APP, "windows": [1680]})
        # Not told to have the system ask: it does not; told: once.
        self.assertEqual(self.prompts, 0)
        self.take({"method": "status", "ask": True}, granted=False)
        self.assertEqual(self.prompts, 1)
        self.take({"method": "status", "ask": True})
        self.assertEqual(self.prompts, 1)

    def test_it_knows_only_status_press_and_raise(self) -> None:
        for request in ({}, {"method": "type", "text": "在群里发一句"}, {"method": "key"}, {"method": "open", "app": "别的应用"}):
            self.assertEqual(self.take(request), {"ok": False, "error": "unknown", "message": "这个小助手只会 status、press、raise 和 front。"})
        self.assertEqual((self.pressed, self.lifted), ([], []))

    def test_the_app_that_was_in_front_is_put_back_in_front_on_request_and_nothing_else_is_done_with_apps(self) -> None:
        roused: list[int] = []
        front = {"method": "front", "pid": 4242}
        self.assertEqual(cuahelper.take(front, APP, grant=lambda: True, rouse=lambda pid: roused.append(pid) or True), {"ok": True})
        self.assertEqual(roused, [4242])
        # The system not doing it: said so.
        self.assertEqual(cuahelper.take(front, APP, grant=lambda: True, rouse=lambda pid: False), {"ok": False, "error": "not_front", "message": cuahelper.NOT_FRONT})
        self.assertEqual(cuahelper.take(front, APP, grant=lambda: False, rouse=lambda pid: self.fail("asked")), {"ok": False, "error": "not_granted", "message": cuahelper.NOT_GRANTED})
        for bad in ({"method": "front"}, {**front, "pid": 0}, {**front, "pid": -1}, {**front, "pid": "app"}, {**front, "pid": 42.5}):
            self.assertEqual(cuahelper.take(bad, APP, grant=lambda: True, rouse=lambda pid: self.fail("asked")), {"ok": False, "error": "bad_request", "message": "要放回前面的应用写得不对。"}, bad)

    def test_press_is_taken_for_the_cloud_computer_s_window_on_the_screen_and_no_other(self) -> None:
        self.assertEqual(self.take({"method": "press", "window": ELSEWHERE["number"], "path": TAP}), {"ok": False, "error": "not_window", "message": cuahelper.NOT_WINDOW})
        for window in (None, "abc", 1680.5, [1680], True):
            self.assertEqual(self.take({"method": "press", "window": window, "path": TAP}), {"ok": False, "error": "bad_request", "message": "要点的窗口写得不对。"})
            self.assertEqual(self.take({"method": "raise", "window": window}), {"ok": False, "error": "bad_request", "message": "要点的窗口写得不对。"})
        self.assertEqual((self.pressed, self.lifted), ([], []))

    def test_every_place_pressed_must_be_inside_the_window(self) -> None:
        outside = [[1319.0 + 1, 500.0], [1000.0, 81.0], [892.0, 500.0], [1000.0, 870.0]]
        for place in outside:
            self.assertEqual(self.take({"method": "press", "window": 1680, "path": [place]}), {"ok": False, "error": "outside", "message": cuahelper.OUTSIDE})
        # A drag that leaves the window on the way is refused whole.
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": [[1000.0, 500.0], [1400.0, 500.0]]})["error"], "outside")
        self.assertEqual(self.pressed, [])
        # On the edge, to half a point: inside.
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": [[892.5, 81.5], [1319.5, 869.5]]}), {"ok": True})
        self.assertEqual(self.pressed, [(29638, [(892.5, 81.5), (1319.5, 869.5)], "pid", 1680)])

    def test_a_path_is_one_to_a_few_dozen_pairs_of_numbers(self) -> None:
        too_many = [[1000.0, 500.0]] * (cuahelper.MOST_POINTS + 1)
        bad = [None, [], "1000,500", [[1000.0]], [[1000.0, 500.0, 1.0]], [[1000.0, "x"]], [[None, 500.0]], [[float("nan"), 500.0]],
               [[float("inf"), 500.0]], [[True, False]], [[1000.0, 500.0], 7], too_many]
        for path in bad:
            self.assertEqual(self.take({"method": "press", "window": 1680, "path": path}), {"ok": False, "error": "bad_request", "message": "要点的位置写得不对。"}, path)
        self.assertEqual(self.pressed, [])
        # Digits are numbers; the most there may be is taken.
        self.assertEqual(self.take({"method": "press", "window": "1680", "path": [["1000", "500"]]}), {"ok": True})
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": too_many[:-1]}), {"ok": True})
        self.assertEqual((self.pressed[0], len(self.pressed[1][1])), ((29638, [(1000.0, 500.0)], "pid", 1680), cuahelper.MOST_POINTS))

    def test_without_the_grant_nothing_is_pressed_or_raised_and_nobody_is_asked(self) -> None:
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": TAP}, granted=False), {"ok": False, "error": "not_granted", "message": cuahelper.NOT_GRANTED})
        self.assertEqual(self.take({"method": "raise", "window": 1680}, granted=False), {"ok": False, "error": "not_granted", "message": cuahelper.NOT_GRANTED})
        self.assertEqual((self.pressed, self.lifted, self.prompts), ([], [], 0))

    def test_a_press_goes_to_the_app_s_own_process_by_default_and_through_the_system_s_mouse_only_as_told(self) -> None:
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": TAP}), {"ok": True})
        self.assertEqual(self.pressed, [(29638, [(1000.0, 500.0)], "pid", 1680)])
        # That way the window is not touched: only the app is told.
        self.assertEqual(self.lifted, [])
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": SWIPE, "how": "hid"}), {"ok": True})
        for how in ("tap", "HID", "", None, 7):
            self.assertEqual(self.take({"method": "press", "window": 1680, "path": TAP, "how": how}), {"ok": True})
        self.assertEqual([(points, how, window) for _, points, how, window in self.pressed[1:]],
                         [([(1106.0, 570.0), (1106.0, 400.0)], "hid", 1680)] + [([(1000.0, 500.0)], "pid", 1680)] * 5)
        # Not taken by the system: said so.

        def refused(pid: int, points: list, how: str, window: int) -> bool:
            return False

        answer = cuahelper.take({"method": "press", "window": 1680, "path": TAP}, APP, press=refused, grant=lambda: True, panes=lambda app: [CLOUD], bring=lambda pid, box: "")
        self.assertEqual(answer, {"ok": False, "error": "not_pressed", "message": "系统没有把这次按压送到云电脑。"})

    def test_through_the_system_s_mouse_the_window_is_brought_to_the_front_first_or_nothing_is_pressed(self) -> None:
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": TAP, "how": "hid"}), {"ok": True})
        self.assertEqual(self.lifted, [(29638, CLOUD["box"])])
        # Looked at before the press: the window on top where the press begins and where it ends must be the cloud computer's.
        self.assertEqual(self.topped, [(29638, (1000.0, 500.0))])
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": SWIPE, "how": "hid"}), {"ok": True})
        self.assertEqual(self.topped[1:], [(29638, (1106.0, 570.0)), (29638, (1106.0, 400.0))])
        # The window could not be brought out: the press would land on whatever is topmost at that place, so it is not sent.
        sent: list[int] = []
        answer = cuahelper.take({"method": "press", "window": 1680, "path": TAP, "how": "hid"}, APP, press=lambda pid, points, how, window: sent.append(1) or True,
                                grant=lambda: True, panes=lambda app: [CLOUD], bring=lambda pid, box: "")
        self.assertEqual((answer, sent), ({"ok": False, "error": "not_raised", "message": cuahelper.NOT_RAISED}, []))
        # Brought out, and still another window on top there (a panel floating above it): not sent either.
        answer = cuahelper.take({"method": "press", "window": 1680, "path": TAP, "how": "hid"}, APP, press=lambda pid, points, how, window: sent.append(1) or True,
                                grant=lambda: True, panes=lambda app: [CLOUD], bring=lambda pid, box: "辅助功能", topmost=lambda pid, place: False)
        self.assertEqual((answer, sent), ({"ok": False, "error": "not_on_top", "message": cuahelper.NOT_ON_TOP}, []))
        # The other way does not look: it is not sent through the screen.
        self.assertEqual(self.take({"method": "press", "window": 1680, "path": TAP, "how": "pid"}, topmost=lambda pid, place: self.fail("looked")), {"ok": True})

    def test_raise_brings_out_the_cloud_computer_s_window_and_no_other(self) -> None:
        self.assertEqual(self.take({"method": "raise", "window": 1680}), {"ok": True, "how": "辅助功能"})
        self.assertEqual(self.lifted, [(29638, CLOUD["box"])])
        self.assertEqual(self.take({"method": "raise", "window": ELSEWHERE["number"]}), {"ok": False, "error": "not_window", "message": cuahelper.NOT_WINDOW})
        self.assertEqual(len(self.lifted), 1)
        answer = cuahelper.take({"method": "raise", "window": 1680}, APP, grant=lambda: True, panes=lambda app: [CLOUD], bring=lambda pid, box: "")
        self.assertEqual(answer, {"ok": False, "error": "not_raised", "message": cuahelper.NOT_RAISED})


class SessionTest(unittest.TestCase):
    """锁屏、在前面的应用、指针：系统怎么问就怎么答；系统不答，按最保守的算。"""

    def test_locked_is_what_the_system_says_and_taken_as_locked_where_it_will_not_say(self) -> None:
        self.assertTrue(cuahelper.locked({"CGSSessionScreenIsLocked": True}))
        self.assertFalse(cuahelper.locked({"CGSSessionScreenIsLocked": False}))
        self.assertFalse(cuahelper.locked({}))
        for nothing in (None, "locked", 7, []):
            with mock.patch.object(cuahelper, "_session", lambda: nothing):
                self.assertTrue(cuahelper.locked(), nothing)

    def test_the_app_in_front_is_the_one_whose_ordinary_window_stands_first(self) -> None:
        rows = [{"kCGWindowIsOnscreen": True, "kCGWindowOwnerPID": 811, "kCGWindowLayer": -2147483625, "kCGWindowBounds": {"Width": 1440, "Height": 900}},
                {"kCGWindowIsOnscreen": True, "kCGWindowOwnerPID": 482, "kCGWindowLayer": 2001, "kCGWindowBounds": {"Width": 30000, "Height": 30000}},
                {"kCGWindowIsOnscreen": True, "kCGWindowOwnerPID": 27328, "kCGWindowLayer": 0, "kCGWindowBounds": {"Width": 1440, "Height": 794}},
                {"kCGWindowIsOnscreen": True, "kCGWindowOwnerPID": 75392, "kCGWindowLayer": 0, "kCGWindowBounds": {"Width": 500, "Height": 300}}]
        self.assertEqual(cuahelper.front_app(rows), 27328)
        self.assertEqual(cuahelper.front_app(rows[3:]), 75392)
        # Off the screen, a sliver, a floating panel: none of them is where the owner sits.
        self.assertEqual(cuahelper.front_app([{"kCGWindowIsOnscreen": False, "kCGWindowOwnerPID": 1, "kCGWindowLayer": 0, "kCGWindowBounds": {"Width": 10, "Height": 10}},
                                               {**rows[2], "kCGWindowBounds": {"Width": 1, "Height": 794}}, {**rows[2], "kCGWindowLayer": 3}, {**rows[2], "kCGWindowBounds": None}, "junk"]), 0)
        self.assertEqual(cuahelper.front_app([]), 0)

    def test_the_pointer_is_read_and_put_back_without_touching_anything(self) -> None:
        graphics = mock.MagicMock()
        graphics.CGEventCreate.side_effect = lambda source: ("event",)
        graphics.CGEventGetLocation.side_effect = lambda event: cuahelper._Point(11.5, 22.25)
        graphics.CGWarpMouseCursorPosition.side_effect = lambda place: 0
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: graphics):
            self.assertEqual(cuahelper.pointer(), (11.5, 22.25))
            self.assertTrue(cuahelper.move_pointer((300.0, 400.0)))
        graphics.CGWarpMouseCursorPosition.assert_called_once()
        self.assertEqual((graphics.CGWarpMouseCursorPosition.call_args.args[0].x, graphics.CGWarpMouseCursorPosition.call_args.args[0].y), (300.0, 400.0))
        # Nothing made, nothing moved: None and False.
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: graphics):
            graphics.CGEventCreate.side_effect = lambda source: None
            self.assertIsNone(cuahelper.pointer())
            graphics.CGWarpMouseCursorPosition.side_effect = lambda place: 1
            self.assertFalse(cuahelper.move_pointer((300.0, 400.0)))

    def test_an_app_is_made_the_front_one_by_the_interface_and_only_with_the_grant(self) -> None:
        access, strings = mock.MagicMock(), mock.MagicMock()
        access.AXIsProcessTrusted.return_value = True
        access.AXUIElementCreateApplication.side_effect = lambda pid: "app %d" % pid
        access.AXUIElementSetAttributeValue.side_effect = lambda element, name, value: 0
        strings.CFStringCreateWithCString.side_effect = lambda allocator, text, encoding: text
        taken = {"ApplicationServices": access, "CoreFoundation": strings}
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: taken["ApplicationServices" if "ApplicationServices" in name else "CoreFoundation"]), \
                mock.patch.object(cuahelper, "_true", lambda strings: 0x1234, create=True):
            self.assertTrue(cuahelper.activate(4242))
        access.AXUIElementSetAttributeValue.assert_called_once_with("app 4242", b"AXFrontmost", 0x1234)
        access.AXUIElementCreateApplication.reset_mock()
        for pid in (0, -1):
            self.assertFalse(cuahelper.activate(pid))
        access.AXUIElementCreateApplication.assert_not_called()
        access.AXIsProcessTrusted.return_value = False
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: taken["ApplicationServices" if "ApplicationServices" in name else "CoreFoundation"]):
            self.assertFalse(cuahelper.activate(4242))
        access.AXUIElementCreateApplication.assert_not_called()
        access.AXIsProcessTrusted.return_value = True
        access.AXUIElementSetAttributeValue.side_effect = lambda element, name, value: -25202
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: taken["ApplicationServices" if "ApplicationServices" in name else "CoreFoundation"]):
            self.assertFalse(cuahelper.activate(4242))

    def test_the_app_in_front_is_put_back_by_whose_hand_there_is(self) -> None:
        with mock.patch.object(cuahelper, "activate", return_value=True) as rouse:
            self.assertTrue(cuahelper.give_front_back(4242, "system"))
            rouse.assert_called_once_with(4242)
            self.assertFalse(cuahelper.give_front_back(0, "system"))
        with mock.patch.object(cuahelper, "call", return_value={"ok": True}) as call, mock.patch.object(cuahelper, "activate") as rouse:
            self.assertTrue(cuahelper.give_front_back(4242, "helper"))
            call.assert_called_once_with({"method": "front", "pid": 4242}, 15.0)
            rouse.assert_not_called()


class OnTopTest(unittest.TestCase):
    """屏幕上某个位置最上面的是谁的窗口：系统列出来的窗口从前到后，头一个站在那个位置的就是系统鼠标会点到的那个。"""

    def rows(self) -> list[dict]:
        front = {"kCGWindowIsOnscreen": True, "kCGWindowOwnerPID": 4242, "kCGWindowBounds": {"X": 800.0, "Y": 80.0, "Width": 300.0, "Height": 200.0}}
        cloud = {"kCGWindowIsOnscreen": True, "kCGWindowOwnerPID": 29638, "kCGWindowBounds": {"X": 893.0, "Y": 82.0, "Width": 426.0, "Height": 787.0}}
        behind = {"kCGWindowIsOnscreen": True, "kCGWindowOwnerPID": 29638, "kCGWindowBounds": {"X": 0.0, "Y": 0.0, "Width": 1440.0, "Height": 900.0}}
        thin = {"kCGWindowIsOnscreen": True, "kCGWindowOwnerPID": 4242, "kCGWindowBounds": {"X": 1200.0, "Y": 100.0, "Width": 0.0, "Height": 50.0}}
        away = {"kCGWindowIsOnscreen": False, "kCGWindowOwnerPID": 4242, "kCGWindowBounds": {"X": 893.0, "Y": 82.0, "Width": 426.0, "Height": 787.0}}
        return [front, cloud, thin, behind, away]

    def test_the_first_window_standing_at_the_place_is_the_one_that_would_be_pressed_on(self) -> None:
        with mock.patch.object(cuahelper, "listed", lambda: self.rows()):
            self.assertFalse(cuahelper.on_top(29638, (900.0, 100.0)))  # another app's window is in front there
            self.assertTrue(cuahelper.on_top(4242, (900.0, 100.0)))
            self.assertTrue(cuahelper.on_top(29638, (1200.0, 500.0)))
            self.assertTrue(cuahelper.on_top(29638, (10.0, 10.0)))  # behind both, the cloud computer's biggest window
            self.assertFalse(cuahelper.on_top(29638, (2000.0, 2000.0)))  # nothing there
        # A list that cannot be read: nothing is on top as far as the helper knows.
        with mock.patch.object(cuahelper, "listed", lambda: [{"kCGWindowIsOnscreen": True, "kCGWindowBounds": "nowhere"}, "junk", None]):
            self.assertFalse(cuahelper.on_top(29638, (1200.0, 500.0)))


class PostTest(unittest.TestCase):
    """按压怎么送到云电脑：按下、拖动、松开都只送到那个应用，键盘焦点不动；没有控制权限什么都不送。"""

    def library(self) -> Any:
        library = mock.MagicMock()
        library.CGEventCreateMouseEvent.side_effect = lambda source, kind, point, button: ("made", kind, round(point.x, 6), round(point.y, 6))
        return library

    def test_without_the_grant_nothing_is_sent(self) -> None:
        library = self.library()
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: library), mock.patch.object(cuahelper, "trusted", lambda: False):
            self.assertFalse(cuahelper.post(29638, [(1000.0, 500.0)]))
            self.assertFalse(cuahelper.post(0, [(1000.0, 500.0)]))
            self.assertFalse(cuahelper.post(-1, []))
        library.CGEventCreateMouseEvent.assert_not_called()

    def test_a_tap_is_a_short_press_and_a_swipe_is_dragged_both_sent_to_the_app_alone(self) -> None:
        library = self.library()
        posted: list[tuple[int, Any]] = []
        library.CGEventPostToPid.side_effect = lambda pid, event: posted.append((pid, event))
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: library), mock.patch.object(cuahelper, "trusted", lambda: True), \
                mock.patch.object(cuahelper.time, "sleep") as sleep:
            self.assertTrue(cuahelper.post(29638, [(1000.0, 500.0)]))
            self.assertTrue(cuahelper.post(29638, [(1106.0, 570.0), (1106.0, 480.0), (1106.0, 400.0)]))
            self.assertFalse(cuahelper.post(29638, []))
        # Down and up for a tap; down, dragged, dragged and up for a swipe — the left button, a single click.
        self.assertEqual([(pid, event[1], event[2], event[3]) for pid, event in posted], [
            (29638, 1, 1000.0, 500.0), (29638, 2, 1000.0, 500.0),
            (29638, 1, 1106.0, 570.0), (29638, 6, 1106.0, 480.0), (29638, 6, 1106.0, 400.0), (29638, 2, 1106.0, 400.0)])
        self.assertEqual(sorted({call.args[1:] for call in library.CGEventSetIntegerValueField.call_args_list}), [(1, 1)])
        self.assertEqual(library.CFRelease.call_count, 6)
        library.CGEventPost.assert_not_called()
        # A tap is held only long enough to be a tap: held long, it opens a menu. A drag is sent in small steps.
        self.assertEqual(sorted({call.args[0] for call in sleep.call_args_list}), [cuahelper.DRAG_STEP, cuahelper.TAP_HOLD])
        self.assertLessEqual(cuahelper.TAP_HOLD, 0.1)

    def test_sent_to_the_app_the_window_the_place_is_in_is_named_in_the_event(self) -> None:
        library = self.library()
        library.CGEventPostToPid.side_effect = lambda pid, event: None
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: library), mock.patch.object(cuahelper, "trusted", lambda: True), \
                mock.patch.object(cuahelper.time, "sleep"):
            self.assertTrue(cuahelper.post(29638, [(1000.0, 500.0)], "pid", 1680))
            self.assertTrue(cuahelper.post(29638, [(1000.0, 500.0)], "hid", 1680))
        fields = [call.args[1:] for call in library.CGEventSetIntegerValueField.call_args_list]
        # kCGMouseEventWindowUnderMousePointer is 91, and the one that can handle the event 92: on the two events sent that way, and not otherwise.
        self.assertEqual(fields, [(1, 1), (91, 1680), (92, 1680)] * 2 + [(1, 1)] * 2)

    def test_through_the_system_s_own_mouse_only_when_asked(self) -> None:
        library = self.library()
        posted: list[Any] = []
        library.CGEventPost.side_effect = lambda tap, event: posted.append((tap, event))
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: library), mock.patch.object(cuahelper, "trusted", lambda: True), \
                mock.patch.object(cuahelper.time, "sleep"):
            self.assertTrue(cuahelper.post(29638, [(1000.0, 500.0)], "hid"))
        self.assertEqual([(tap, event[1]) for tap, event in posted], [(0, 1), (0, 2)])
        library.CGEventPostToPid.assert_not_called()


class LiftTest(unittest.TestCase):
    """把窗口提到前面：在这个应用自己的几个窗口里，按位置和大小认出云电脑那一个，只提它。"""

    def library(self, frames: dict, answer: int = 0) -> Any:
        """The system's interface as a stand-in; the windows of the app and where each stands are the test's own."""
        access, strings = mock.MagicMock(), mock.MagicMock()
        access.AXIsProcessTrusted.return_value = True
        access.AXUIElementCreateApplication.side_effect = lambda pid: 7
        access.AXUIElementPerformAction.side_effect = lambda window, action: answer
        access.CFArrayGetCount.side_effect = lambda windows: len(frames)
        access.CFArrayGetValueAtIndex.side_effect = lambda windows, index: list(frames)[index]
        strings.CFStringCreateWithCString.side_effect = lambda allocator, text, encoding: text

        def attribute(element: int, name: bytes, out: Any) -> int:
            # What is handed back is told apart afterwards by its number: the array of windows is 99, a window's place is its own number, ten and one; its size, ten and two.
            out._obj.value = 99 if name == b"AXWindows" else element * 10 + (1 if name == b"AXPosition" else 2)
            return 0

        def value(handle: int, kind: int, out: Any) -> bool:
            left, top, right, bottom = frames[handle // 10]
            if kind == 1:
                out._obj.x, out._obj.y = float(left), float(top)
            else:
                out._obj.width, out._obj.height = float(right - left), float(bottom - top)
            return True

        access.AXUIElementCopyAttributeValue.side_effect = attribute
        access.AXValueGetValue.side_effect = value
        return {"ApplicationServices": access, "CoreFoundation": strings}

    def test_the_window_of_the_app_standing_where_told_is_the_one_raised(self) -> None:
        frames = {11: CLOUD["box"], 12: ELSEWHERE["box"]}
        library = self.library(frames)
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: library["ApplicationServices" if "ApplicationServices" in name else "CoreFoundation"]):
            self.assertEqual(cuahelper.lift(29638, CLOUD["box"]), "辅助功能")
            self.assertEqual(cuahelper.lift(4242, ELSEWHERE["box"]), "辅助功能")
            # Off by a few points only: the same window still.
            self.assertEqual(cuahelper.lift(29638, (894.0, 84.0, 1321.0, 867.0)), "辅助功能")
        access = library["ApplicationServices"]
        self.assertEqual([call.args[0] for call in access.AXUIElementCreateApplication.call_args_list], [29638, 4242, 29638])
        self.assertEqual([(call.args[0], call.args[1]) for call in access.AXUIElementPerformAction.call_args_list], [(11, b"AXRaise"), (12, b"AXRaise"), (11, b"AXRaise")])

    def test_no_such_window_or_the_system_refusing_nothing_is_raised(self) -> None:
        frames = {11: CLOUD["box"]}
        library = self.library(frames)
        taken = lambda name: library["ApplicationServices" if "ApplicationServices" in name else "CoreFoundation"]  # noqa: E731
        with mock.patch.object(cuahelper.ctypes, "CDLL", taken):
            self.assertEqual(cuahelper.lift(29638, (893.0 + 3, 82.0, 1319.0, 869.0)), "")
            self.assertEqual(cuahelper.lift(29638, None), "")
            self.assertEqual(cuahelper.lift(29638, ELSEWHERE["box"]), "")
        access = library["ApplicationServices"]
        access.AXUIElementPerformAction.assert_not_called()
        # The system asked and not answering: said so, not taken as done.
        refusing = self.library(frames, answer=-25208)
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: refusing["ApplicationServices" if "ApplicationServices" in name else "CoreFoundation"]):
            self.assertEqual(cuahelper.lift(29638, CLOUD["box"]), "")
        # Without the grant it does not so much as look.
        untrusted = self.library(frames)
        untrusted["ApplicationServices"].AXIsProcessTrusted.return_value = False
        with mock.patch.object(cuahelper.ctypes, "CDLL", lambda name: untrusted["ApplicationServices" if "ApplicationServices" in name else "CoreFoundation"]):
            self.assertEqual(cuahelper.lift(29638, CLOUD["box"]), "")
        untrusted["ApplicationServices"].AXUIElementCreateApplication.assert_not_called()


class AskTest(unittest.TestCase):
    """请系统去问主人：那一句选项要用系统自己的 true、装在系统自己认得的字典里——随手拼的字典系统读不了，一问就崩。"""

    def foundations(self) -> Any:
        strings, access = mock.MagicMock(), mock.MagicMock()
        strings.CFStringCreateWithCString.side_effect = lambda allocator, text, encoding: 0x5678  # a place the system keeps the name at
        strings.CFDictionaryCreate.side_effect = lambda allocator, keys, values, count, key_callbacks, value_callbacks: "options"
        access.AXIsProcessTrustedWithOptions.return_value = False
        return strings, access

    def test_the_owner_is_asked_with_the_system_s_own_true_in_a_dictionary_made_the_system_s_own_way(self) -> None:
        strings, access = self.foundations()
        true, callbacks = mock.Mock(return_value=0x1234), mock.Mock(side_effect=lambda strings, name: "callback for " + name)
        self.assertIsNone(cuahelper.ask_for_grant(strings, access, true, callbacks))
        true.assert_called_once_with(strings)
        strings.CFStringCreateWithCString.assert_called_once_with(None, b"AXTrustedCheckOptionPrompt", 0x08000100)
        self.assertEqual([call.args[1] for call in callbacks.call_args_list], ["kCFTypeDictionaryKeyCallBacks", "kCFTypeDictionaryValueCallBacks"])
        made = strings.CFDictionaryCreate.call_args
        self.assertEqual((made.args[0], made.args[3], made.args[4:]), (None, 1, ("callback for kCFTypeDictionaryKeyCallBacks", "callback for kCFTypeDictionaryValueCallBacks")))
        # One key — the option's name — and one value: the system's true. Not a stand-in for it.
        self.assertEqual((list(made.args[1]), list(made.args[2])), ([0x5678], [0x1234]))
        access.AXIsProcessTrustedWithOptions.assert_called_once_with("options")
        # Everything made on the way is let go of.
        self.assertEqual([call.args[0] for call in strings.CFRelease.call_args_list], ["options", 0x5678])

    def test_where_the_system_will_not_be_asked_nothing_comes_of_it(self) -> None:
        strings, access = self.foundations()
        strings.CFStringCreateWithCString.side_effect = OSError("no interface")
        self.assertIsNone(cuahelper.ask_for_grant(strings, access))
        access.AXIsProcessTrustedWithOptions.assert_not_called()
        strings.CFRelease.assert_not_called()
        # No interface to ask through: the same.
        self.assertIsNone(cuahelper.ask_for_grant(strings, None))
        access.AXIsProcessTrustedWithOptions.assert_not_called()


class ServeTest(unittest.TestCase):
    """小助手站在 socket 后面：只答本机同一个账号的话，一句一行；别的助手已经在听就退让；没人来问就自己走。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="hlj-hand-")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "hlj-cua" / "hand.sock"
        # What stands for the system: no grant here, come what may on the machine the tests run on — nothing is to be asked of the owner.
        patched = mock.patch.multiple(cuahelper, socket_path=lambda: self.path, trusted=lambda: False, windows=lambda app: [CLOUD],
                                      ask_for_grant=lambda: self.fail("the owner is never asked from a test"), IDLE_EXIT=1.5, LISTEN_WAIT=0.1)
        patched.start()
        self.addCleanup(patched.stop)

    def raw(self, data: bytes) -> bytes:
        """What comes back for one line sent, read to the end of the connection."""
        import socket
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(5)
            connection.connect(str(self.path))
            try:
                connection.sendall(data)
                connection.shutdown(socket.SHUT_WR)  # the one who asks has said all it has to say
            except OSError:
                pass  # already shut out by the helper: nothing comes back, which is the answer
            answer = b""
            while True:
                chunk = connection.recv(65536)
                if not chunk:
                    return answer
                answer += chunk

    def standing(self) -> threading.Thread:
        thread = threading.Thread(target=cuahelper.serve, args=(str(self.path), APP), daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while not self.path.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(self.path.exists())
        self.addCleanup(lambda: thread.join(timeout=10) if thread.is_alive() else None)
        return thread

    def test_it_answers_what_the_owner_s_account_sends_and_nobody_else(self) -> None:
        self.standing()
        self.assertEqual(cuahelper.status(), {"ok": True, "granted": False, "app": APP, "windows": [1680]})
        # The socket is this account's alone.
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertEqual(cuahelper.call({"method": "press", "window": 1680, "path": TAP}), {"ok": False, "error": "not_granted", "message": cuahelper.NOT_GRANTED})
        # A line that is not a request, or not one request: said so, and the helper stands.
        for line in (b"nonsense\n", b"[1, 2]\n", b"\xff\xfe\n", b""):
            self.assertEqual(json.loads(self.raw(line)), {"ok": False, "error": "bad_request", "message": "这一句读不懂。"}, line)
        self.assertEqual(json.loads(self.raw(b'{"method": "type"}\n')), {"ok": False, "error": "unknown", "message": "这个小助手只会 status、press、raise 和 front。"})
        # Another account on the same machine: not a word back.
        with mock.patch.object(cuahelper, "_same_account", lambda connection: False):
            self.assertEqual(self.raw(b'{"method": "status"}\n'), b"")
        self.assertEqual(cuahelper.status()["ok"], True)

    def test_another_helper_on_the_same_socket_steps_aside_and_one_nobody_asks_goes_away(self) -> None:
        thread = self.standing()
        cuahelper.serve(str(self.path), APP)
        self.assertEqual(cuahelper.status()["ok"], True)
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(self.path.exists())
        self.assertIsNone(cuahelper.call({"method": "status"}, 1.0))

    def test_what_comes_back_that_is_not_an_answer_is_no_answer(self) -> None:
        self.standing()
        for answer in ([1, 2], "ok", None):
            with mock.patch.object(cuahelper, "take", lambda request, app: answer):
                self.assertIsNone(cuahelper.call({"method": "status"}))
        with mock.patch.object(cuahelper, "_reply", lambda connection, app: {"ok": True}), \
                mock.patch.object(cuahelper.json, "dumps", lambda value, ensure_ascii=False: "not an answer"):
            self.assertIsNone(cuahelper.call({"method": "status"}))


class ScriptTest(unittest.TestCase):
    """小助手是从一段脚本搭出来的：那段脚本让系统等它多久都行，把它安在 socket 后面，只认云电脑的窗口。"""

    def test_the_applet_is_told_to_wait_as_long_as_the_helper_stands(self) -> None:
        script = cuahelper._applescript('python3 "/a b/hand.py" serve')
        self.assertEqual(script, 'on run\n\ttry\n\t\twith timeout of 86400 seconds\n\t\t\tdo shell script "python3 \\"/a b/hand.py\\" serve"\n\t\tend timeout\n'
                                 '\tend try\n\tquit\nend run\n')

    def test_the_command_names_the_hand_the_socket_the_app_and_the_log(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-hand-") as tmp:
            config = home(Path(tmp))
            app = cuahelper.app_path(config)
            command = cuahelper._command({**config, "touch_app": "无影云"}, app)
            self.assertEqual(command, " ".join([
                shlex.quote(sys.executable), shlex.quote(str(app / "Contents" / "Resources" / "hand.py")), "serve",
                "--socket", shlex.quote(str(cuahelper.socket_path())), "--app", shlex.quote("无影云"),
                ">>", shlex.quote(str(config["data_dir"] / "logs" / "hand.log")), "2>&1"]))
            # Not told which app: the cloud computer.
            self.assertIn("--app " + shlex.quote("云电脑"), cuahelper._command(config, app))
            # The app sits in the panel's home, under tools; the socket beside the other sockets of this account.
            self.assertEqual((app, cuahelper.app_path(config).name), (config["data_dir"] / "tools" / (cuahelper.APP + ".app"), cuahelper.APP + ".app"))
            self.assertEqual(cuahelper.socket_path().name, "hand.sock")

    def test_the_stamp_follows_what_the_app_is_made_of(self) -> None:
        one = cuahelper._stamp({"touch_app": "云电脑"})
        self.assertEqual(cuahelper._stamp({"touch_app": "云电脑"}), one)
        self.assertNotEqual(cuahelper._stamp({"touch_app": "别的"}), one)
        with tempfile.TemporaryDirectory(prefix="hlj-hand-") as tmp:
            other = Path(tmp) / "hand.py"
            other.write_text("something else", "utf-8")
            with mock.patch.object(cuahelper, "__file__", str(other)):
                self.assertNotEqual(cuahelper._stamp({"touch_app": "云电脑"}), one)


class InstallTest(unittest.TestCase):
    """小助手怎么造出来：用系统自己的 osacompile 搭一个 applet，改成面板自己的名字，带上手本身的代码，再签一次；
    造好了就不再造，除非它的成分变了。"""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="hlj-hand-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.config = home(root)
        self.log = root / "tools.log"
        scripts = root / "bin"
        scripts.mkdir()
        for name, body in (("osacompile", FAKE_OSACOMPILE), ("codesign", FAKE_CODESIGN)):
            (scripts / name).write_text(body, "utf-8")
            (scripts / name).chmod(0o755)
        # The stand-ins come first on the path; the rest of the tools stay where they are.
        self.tools = mock.patch.dict(os.environ, {"PATH": str(scripts) + os.pathsep + os.environ.get("PATH", ""), "HLJ_FAKE_LOG": str(self.log)})
        which = shutil.which
        self.no_tools = mock.patch.object(cuahelper.shutil, "which", lambda name: None if name == "osacompile" else which(name))

    def calls(self, name: str) -> list[str]:
        return [line[len(name) + 1:] for line in self.log.read_text("utf-8").splitlines() if line.startswith(name + " ")]

    def test_the_little_app_is_made_once_with_the_panel_s_own_name_and_the_hand_inside(self) -> None:
        with self.tools:
            self.assertEqual(cuahelper.install(self.config), "")
        app = cuahelper.app_path(self.config)
        info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
        self.assertEqual((info["CFBundleIdentifier"], info["CFBundleName"], info["CFBundleDisplayName"], info["LSUIElement"]),
                         (cuahelper.BUNDLE, cuahelper.APP, cuahelper.APP, True))
        resources = app / "Contents" / "Resources"
        self.assertEqual((resources / "hand.py").read_bytes(), Path(cuahelper.__file__).read_bytes())
        self.assertEqual((resources / "hand.stamp").read_text("ascii"), cuahelper._stamp(self.config))
        # Made from a script that waits as long as the helper stands, and runs the hand inside the app.
        self.assertEqual((resources / "source.applescript").read_text("utf-8"), cuahelper._applescript(cuahelper._command(self.config, app)))
        # Signed again under its own name — while still being made, before it takes its place — and nothing else is left beside it.
        (sealed,) = self.calls("codesign")
        self.assertTrue(sealed.startswith("--force --sign - --identifier " + cuahelper.BUNDLE + " " + str(app.with_name(app.stem + ".making-"))), sealed)
        self.assertTrue(sealed.endswith(".app"), sealed)
        self.assertEqual([path.name for path in app.parent.iterdir()], [cuahelper.APP + ".app"])
        with self.tools:
            self.assertEqual(cuahelper.install(self.config), "")
        self.assertEqual((len(self.calls("osacompile")), len(self.calls("codesign"))), (1, 1))

    def test_made_again_only_when_what_it_is_made_of_changed(self) -> None:
        with self.tools:
            self.assertEqual(cuahelper.install(self.config), "")
            other = {**self.config, "touch_app": "无影云"}
            self.assertEqual(cuahelper.install(other), "")
            self.assertEqual(cuahelper.install(other), "")
        self.assertEqual((len(self.calls("osacompile")), len(self.calls("codesign"))), (2, 2))
        app = cuahelper.app_path(self.config)
        self.assertEqual((app / "Contents" / "Resources" / "hand.stamp").read_text("ascii"), cuahelper._stamp(other))
        self.assertEqual([path.name for path in app.parent.iterdir()], [cuahelper.APP + ".app"])

    def test_where_it_cannot_be_made_it_says_why_and_leaves_nothing_behind(self) -> None:
        with self.no_tools:
            self.assertEqual(cuahelper.install(self.config), cuahelper.NO_TOOL)
        self.assertFalse(cuahelper.app_path(self.config).parent.exists())
        with self.tools, mock.patch.dict(os.environ, {"HLJ_FAKE_FAIL": "1"}):
            self.assertEqual(cuahelper.install(self.config), cuahelper.NOT_MADE)
        self.assertEqual([path.name for path in cuahelper.app_path(self.config).parent.iterdir()], [])


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("osacompile"), "made with the system's own tools, on a Mac")
class RealAppletTest(unittest.TestCase):
    def test_on_this_mac_the_applet_really_is_made_and_sealed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-hand-") as tmp:
            config = home(Path(tmp))
            self.assertEqual(cuahelper.install(config), "")
            app = cuahelper.app_path(config)
            info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
            self.assertEqual((info["CFBundleIdentifier"], info["CFBundleExecutable"], info["LSUIElement"]), (cuahelper.BUNDLE, "applet", True))
            self.assertEqual((app / "Contents" / "Resources" / "hand.py").read_bytes(), Path(cuahelper.__file__).read_bytes())
            if shutil.which("codesign"):
                sealed = subprocess.run(["codesign", "--verify", "--strict", str(app)], capture_output=True, text=True)
                self.assertEqual((sealed.returncode, sealed.stderr.strip()), (0, ""))
            self.assertEqual(cuahelper.install(config), "")


class PanelSideTest(unittest.TestCase):
    """面板这一侧：小助手有没有、在不在、有没有控制权限——只看；没有就把她造出来、叫起来；哪只手能用、不能用是为什么。"""

    def test_what_is_there_is_only_looked_at(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-hand-") as tmp:
            config = home(Path(tmp))
            made = mock.Mock()
            status = mock.Mock(return_value=None)
            with mock.patch.multiple(cuahelper, trusted=lambda: False, status=status, install=made, start=made):
                self.assertEqual(cuahelper.peek(config), {"installed": False, "running": False, "granted": None})
                made.assert_not_called()
                # Made, up and granted.
                (cuahelper.app_path(config) / "Contents" / "MacOS").mkdir(parents=True)
                status.return_value = {"ok": True, "granted": True}
                self.assertEqual(cuahelper.peek(config), {"installed": True, "running": True, "granted": True})
                status.return_value = {"ok": True, "granted": False}
                self.assertEqual(cuahelper.peek(config), {"installed": True, "running": True, "granted": False})
                made.assert_not_called()
            # Looking never has the system ask.
            self.assertTrue(all(not call.kwargs.get("ask") for call in status.call_args_list))
            # The panel's own process holds the grant: the helper is of no account.
            status = mock.Mock()
            with mock.patch.multiple(cuahelper, trusted=lambda: True, status=status, install=made, start=made):
                self.assertEqual(cuahelper.peek(config), {"installed": True, "running": False, "granted": True})
            status.assert_not_called()
            made.assert_not_called()

    def test_which_hand_there_is_and_why_not(self) -> None:
        status, ensure = mock.Mock(), mock.Mock(return_value="")
        with mock.patch.multiple(cuahelper, trusted=lambda: True, status=status, ensure=ensure):
            self.assertEqual(cuahelper.ready(NOWHERE), ("system", ""))
        status.assert_not_called()
        ensure.assert_not_called()
        with mock.patch.multiple(cuahelper, trusted=lambda: False, status=status, ensure=mock.Mock(return_value=cuahelper.NO_TOOL)):
            self.assertEqual(cuahelper.ready(NOWHERE), ("", cuahelper.NO_TOOL))
        status.assert_not_called()
        status = mock.Mock(return_value={"ok": True, "granted": True})
        with mock.patch.multiple(cuahelper, trusted=lambda: False, status=status, ensure=ensure):
            self.assertEqual(cuahelper.ready(NOWHERE), ("helper", ""))
            # Not granted: the helper's own words, or the way to give it.
            status.return_value = {"ok": True, "granted": False, "message": "系统那边的话"}
            self.assertEqual(cuahelper.ready(NOWHERE), ("", "系统那边的话"))
            status.return_value = {"ok": True, "granted": False}
            self.assertEqual(cuahelper.ready(NOWHERE), ("", cuahelper.NOT_GRANTED))
        # The one place the system is asked to put its question to the owner.
        self.assertEqual([call.kwargs for call in status.call_args_list], [{"ask": True}] * 3)

    def test_ensured_up_and_answering(self) -> None:
        install, start = mock.Mock(), mock.Mock()
        status = mock.Mock(return_value={"ok": True})
        with mock.patch.multiple(cuahelper, status=status, install=install, start=start):
            self.assertEqual(cuahelper.ensure(NOWHERE), "")
            install.assert_not_called()
            start.assert_not_called()
            status.return_value = None
            install.return_value = ""
            start.return_value = ""
            self.assertEqual(cuahelper.ensure(NOWHERE), "")
            install.assert_called_once_with(NOWHERE)
            start.assert_called_once_with(NOWHERE)
            install.return_value = cuahelper.NO_TOOL
            start.reset_mock()
            self.assertEqual(cuahelper.ensure(NOWHERE), cuahelper.NO_TOOL)
            start.assert_not_called()
            install.return_value = ""
            start.return_value = cuahelper.NOT_UP
            self.assertEqual(cuahelper.ensure(NOWHERE), cuahelper.NOT_UP)

    def test_the_system_is_asked_to_start_the_app_and_it_is_waited_for(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-hand-") as tmp:
            config = home(Path(tmp))
            clock = iter(range(0, 10 ** 6, 5))
            status, run = mock.Mock(), mock.Mock()
            # Never answering: given up after its wait, and said so.
            with mock.patch.multiple(cuahelper.time, monotonic=lambda: next(clock), sleep=lambda seconds: None), \
                    mock.patch.object(cuahelper.subprocess, "run", run), mock.patch.multiple(cuahelper, status=status):
                status.return_value = None
                self.assertEqual(cuahelper.start(config), cuahelper.NOT_UP)
                run.assert_called_once_with(["open", "-g", "-a", str(cuahelper.app_path(config))], capture_output=True, timeout=30, check=False)
                # Answering on the second look: waited for, and nothing more is said.
                run.reset_mock()
                status.side_effect = [None, {"ok": True}]
                self.assertEqual(cuahelper.start(config), "")
                run.assert_called_once()
            # The system not starting it: said so.
            run = mock.Mock(side_effect=OSError("no open"))
            with mock.patch.object(cuahelper.subprocess, "run", run):
                self.assertEqual(cuahelper.start(config), cuahelper.NOT_UP)


if __name__ == "__main__":
    unittest.main()
