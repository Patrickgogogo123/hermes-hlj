#!/usr/bin/env python3
"""mcode 的 TUI：认得出哪些是它、已有就复用、没有就弹窗、只往 TUI 里打字、等到写对这一轮的结果。"""

from __future__ import annotations

import json
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import mcodetui  # noqa: E402


def config(tmp: Path) -> dict[str, Any]:
    return {"data_dir": tmp, "values": {}}


class ParseTest(unittest.TestCase):
    def test_only_a_tui_with_a_terminal_of_its_own_counts(self) -> None:
        text = "\n".join([
            "  23221 ttys001  minimax-code",
            "  23216 ttys001  -zsh",
            "   1234 ttys002  /Users/wang/.minimax-code/bin/mcode exec --cwd /tmp hi",
            "   5555 ??       /Users/wang/.minimax-code/bin/mcode",
            "   6666 ttys003  node /opt/mcode/bin/mcode --computer-use",
            "   7777 ttys004  mcode acp",
            "   8888 ttys005  /Applications/MiniMax Code.app/Contents/MacOS/MiniMax Code",
            "   9999 ttys006",
        ])
        self.assertEqual([(row["pid"], row["tty"]) for row in mcodetui.parse_ps(text)],
                         [(23221, "/dev/ttys001"), (6666, "/dev/ttys003")])

    def test_a_list_of_windows_is_read_as_tty_and_name(self) -> None:
        with mock.patch.object(mcodetui, "_osascript", return_value=(True, "/dev/ttys001\t窗口一\n/dev/ttys002\t窗口二\n")):
            self.assertEqual(mcodetui.tabs(), {"/dev/ttys001": "窗口一", "/dev/ttys002": "窗口二"})
        with mock.patch.object(mcodetui, "_osascript", return_value=(False, mcodetui.NOT_ALLOWED)):
            self.assertEqual(mcodetui.tabs(), {})


