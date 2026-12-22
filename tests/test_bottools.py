#!/usr/bin/env python3
"""The collector's two mcode tools: what they offer the bot, and what they bring back into the home.

Nothing here starts mcode or touches a screen: botcli.run_tui and botcli.run_cli are replaced.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import bottools  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def toolbox(config: dict[str, Any], role: str = "intake") -> bottools.Toolbox:
    return bottools.Toolbox(config, {"id": "m4", "name": "采集"}, "home-m4", role, turn_id="turn-1")


class RegistrationTests(unittest.TestCase):
    """The two tools exist, are described for the model, and only the collector is offered them."""

    def test_the_collector_is_offered_the_two_mcode_tools_beside_its_own(self):
        self.assertEqual(bottools.TOOLS_BY_ROLE["intake"], ("capture_screen", "run_command", "make_item", "ask_owner"))
        self.assertEqual(bottools.TOOLS_BY_ROLE["locator"], (
            "sls_plan", "sls_logs", "dws_tables", "dws_schema", "dws_query", "code_search", "code_read", "submit_report", "ask_owner",
        ))
        self.assertEqual(bottools.TOOLS_BY_ROLE["judge"], ("submit_verdict", "ask_owner"))
        self.assertEqual(bottools.TOOLS_BY_ROLE["fixer"], ("fix_read", "fix_edit", "fix_write", "fix_diff", "submit_fix", "ask_owner"))
        self.assertEqual(bottools.TOOLS_BY_ROLE["talk"], (
            "sls_plan", "sls_logs", "dws_tables", "dws_schema", "dws_query", "code_search", "code_read", "ask_owner",
        ))

    def test_every_offered_tool_has_a_spec_a_handler_and_a_label(self):
        for role, names in bottools.TOOLS_BY_ROLE.items():
            for name in names:
                self.assertIn(name, bottools.TOOL_SPECS, (role, name))
                self.assertIn(name, bottools.TOOL_LABEL, (role, name))
                self.assertIn(name, bottools._HANDLERS, (role, name))
                self.assertEqual(bottools.TOOL_SPECS[name]["function"]["name"], name)

    def test_capture_screen_says_it_looks_at_the_cloud_computers_window_and_never_the_whole_screen(self):
        spec = bottools.TOOL_SPECS["capture_screen"]["function"]
        description = spec["description"]
        for word in ("无影云", "企业微信", "云电脑的窗口", "不截整块屏幕", "mcode", "读图的模型", "只能看"):
            self.assertIn(word, description)
        parameters = spec["parameters"]
        self.assertEqual(parameters["required"], ["task"])
        self.assertEqual((parameters["properties"]["task"]["type"], parameters["properties"]["timeout"]["type"]), ("string", "integer"))

    def test_run_command_says_it_is_headless_and_cannot_see_the_screen(self):
        spec = bottools.TOOL_SPECS["run_command"]["function"]
        description = spec["description"]
        for word in ("无界面", "CLI", "文字结果", "看不到屏幕", "capture_screen"):
            self.assertIn(word, description)
        parameters = spec["parameters"]
        self.assertEqual(parameters["required"], ["task"])
        self.assertEqual((parameters["properties"]["task"]["type"], parameters["properties"]["timeout"]["type"]), ("string", "integer"))

    def test_the_labels_and_steps_are_short_chinese(self):
        self.assertEqual((bottools.TOOL_LABEL["capture_screen"], bottools.TOOL_LABEL["run_command"]), ("看屏幕", "跑命令"))
        self.assertEqual(bottools.step_label("capture_screen", {"task": "看企业微信左侧会话列表并截图"}), "看屏幕 · 看企业微信左侧会话列表并截图")
        self.assertEqual(bottools.step_label("run_command", {"task": "列出工作目录"}), "跑命令 · 列出工作目录")
        self.assertEqual(bottools.step_label("capture_screen", {}), "看屏幕")


class CaptureTests(unittest.TestCase):
    """capture_screen where mcode is: one pseudo-terminal turn whose pictures land in the home's upload directory."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.config = {
            "data_dir": self.tmp / "data", "values": {}, "bots_db": self.tmp / "bots.sqlite3", "mcode_bin": "/fake/mcode",
        }
        self.box = toolbox(self.config)
        # These runs are the ones a machine with mcode makes.
        present = mock.patch.object(bottools.botcli, "has_mcode", lambda mcode_bin="": True)
        present.start()
        self.addCleanup(present.stop)
        self.elsewhere = self.tmp / "elsewhere"
        self.elsewhere.mkdir()
        self.listed = self.elsewhere / "listed.png"
        self.listed.write_bytes(PNG + b"listed")

    def fake_tui(self, record: list[dict], result: dict[str, Any]):
        def run_tui(task, workdir, timeout=420, mcode_bin=""):
            record.append({"task": task, "workdir": Path(workdir), "timeout": timeout, "mcode_bin": mcode_bin})
            (Path(workdir) / "screen.png").write_bytes(PNG + b"work")
            (Path(workdir) / "notes.txt").write_text("不是图片", encoding="utf-8")
            return result
        return run_tui

    def test_a_capture_keeps_its_pictures_in_the_upload_directory(self):
        record: list[dict] = []
        result = {
            "ok": True, "state": "done", "seconds": 42.4,
            "result": {"summary": "看到 3 个会话", "screenshots": [str(self.listed), str(self.listed), str(self.elsewhere / "missing.png")]},
        }
        with mock.patch.object(bottools.botcli, "run_tui", self.fake_tui(record, result)):
            looked = self.box.call("capture_screen", {"task": "看企业微信左侧会话列表并截图"})
        self.assertTrue(looked["ok"], looked)
        self.assertIn("看到 3 个会话", looked["text"])
        self.assertEqual(len(looked["screenshots"]), 2)
        self.assertEqual(len(self.box.screenshots), 2)
        upload_root = (Path(self.config["data_dir"]) / "attachments").resolve()
        for entry in self.box.screenshots:
            path = Path(entry["path"])
            self.assertTrue(path.is_file())
            self.assertTrue(path.resolve().is_relative_to(upload_root))
            self.assertRegex(path.parent.name, r"^[0-9a-f]{12}$")
            self.assertRegex(path.name, r"^[\w.-]{1,120}$")
            self.assertEqual(entry["url"], f"/api/files/uploads/{path.parent.name}/{path.name}")
        kept = {Path(entry["path"]).read_bytes() for entry in self.box.screenshots}
        self.assertEqual(kept, {PNG + b"work", PNG + b"listed"})
        self.assertEqual(record[0]["task"], "看企业微信左侧会话列表并截图")
        self.assertEqual(record[0]["mcode_bin"], "/fake/mcode")
        self.assertEqual(record[0]["timeout"], 420)
        self.assertTrue(record[0]["workdir"].is_relative_to(Path(self.config["data_dir"]) / "capture"))
        self.assertIn("2 张图", looked["detail"])

    def test_each_capture_gets_a_fresh_work_folder(self):
        record: list[dict] = []
        result = {"ok": True, "state": "done", "seconds": 1.0, "result": {"summary": "没有图"}}
        with mock.patch.object(bottools.botcli, "run_tui", self.fake_tui(record, result)):
            first = self.box.call("capture_screen", {"task": "看一次"})
            second = self.box.call("capture_screen", {"task": "再看一次"})
        self.assertTrue(first["ok"] and second["ok"])
        self.assertNotEqual(record[0]["workdir"], record[1]["workdir"])

    def test_a_failed_capture_comes_back_as_a_failure_and_keeps_nothing(self):
        record: list[dict] = []
        result = {"ok": False, "error": "等了 420 秒，界面上还没有写出 result.json。", "state": "timeout"}
        with mock.patch.object(bottools.botcli, "run_tui", self.fake_tui(record, result)):
            looked = self.box.call("capture_screen", {"task": "看企业微信"})
        self.assertEqual((looked["ok"], looked["error"]), (False, "等了 420 秒，界面上还没有写出 result.json。"))
        self.assertEqual(self.box.screenshots, [])

    def test_a_capture_without_a_task_does_not_start_the_interface(self):
        called: list[Any] = []
        with mock.patch.object(bottools.botcli, "run_tui", lambda *args, **kwargs: called.append(args) or {"ok": True}):
            looked = self.box.call("capture_screen", {})
        self.assertFalse(looked["ok"])
        self.assertIn("task", looked["error"])
        self.assertEqual(called, [])

    def test_the_timeout_is_held_between_the_limits(self):
        record: list[dict] = []
        result = {"ok": True, "state": "done", "seconds": 1.0, "result": {"summary": "x"}}
        with mock.patch.object(bottools.botcli, "run_tui", self.fake_tui(record, result)):
            self.box.call("capture_screen", {"task": "看", "timeout": 5})
            self.box.call("capture_screen", {"task": "看", "timeout": 99999})
        self.assertEqual((record[0]["timeout"], record[1]["timeout"]), (30, 1800))

    def test_a_locator_may_not_call_the_mcode_tools(self):
        with mock.patch.object(bottools.botcli, "run_tui", lambda *args, **kwargs: self.fail("不该调用 mcode")), \
                mock.patch.object(bottools.botcli, "run_cli", lambda *args, **kwargs: self.fail("不该调用 mcode")):
            locator = toolbox(self.config, role="locator")
            for name in ("capture_screen", "run_command"):
                refused = locator.call(name, {"task": "看"})
                self.assertEqual((refused["ok"], refused["error"]), (False, f"没有这个工具：{name}"))