class EnsureTest(unittest.TestCase):
    def test_the_window_the_panel_started_is_the_one_it_goes_back_to(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            cfg = config(Path(tmp))
            mcodetui.remember(cfg, "/dev/ttys002", 2)
            answer = mcodetui.ensure(cfg, Path(tmp) / "work", ps=lambda: "  1 ttys001  minimax-code\n  2 ttys002  minimax-code --computer-use 巡检\n")
            self.assertEqual((answer["ok"], answer["tty"], answer["reused"], answer["own"]), (True, "/dev/ttys002", True, True))

    def test_one_that_is_already_up_with_computer_use_is_used_and_kept(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            cfg = config(Path(tmp))
            answer = mcodetui.ensure(cfg, Path(tmp) / "work",
                                     ps=lambda: "  9 ttys007  minimax-code --computer-use 巡检一轮\n  4 ttys006  minimax-code\n")
            self.assertEqual((answer["ok"], answer["tty"], answer["started"], answer["reused"], answer["own"]),
                             (True, "/dev/ttys007", False, True, False))
            self.assertEqual(mcodetui.remembered(cfg), "/dev/ttys007")

    def test_a_tui_that_cannot_touch_the_screen_is_left_alone_and_a_window_is_opened(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            cfg = config(Path(tmp))
            later = ["  4 ttys006  minimax-code\n", "", "  5 ttys009  minimax-code --computer-use 巡检\n"]
            with mock.patch.object(mcodetui, "mcode_bin", return_value="/usr/bin/true"), \
                    mock.patch.object(mcodetui, "_osascript", return_value=(True, "/dev/ttys009")):
                answer = mcodetui.ensure(cfg, Path(tmp) / "work", prompt="巡检一轮",
                                         ps=lambda: later.pop(0) if later else "  5 ttys009  minimax-code --computer-use 巡检\n")
            self.assertEqual((answer["ok"], answer["tty"], answer["started"], answer["prompted"]), (True, "/dev/ttys009", True, True))
            self.assertNotEqual(mcodetui.remembered(cfg), "/dev/ttys006")

    def test_without_one_a_terminal_window_is_opened_and_its_mcode_waited_for(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            cfg = config(Path(tmp))
            answers = ["", "", "  5 ttys009  minimax-code\n"]

            def ps() -> str:
                return answers.pop(0) if answers else "  5 ttys009  minimax-code\n"

            with mock.patch.object(mcodetui, "mcode_bin", return_value="/usr/bin/true"), \
                    mock.patch.object(mcodetui, "_osascript", return_value=(True, "/dev/ttys009")) as osa:
                answer = mcodetui.ensure(cfg, Path(tmp) / "work", ps=ps)
            self.assertEqual((answer["ok"], answer["tty"], answer["started"], answer["own"]), (True, "/dev/ttys009", True, True))
            self.assertEqual(mcodetui.remembered(cfg), "/dev/ttys009")
            # 开窗口的那条命令：先切到这一轮的工作目录，再让 mcode 顶替掉 shell。
            command = osa.call_args.args[1][0]
            self.assertIn("cd ", command)
            self.assertTrue(command.endswith("exec /usr/bin/true --computer-use --model " + shlex.quote(mcodetui.DEFAULT_MODEL)))
            self.assertFalse(answer["prompted"])
            # 另一个家（没有记过任何窗口），也没有现成的 TUI：才会真的去开一个带任务提示词的窗口。
            second = config(Path(tmp) / "second")
            later = ["", "  5 ttys009  minimax-code\n"]
            with mock.patch.object(mcodetui, "mcode_bin", return_value="/usr/bin/true"), \
                    mock.patch.object(mcodetui, "_osascript", return_value=(True, "/dev/ttys009")) as again:
                opened = mcodetui.ensure(second, Path(tmp) / "work2", prompt="巡检一轮：\n按要求做",
                                         ps=lambda: later.pop(0) if later else "  5 ttys009  minimax-code\n")
            self.assertTrue(opened["prompted"])
            # 界面不带任务提示词起不来：新开的窗口把这一轮的话当作第一条任务。
            self.assertTrue(again.call_args.args[1][0].endswith(
                "exec /usr/bin/true --computer-use --model " + shlex.quote(mcodetui.DEFAULT_MODEL) + " '巡检一轮： 按要求做'"))

    def test_the_round_runs_on_the_model_the_home_names_and_can_be_left_alone(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            cfg = config(Path(tmp))
            self.assertEqual(mcodetui.model(cfg), mcodetui.DEFAULT_MODEL)
            cfg["values"]["HLJ_MCODE_MODEL"] = "minimax/MiniMax-M3"
            self.assertEqual(mcodetui.model(cfg), "minimax/MiniMax-M3")
            cfg["values"]["HLJ_MCODE_MODEL"] = mcodetui.MODEL_AS_IS
            self.assertEqual(mcodetui.model(cfg), "")
            up = [{"pid": 5, "tty": "/dev/ttys009", "command": "minimax-code --computer-use 巡检"}]
            seen: list[list[dict[str, Any]]] = [[], up]
            with mock.patch.object(mcodetui, "mcode_bin", return_value="/usr/bin/true"), \
                    mock.patch.object(mcodetui, "_osascript", return_value=(True, "/dev/ttys009")) as osa, \
                    mock.patch.object(mcodetui, "running", side_effect=lambda *args, **kwargs: seen.pop(0) if seen else up):
                answer = mcodetui.ensure(cfg, Path(tmp) / "work", prompt="巡检一轮")
            self.assertTrue(answer["ok"])
            self.assertTrue(osa.call_args.args[1][0].endswith("exec /usr/bin/true --computer-use '巡检一轮'"))

    def test_a_window_without_mcode_in_it_is_not_handed_a_round(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            cfg = config(Path(tmp))
            with mock.patch.object(mcodetui, "mcode_bin", return_value="/usr/bin/true"), \
                    mock.patch.object(mcodetui, "_osascript", return_value=(True, "/dev/ttys009")), \
                    mock.patch.object(mcodetui.time, "sleep", lambda seconds: None), \
                    mock.patch.object(mcodetui.time, "time", side_effect=[0.0] + [float(second) for second in range(1, 60)]):
                answer = mcodetui.ensure(cfg, Path(tmp) / "work", ps=lambda: "")
            self.assertFalse(answer["ok"])
            self.assertEqual(mcodetui.remembered(cfg), "")

    def test_a_machine_without_mcode_says_so(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            with mock.patch.object(mcodetui, "mcode_bin", return_value=""):
                answer = mcodetui.ensure(config(Path(tmp)), Path(tmp) / "work", ps=lambda: "")
            self.assertEqual((answer["ok"], answer["error"]), (False, mcodetui.NO_MCODE))


class SendTest(unittest.TestCase):
    def test_nothing_is_typed_where_no_mcode_is_running(self) -> None:
        with mock.patch.object(mcodetui, "_osascript") as osa:
            answer = mcodetui.send("/dev/ttys001", "巡检一轮", ps=lambda: "")
        self.assertFalse(answer["ok"])
        osa.assert_not_called()

    def test_the_line_goes_to_the_tty_of_that_tui_as_one_line(self) -> None:
        with mock.patch.object(mcodetui, "_osascript", return_value=(True, "sent")) as osa:
            answer = mcodetui.send("/dev/ttys001", "巡检一轮：\n按要求做", ps=lambda: "  1 ttys001  minimax-code\n")
        self.assertTrue(answer["ok"])
        line, tty = osa.call_args.args[1]
        self.assertEqual((line, tty), ("巡检一轮： 按要求做", "/dev/ttys001"))

    def test_a_tab_terminal_does_not_have_is_said_so(self) -> None:
        with mock.patch.object(mcodetui, "_osascript", return_value=(True, "not found")):
            answer = mcodetui.send("/dev/ttys001", "巡检一轮", ps=lambda: "  1 ttys001  minimax-code\n")
        self.assertFalse(answer["ok"])
        self.assertIn("ttys001", answer["error"])

    def test_terminal_that_will_not_be_told_says_why(self) -> None:
        with mock.patch.object(mcodetui, "_osascript", return_value=(False, mcodetui.NOT_ALLOWED)):
            answer = mcodetui.send("/dev/ttys001", "巡检一轮", ps=lambda: "  1 ttys001  minimax-code\n")
        self.assertEqual((answer["ok"], answer["error"]), (False, mcodetui.NOT_ALLOWED))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class WaitTest(unittest.TestCase):
    def wait(self, path: Path, round_id: str, writes: list[Any], timeout: int = 120, alive: Any = None) -> dict[str, Any]:
        clock = Clock()
        left = list(writes)

        def sleep(seconds: float) -> None:
            if left:
                what = left.pop(0)
                if what is not None:
                    path.write_text(what if isinstance(what, str) else json.dumps(what, ensure_ascii=False), "utf-8")
            clock.sleep(seconds)

        with mock.patch.object(mcodetui.time, "time", clock.time):
            return mcodetui.wait_result(path, round_id, timeout=timeout, alive=alive, sleep=sleep, poll=2.0)

    def test_the_result_of_this_round_is_what_ends_the_wait(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            path = Path(tmp) / "result.json"
            answer = self.wait(path, "r1", [None, {"round": "r0"}, {"round": "r1", "ok": True}])
            self.assertEqual((answer["ok"], answer["result"]["round"]), (True, "r1"))

    def test_a_file_that_stays_wrong_is_given_up_on(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            path = Path(tmp) / "result.json"
            answer = self.wait(path, "r1", ["{half written", {"round": "r0"}])
            self.assertFalse(answer["ok"])
            self.assertIn("result.json", answer["error"])

    def test_a_tui_that_exits_before_writing_ends_the_wait(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            answer = self.wait(Path(tmp) / "result.json", "r1", [None], alive=lambda: False)
            self.assertFalse(answer["ok"])
            self.assertIn("退出", answer["error"])

    def test_the_clock_running_out_ends_the_wait(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            answer = self.wait(Path(tmp) / "result.json", "r1", [], timeout=30)
            self.assertFalse(answer["ok"])
            self.assertIn("30 秒", answer["error"])


class StateTest(unittest.TestCase):
    def test_the_page_is_told_whether_a_tui_is_up_and_which_one(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-tui-") as tmp:
            cfg = config(Path(tmp))
            with mock.patch.object(mcodetui, "running", return_value=[]):
                self.assertEqual(mcodetui.state(cfg)["state"], "none")
            with mock.patch.object(mcodetui, "running", return_value=[{"pid": 3, "tty": "/dev/ttys003", "command": "minimax-code"}]), \
                    mock.patch.object(mcodetui, "tabs", return_value={"/dev/ttys003": "窗口"}):
                mcodetui.remember(cfg, "/dev/ttys003", 3)
                answer = mcodetui.state(cfg)
            self.assertEqual((answer["state"], answer["tty"], answer["window"], answer["mine"]), ("running", "/dev/ttys003", "窗口", True))