class LookThroughWindowTests(unittest.TestCase):
    """capture_screen where there is no mcode: the cloud computer's window is looked at, and that is all."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.config = {"data_dir": self.tmp / "data", "values": {}, "bots_db": self.tmp / "bots.sqlite3"}
        self.box = toolbox(self.config)
        absent = mock.patch.object(bottools.botcli, "has_mcode", lambda mcode_bin="": False)
        absent.start()
        self.addCleanup(absent.stop)
        asked: list[tuple[bytes, str]] = []
        readers: list[dict] = []

        def look(config: dict, question: str) -> dict:
            asked.append((config["data_dir"], question))
            readers.append(config.get("reader"))
            if "找不到窗口" in question:
                return {"ok": False, "error": "没找到「云电脑」在屏幕上的窗口。"}
            return {"ok": True, "shots": [{"number": 1680, "name": "cloudPhone-004", "data": PNG + b"window"}],
                    "text": "最上面是「新云犀-使用反馈群」，最新一条是五月说的。"}

        self.asked = asked
        self.readers = readers
        patcher = mock.patch.object(bottools.botmonitor, "look", look)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_picture_is_read_with_this_bots_own_model(self) -> None:
        self.box.call("capture_screen", {"task": "聊天列表最上面是哪个群？"})
        # What asks to see is what reads: the bot itself goes along as the reader, the rest of the configuration as it was.
        self.assertEqual(self.readers, [{"id": "m4", "name": "采集"}])
        self.assertEqual(self.asked[0][0], self.config["data_dir"])

    def test_a_look_shows_the_window_and_hands_back_what_was_read_from_it(self) -> None:
        with mock.patch.object(bottools.botcli, "run_tui", lambda *args, **kwargs: self.fail("没有 mcode，不开界面")):
            looked = self.box.call("capture_screen", {"task": "聊天列表最上面是哪个群？"})
        self.assertTrue(looked["ok"], looked)
        # The task is the question put to the picture, and the answer says it was a look, not a hand.
        self.assertEqual(self.asked[0][1], "聊天列表最上面是哪个群？")
        self.assertTrue(looked["text"].startswith("最上面是「新云犀-使用反馈群」，最新一条是五月说的。"))
        self.assertIn("只看了云电脑窗口的截图", looked["text"])
        self.assertIn("看云电脑窗口", looked["detail"])
        # The picture of the window is kept with the item, like any the owner pasted.
        self.assertEqual(len(self.box.screenshots), 1)
        kept = Path(self.box.screenshots[0]["path"])
        self.assertEqual(kept.read_bytes(), PNG + b"window")
        self.assertIn("window-1-1680", self.box.screenshots[0]["url"] + str(kept))

    def test_a_window_that_is_not_there_is_said_and_nothing_is_kept(self) -> None:
        looked = self.box.call("capture_screen", {"task": "找不到窗口"})
        self.assertEqual((looked["ok"], looked["error"]), (False, "没找到「云电脑」在屏幕上的窗口。"))
        self.assertEqual(self.box.screenshots, [])

    def test_a_look_without_a_task_does_not_even_look(self) -> None:
        looked = self.box.call("capture_screen", {})
        self.assertFalse(looked["ok"])
        self.assertIn("task", looked["error"])
        self.assertEqual(self.asked, [])


class CommandTests(unittest.TestCase):
    """run_command: one headless mcode turn whose answer comes back as text."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.config = {
            "data_dir": self.tmp / "data", "values": {}, "bots_db": self.tmp / "bots.sqlite3", "mcode_bin": "/fake/mcode",
        }
        self.box = toolbox(self.config)

    def test_a_command_hands_back_what_mcode_answered(self):
        record: list[dict] = []

        def run_cli(task, workdir, timeout=300, mcode_bin=""):
            record.append({"task": task, "workdir": Path(workdir), "timeout": timeout, "mcode_bin": mcode_bin})
            return {"ok": True, "status": "succeeded", "output": "目录里有 3 个文件"}

        with mock.patch.object(bottools.botcli, "run_cli", run_cli):
            ran = self.box.call("run_command", {"task": "列一下工作目录"})
        self.assertTrue(ran["ok"], ran)
        self.assertEqual(ran["text"], "目录里有 3 个文件")
        self.assertEqual(record[0]["task"], "列一下工作目录")
        self.assertEqual(record[0]["mcode_bin"], "/fake/mcode")
        self.assertEqual(record[0]["timeout"], 300)
        self.assertTrue(record[0]["workdir"].is_relative_to(Path(self.config["data_dir"]) / "capture"))
        self.assertEqual(self.box.screenshots, [])

    def test_a_command_uses_hlj_mcode_bin_from_the_home_when_the_launcher_found_none(self):
        record: list[dict] = []
        config = {**self.config, "mcode_bin": "", "values": {"HLJ_MCODE_BIN": "/named/by/home/mcode"}}

        def run_cli(task, workdir, timeout=300, mcode_bin=""):
            record.append(mcode_bin)
            return {"ok": True, "status": "succeeded", "output": "ok"}

        with mock.patch.object(bottools.botcli, "run_cli", run_cli):
            toolbox(config).call("run_command", {"task": "查"})
        self.assertEqual(record, ["/named/by/home/mcode"])

    def test_a_failed_command_comes_back_as_a_failure(self):
        with mock.patch.object(bottools.botcli, "run_cli", lambda *args, **kwargs: {"ok": False, "error": "mcode 退出码为 2，没有跑出结果。", "status": ""}):
            ran = self.box.call("run_command", {"task": "列一下"})
        self.assertEqual((ran["ok"], ran["error"]), (False, "mcode 退出码为 2，没有跑出结果。"))

    def test_a_command_without_a_task_does_not_start_mcode(self):
        called: list[Any] = []
        with mock.patch.object(bottools.botcli, "run_cli", lambda *args, **kwargs: called.append(args) or {"ok": True}):
            ran = self.box.call("run_command", {"task": "  "})
        self.assertFalse(ran["ok"])
        self.assertIn("task", ran["error"])
        self.assertEqual(called, [])

    def test_an_empty_answer_still_says_so(self):
        with mock.patch.object(bottools.botcli, "run_cli", lambda *args, **kwargs: {"ok": True, "status": "succeeded", "output": ""}):
            ran = self.box.call("run_command", {"task": "列一下"})
        self.assertTrue(ran["ok"])
        self.assertIn("没有返回文字结果", ran["text"])

    def test_the_timeout_is_held_between_the_limits(self):
        record: list[int] = []

        def run_cli(task, workdir, timeout=300, mcode_bin=""):
            record.append(timeout)
            return {"ok": True, "status": "succeeded", "output": "ok"}

        with mock.patch.object(bottools.botcli, "run_cli", run_cli):
            self.box.call("run_command", {"task": "查", "timeout": 1})
            self.box.call("run_command", {"task": "查", "timeout": "abc"})
            self.box.call("run_command", {"task": "查", "timeout": 5000})
        self.assertEqual(record, [30, 300, 1800])


if __name__ == "__main__":
    unittest.main()
