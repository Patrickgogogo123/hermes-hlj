#!/usr/bin/env python3
"""巡检的一轮：走到哪一步说得到，看到和想到的逐条记下来，历史记得住；截图看完就放手。"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import re
import struct
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botmodel  # noqa: E402
import botmonitor  # noqa: E402
import cuahelper  # noqa: E402

# 这台机器上有没有能点的手，不该左右测试：都当没有，原因用小助手的话说。
NO_HAND = ("", cuahelper.NOT_GRANTED)

KEEP_OUT: Any = None


def setUpModule() -> None:
    """跑的是真的一轮，可谁也没交代替身的手：测试里不去真的问系统、造小助手、叫起它、碰云电脑。
    不管这台机器给没给控制权限、屏幕锁没锁，都当什么手都没有、屏幕开着。"""
    global KEEP_OUT
    KEEP_OUT = mock.patch.multiple(cuahelper, trusted=lambda: False, ensure=lambda config: "测试里不叫小助手。", call=lambda *args, **kwargs: None,
                                   post=lambda *args, **kwargs: False, lift=lambda *args, **kwargs: "", ask_for_grant=lambda *args, **kwargs: None,
                                   locked=lambda *args, **kwargs: False, activate=lambda *args, **kwargs: False)
    KEEP_OUT.start()


def tearDownModule() -> None:
    KEEP_OUT.stop()



def home_config(tmp: Path) -> dict:
    (tmp / "hlj-team").mkdir(parents=True, exist_ok=True)
    return {"data_dir": tmp / "hlj-team", "triage_providers": {"zhipu": {"auth_env": "ZHIPU_API_KEY", "base_url": "https://example.test/v4"}},
            "values": {}}


def png(width: int, height: int) -> bytes:
    """A screenshot as far as its header goes: the signature, and the chunk that says how big it is."""
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) + b"\0" * 13


WHAT_WAS_READ = {"新云犀-使用反馈群": {"who": "希诺", "text": "怎么空白了"}, "门店新系统-反馈群": None}
# The cloud computer's window as the system lists it, and as it does not when the app is not open.
PANE = {"number": 1680, "name": "cloudPhone-004", "onscreen": True, "size": [426, 787]}
# The same window with other windows in front of it covering it whole, as the system says.
CLOUD_BOX = (893.0, 82.0, 1319.0, 869.0)
COVERED_PANE = {**PANE, "pid": 29638, "box": CLOUD_BOX, "covered": True}
CLOUD = {"kCGWindowNumber": 1680, "kCGWindowOwnerName": "云电脑", "kCGWindowName": "cloudPhone-004", "kCGWindowOwnerPID": 29638,
         "kCGWindowBounds": {"X": 893.0, "Y": 82.0, "Width": 426.0, "Height": 787.0}, "kCGWindowIsOnscreen": True}
OVER = {"X": 893.0, "Y": 82.0, "Width": 426.0, "Height": 787.0}


def standing(number: int, bounds: Any, **more: Any) -> dict:
    """A window of another app, on this screen, as the system lists it."""
    return {"kCGWindowNumber": number, "kCGWindowOwnerName": "别的应用", "kCGWindowName": "", "kCGWindowBounds": bounds, "kCGWindowIsOnscreen": True, **more}


def patched(test: unittest.TestCase, **what: Any) -> None:
    """Objects of the module swapped for the test's own ones, put back when the test is over."""
    stack = contextlib.ExitStack()
    test.addCleanup(stack.close)
    stack.enter_context(mock.patch.multiple(botmonitor, **what))


def read(config: dict, shot: bytes, groups: list[str]) -> dict:
    return {"ok": True, "read": {group: WHAT_WAS_READ.get(group) for group in groups}}


class SweepTest(unittest.TestCase):
    def run_round(self, config: dict, hand_over: Any = None) -> tuple[dict, list[tuple[str, str]]]:
        trail: list[tuple[str, str]] = []
        answer = botmonitor.sweep_round(
            config,
            hand_over=hand_over,
            windows=lambda app: [PANE],
            screenshot=lambda window: trail.append(("shot", str(window))) or png(3024, 1964),
            vision=read,
            stage=lambda word: trail.append(("stage", word)),
            note=lambda kind, text: trail.append((kind, text)),
            hand=lambda config: NO_HAND,
        )
        return answer, trail

    def test_a_round_says_where_it_is_and_what_it_reads_in_the_order_it_happens(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            answer, trail = self.run_round(config)
            self.assertTrue(answer["ok"])
            self.assertEqual(answer["new"], [{"group": "新云犀-使用反馈群", "who": "希诺", "text": "怎么空白了"}])
            # The window is captured by its number, then read: the whole round is on the trail in order.
            self.assertEqual(trail, [
                ("stage", "截屏…"),
                ("shot", "1680"),
                ("line", "截到「云电脑」的窗口 3024×1964"),
                ("stage", "让模型读聊天列表…"),
                ("line", "新云犀-使用反馈群：希诺：怎么空白了"),
                ("line", "门店新系统-反馈群：列表里没有"),
                ("stage", "比对基线…"),
                ("line", "新消息 · 新云犀-使用反馈群：希诺：怎么空白了"),
                # 没有能点的手：只交预览，并说清楚为什么、去哪里打开。
                ("line", botmonitor.NO_GRANT.format(why=cuahelper.NOT_GRANTED)),
            ])
            seen = json.loads((config["data_dir"] / "monitor-state.json").read_text("utf-8"))
            self.assertEqual(seen["groups"]["新云犀-使用反馈群"], {"who": "希诺", "text": "怎么空白了"})
            # The screenshot was looked at and let go: nothing of it is kept, and the answer does not name one.
            self.assertNotIn("shot", answer)
            self.assertEqual(sorted(path.name for path in (config["data_dir"]).iterdir()), ["monitor-state.json"])

    def test_a_round_that_sees_what_it_already_saw_makes_nothing_and_says_so(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            first, trail = self.run_round(config, hand_over=lambda news: {"ok": True})
            self.assertEqual(first["made"], ["新云犀-使用反馈群"])
            # The preview went on, and the full text waits for a hand that can click into it.
            self.assertEqual(trail[-4:], [("line", "新消息 · 新云犀-使用反馈群：希诺：怎么空白了"),
                                          ("line", botmonitor.NO_GRANT.format(why=cuahelper.NOT_GRANTED)),
                                          ("line", "交给采集 · 新云犀-使用反馈群：希诺：怎么空白了"),
                                          ("line", botmonitor.WAIT_LEFT.format(group="新云犀-使用反馈群"))])
            again, trail = self.run_round(config, hand_over=lambda news: self.fail("the same message is not handed over twice"))
            self.assertEqual((again["made"], again["new"]), ([], []))
            self.assertEqual(trail[-1], ("line", "没有新消息"))

    def test_news_the_intake_did_not_take_stays_new_for_the_next_round(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            old = {"who": "希诺", "text": "13800138004"}
            (config["data_dir"] / "monitor-state.json").write_text(json.dumps({"groups": {"新云犀-使用反馈群": old}}), "utf-8")
            busy = {"ok": False, "error": "它正在回复。等这一轮结束，或者先停止它。"}
            first, trail = self.run_round(config, hand_over=lambda news: busy)
            self.assertEqual((first["ok"], first["made"], first["handover"]), (True, [], busy["error"]))
            self.assertEqual(trail[-1], ("fail", "没能交给采集：它正在回复。等这一轮结束，或者先停止它。下一轮再交。"))
            # A hand-over that blows up is the same: said in the round, and the news is not lost.
            def blow(news: list[dict[str, str]]) -> dict:
                raise RuntimeError("boom")

            _, trail = self.run_round(config, hand_over=blow)
            self.assertEqual(trail[-1], ("fail", "没能交给采集：RuntimeError。下一轮再交。"))

            def baseline() -> dict:
                return json.loads((config["data_dir"] / "monitor-state.json").read_text("utf-8"))["groups"]["新云犀-使用反馈群"]

            self.assertEqual(baseline(), old)
            second, _ = self.run_round(config, hand_over=lambda news: {"ok": True})
            self.assertEqual(second["made"], ["新云犀-使用反馈群"])
            self.assertEqual(baseline(), {"who": "希诺", "text": "怎么空白了"})
            third, trail = self.run_round(config, hand_over=lambda news: self.fail("handed over once is handed over"))
            self.assertEqual(trail[-1], ("line", "没有新消息"))

    def test_two_readings_set_down_differently_are_one_message_and_one_word_apart_is_two(self) -> None:
        first = "@尔言 现在看服务正常了，15:50的异常我们看下"
        # A space after the comma; a comma wide in one reading and narrow in the next; a full-width space.
        self.assertTrue(botmonitor._same(first, first))
        self.assertTrue(botmonitor._same(first, "@尔言 现在看服务正常了， 15:50的异常我们看下"))
        self.assertTrue(botmonitor._same(first, "@尔言　现在看服务正常了, 15:50的异常我们看下"))
        # One word apart is another message — above all when it says the opposite.
        self.assertFalse(botmonitor._same(first, "@尔言 现在看服务不正常了，15:50的异常我们看下"))
        self.assertFalse(botmonitor._same("13800138005这个客户怎么不能录客资呀?", "13800138004这个客户怎么不能录客资呀?"))
        # Nothing read is nothing to go on.
        self.assertFalse(botmonitor._same(first, ""))
        self.assertFalse(botmonitor._same("", ""))

    def test_a_preview_cut_short_is_one_message_however_the_model_marks_the_cut(self) -> None:
        # Seen on the real cloud computer: one message was handed over a second time because one reading
        # ended in a single dot-character and the next one in three dots.
        old = "4 单被编辑清空成 NULL： C33010919lxLuLS（1,440→…"
        self.assertTrue(botmonitor._same(old, "4 单被编辑清空成 NULL：C33010919lxLuLS（1,440→..."))
        # Cut a few characters further on, or not cut at all: what stands before the cut is what is compared.
        self.assertTrue(botmonitor._same(old, "4 单被编辑清空成 NULL： C33010919lxLuLS（1,440→1,439）..."))
        self.assertTrue(botmonitor._same(old, "4 单被编辑清空成 NULL： C33010919lxLuLS（1,440→1,439）"))
        # A digit read differently before the cut is still another message.
        self.assertFalse(botmonitor._same(old, "4 单被编辑清空成 NULL： C33010919lxLuLS（1,439→..."))
        # A reading that is whole is not the start of a longer one: that is another message said after it.
        self.assertFalse(botmonitor._same("[图片]", "[图片][图片]13800138003 微信绑上了..."))

    def test_the_same_message_read_by_another_model_with_another_hand_is_one_message(self) -> None:
        # Seen on the real cloud computer when the reading went over to the intake's own model: an order number read with a
        # lowercase l by one model and with a capital I by the next, a bracket one reading put in and the other left out.
        self.assertTrue(botmonitor._same("4 单被编辑清空成 NULL： C33010919lxLuLS（1,440→…", "4 单被编辑清空成 NULL: C33010919IxLuLS（1,440→..."))
        self.assertTrue(botmonitor._same("[图片][图片]13800138003 微信绑上了怎么还显示未建...", "[图片][图片][13800138003 微信绑上了怎么还显示未建..."))
        # A word read in another case is the same word.
        self.assertTrue(botmonitor._same("后台返回 NULL 了", "后台返回 null 了"))
        # A digit read differently is still another message.
        self.assertFalse(botmonitor._same("订单 C33010919 已取消", "订单 C33010918 已取消"))

    def test_attachment_marks_are_no_part_of_what_a_message_says(self) -> None:
        # Seen on the real cloud computer: the list's preview of one message, read in full by the client already, was taken
        # for news — the preview wrote a mark for each of its two pictures, and what was read inside wrote one.
        preview = "[图片][图片]13800138003 微信绑上了怎么还显示未建..."
        read = "[图片]13800138003 微信绑上了怎么还显示未建联呀 麻烦帮忙看看吧~@楼高"
        self.assertTrue(botmonitor._same(preview, read))
        self.assertTrue(botmonitor._same("[文档]策划相关改造培训文档 20261210", "策划相关改造培训文档 20261210"))
        # Where marks are all a message says, they are what is compared: the same however many, and not any other message.
        self.assertTrue(botmonitor._same("[图片]", "[图片][图片]"))
        self.assertFalse(botmonitor._same("[图片]", "[图片]换单显示这个提示，麻烦帮忙看看"))

    def test_a_cut_marked_another_way_is_not_news_and_is_not_handed_over_again(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            old = {"who": "方舟", "text": "4 单被编辑清空成 NULL： C33010919lxLuLS（1,440→…", "unread": 20}
            # The next round's reading, by another model: the cut marked another way, and a look-alike glyph in the number.
            again = {"who": "方舟", "text": "4 单被编辑清空成 NULL: C33010919IxLuLS（1,440→...", "unread": 20}
            before = dict(WHAT_WAS_READ)
            try:
                WHAT_WAS_READ["新云犀-使用反馈群"] = old
                first, _ = self.run_round(config, hand_over=lambda news: {"ok": True})
                WHAT_WAS_READ["新云犀-使用反馈群"] = again
                second, trail = self.run_round(config, hand_over=lambda news: self.fail("one message is handed over once"))
            finally:
                WHAT_WAS_READ.clear()
                WHAT_WAS_READ.update(before)
            self.assertEqual(first["made"], ["新云犀-使用反馈群"])
            self.assertEqual((second["new"], second["made"]), ([], []))
            self.assertEqual(trail[-1], ("line", "没有新消息"))

    def test_a_reading_that_merely_wobbled_is_not_news_and_does_not_move_the_baseline(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            firm = {"who": "希诺", "text": "现在看服务正常了，15:50的异常我们看下"}
            wobble = {"who": "希诺", "text": "现在看服务正常了， 15:50的异常我们看下"}
            before = dict(WHAT_WAS_READ)
            try:
                WHAT_WAS_READ["新云犀-使用反馈群"] = firm
                first, _ = self.run_round(config, hand_over=lambda news: {"ok": True})
                WHAT_WAS_READ["新云犀-使用反馈群"] = wobble
                second, trail = self.run_round(config, hand_over=lambda news: self.fail("a wobble is not news"))
            finally:
                WHAT_WAS_READ.clear()
                WHAT_WAS_READ.update(before)
            self.assertEqual(first["made"], ["新云犀-使用反馈群"])
            self.assertEqual((second["new"], second["made"]), ([], []))
            self.assertEqual(trail[-1], ("line", "没有新消息"))
            # The first reading stays the one on record, so that wobble does not add up from round to round.
            kept = json.loads((config["data_dir"] / "monitor-state.json").read_text("utf-8"))["groups"]["新云犀-使用反馈群"]
            self.assertEqual(kept, firm)

    def test_a_screenshot_failure_says_so_before_anything_is_read(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            stages: list[str] = []
            lines: list[tuple[str, str]] = []
            answer = botmonitor.sweep_round(config, windows=lambda app: [PANE], screenshot=lambda window: None,
                                            vision=lambda *args: self.fail("nothing to read"),
                                            stage=stages.append, note=lambda kind, text: lines.append((kind, text)))
            self.assertFalse(answer["ok"])
            self.assertIn("截屏", str(answer["error"]))
            self.assertEqual((stages, lines), (["截屏…"], []))

    def test_a_window_that_is_not_there_ends_the_round_with_the_reason(self) -> None:
        # Not opened, and opened but off the screen: neither is a screen to read, and neither is read.
        for opened, why in (([], "没找到「云电脑」的窗口。"),
                            ([{"number": 7, "name": "", "onscreen": False, "size": [500, 500]}], "「云电脑」的窗口不在屏幕上。")):
            with self.subTest(opened=opened), tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
                config = home_config(Path(tmp))
                answer = botmonitor.sweep_round(config, windows=lambda app: opened,
                                                screenshot=lambda window: self.fail("nothing to capture"),
                                                vision=lambda *args: self.fail("nothing to read"))
                self.assertEqual(answer, {"ok": False, "error": why})
                self.assertFalse((config["data_dir"] / "monitor-state.json").exists())

    def test_the_app_whose_window_is_read_comes_from_the_configuration(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            self.assertEqual(botmonitor.read(config)["app"], "云电脑")
            asked: list[str] = []
            find = lambda app: asked.append(app) or []  # noqa: E731 - handed to three rounds
            botmonitor.sweep_round(config, windows=find, screenshot=lambda window: self.fail("no window to capture"), vision=lambda *args: self.fail("nothing to read"))
            self.assertEqual(asked, ["云电脑"])
            botmonitor.save(config, {"groups": ["狸猫"], "app": "无影云电脑"})
            asked.clear()
            botmonitor.sweep_round(config, windows=find, screenshot=lambda window: self.fail("no window to capture"), vision=lambda *args: self.fail("nothing to read"))
            self.assertEqual(asked, ["无影云电脑"])
            # The page only moves groups and the rhythm: the app it was set to stays.
            saved = botmonitor.save(config, {"groups": ["狸猫", "门店新系统-反馈群"]})
            self.assertEqual((saved[0]["ok"], saved[0]["app"], saved[0]["groups"]), (True, "无影云电脑", ["狸猫", "门店新系统-反馈群"]))

    def test_out_of_every_window_the_ones_that_could_hold_the_chat_list_are_picked_biggest_first(self) -> None:
        listed = [
            {"kCGWindowNumber": 1, "kCGWindowOwnerName": "ZCode", "kCGWindowName": "ZCode", "kCGWindowBounds": {"Width": 1440, "Height": 784}, "kCGWindowIsOnscreen": True},
            {"kCGWindowNumber": 1680, "kCGWindowOwnerName": "云电脑", "kCGWindowName": "cloudPhone-004", "kCGWindowBounds": {"Width": 426.0, "Height": 787.0}, "kCGWindowIsOnscreen": True},
            {"kCGWindowNumber": 1689, "kCGWindowOwnerName": "云电脑", "kCGWindowName": "", "kCGWindowBounds": {"Width": 1440, "Height": 30}},
            {"kCGWindowNumber": 1682, "kCGWindowOwnerName": "云电脑", "kCGWindowName": "", "kCGWindowBounds": {"Width": 500, "Height": 500}, "kCGWindowIsOnscreen": False},
            {"kCGWindowNumber": 1681, "kCGWindowOwnerName": "云电脑", "kCGWindowName": None, "kCGWindowBounds": {"Width": 0, "Height": 0}},
            {"kCGWindowNumber": 1700, "kCGWindowOwnerName": "云电脑", "kCGWindowName": "cloudPhone-005", "kCGWindowBounds": {"Width": 900.0, "Height": 900.0}, "kCGWindowIsOnscreen": True},
        ]
        self.assertEqual(botmonitor._pick(listed, "云电脑"), [
            {"number": 1700, "name": "cloudPhone-005", "onscreen": True, "size": [900, 900]},
            {"number": 1680, "name": "cloudPhone-004", "onscreen": True, "size": [426, 787]},
        ])
        self.assertEqual(botmonitor._pick(listed, "无影云电脑"), [])
        # Asked of the system itself, for an app that is not running, the answer is nobody — on any system.
        self.assertEqual(botmonitor._windows("没有这个应用-hlj-test"), [])

    def test_with_two_windows_a_group_is_read_once_and_keeps_what_the_first_said(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            lines: list[tuple[str, str]] = []
            second = {"number": 1700, "name": "cloudPhone-005", "onscreen": True, "size": [900, 900]}
            first_shot = png(100 + PANE["number"], 50)
            answer = botmonitor.sweep_round(
                config, windows=lambda app: [PANE, second], screenshot=lambda window: png(100 + window, 50),
                vision=lambda config, shot, groups: {"ok": True, "read": {
                    "新云犀-使用反馈群": {"who": "希诺", "text": "怎么空白了" if shot == first_shot else "另一句"},
                    "门店新系统-反馈群": None if shot == first_shot else {"who": "方舟", "text": "服务正常了"}}},
                note=lambda kind, text: lines.append((kind, text)))
            self.assertEqual(answer["new"], [{"group": "新云犀-使用反馈群", "who": "希诺", "text": "怎么空白了"},
                                             {"group": "门店新系统-反馈群", "who": "方舟", "text": "服务正常了"}])
            self.assertEqual(lines[:3], [("line", "截到「云电脑」的窗口 1780×50"), ("line", "截到「云电脑」的窗口 1800×50"),
                                         ("line", "新云犀-使用反馈群：希诺：怎么空白了")])

    def test_a_screenshot_that_is_not_a_png_is_still_said_to_be_a_window(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            lines: list[tuple[str, str]] = []
            botmonitor.sweep_round(config, windows=lambda app: [PANE], screenshot=lambda window: b"not a png", vision=read,
                                   note=lambda kind, text: lines.append((kind, text)))
            self.assertEqual(lines[0], ("line", "截到「云电脑」的窗口（看不出大小）"))

    def test_the_screen_is_handed_over_as_the_model_thinks_it_and_then_answers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            asked: list[dict] = []

            def complete(config: dict, bot: dict, messages: list, timeout: int = 120, on_delta: Any = None) -> dict:
                asked.append({"bot": bot, "timeout": timeout})
                on_delta("think", "Looking for the chat list")
                on_delta("think", "… three groups.")
                on_delta("say", '{"狸猫": {"who": "狸猫", "text": "在吗"}}')
                return {"role": "assistant", "content": '{"狸猫": {"who": "狸猫", "text": "在吗"}}', "reasoning_content": "Looking for the chat list… three groups."}

            original = botmodel.complete
            botmodel.complete = complete  # type: ignore[assignment]
            try:
                seen: list[tuple[str, str]] = []
                answer = botmonitor._vision_read(config, b"png", ["狸猫"], note=lambda kind, text: seen.append((kind, text)))
            finally:
                botmodel.complete = original  # type: ignore[assignment]
            self.assertEqual(answer, {"ok": True, "read": {"狸猫": {"who": "狸猫", "text": "在吗"}}})
            self.assertEqual(seen, [("think", "Looking for the chat list"), ("think", "… three groups."),
                                    ("say", '{"狸猫": {"who": "狸猫", "text": "在吗"}}')])
            self.assertEqual(asked, [{"bot": botmonitor.READER, "timeout": 120}])


class ReaderTest(unittest.TestCase):
    """Reading the screen and taking things in are one thing: the screen is read with the intake bot's own model, which
    the panel names in the configuration as `reader`; with the bot's own where a bot asks to see the screen; with the
    one this module brings only where neither is there to say."""

    INTAKE = {"id": "m4", "name": "采集", "provider": "zhipu", "model": "glm-5.4", "params": {"enable_thinking": True}}

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory(prefix="hlj-monitor-")
        self.addCleanup(scratch.cleanup)
        self.config = home_config(Path(scratch.name))
        self.bound = {**self.config, "reader": self.INTAKE}
        self.asked: list[dict] = []
        original = botmodel.complete

        def complete(config: dict, bot: dict, messages: list, timeout: int = 120, on_delta: Any = None) -> dict:
            self.asked.append(dict(bot))
            return {"role": "assistant", "content": '{"狸猫": {"who": "狸猫", "text": "在吗"}, "page": "list", "title": "消息"}'}

        botmodel.complete = complete  # type: ignore[assignment]
        self.addCleanup(setattr, botmodel, "complete", original)

    def test_what_reads_is_the_model_the_configuration_names_and_otherwise_the_one_brought(self) -> None:
        self.assertEqual(botmonitor.reader(self.bound), self.INTAKE)
        self.assertEqual(botmonitor.reader(self.config), botmonitor.READER)
        # Named, but with no model to its name: as good as not named.
        self.assertEqual(botmonitor.reader({**self.config, "reader": {"id": "m4", "name": "采集"}}), botmonitor.READER)

    def test_every_reading_of_the_screen_goes_to_that_model(self) -> None:
        self.assertTrue(botmonitor._vision_read(self.bound, b"png", ["狸猫"])["ok"])
        self.assertTrue(botmonitor._see(self.bound, b"png")["ok"])
        self.assertTrue(botmonitor._ask_screen(self.bound, b"png", "最上面是哪个群？")["ok"])
        self.assertEqual(self.asked, [self.INTAKE, self.INTAKE, self.INTAKE])

    def test_a_reader_on_a_provider_that_is_not_configured_is_said_before_anything_is_asked(self) -> None:
        elsewhere = {**self.bound, "reader": {**self.INTAKE, "provider": "dashscope"}}
        said = {"ok": False, "error": "没有配置通义千问的服务商。"}
        self.assertEqual(botmonitor._vision_read(elsewhere, b"png", ["狸猫"]), said)
        self.assertEqual(botmonitor._see(elsewhere, b"png"), said)
        self.assertEqual(botmonitor._ask_screen(elsewhere, b"png", "看什么"), said)
        self.assertEqual(self.asked, [])
        # The one brought reads with 智谱, and says so where 智谱 is not configured.
        self.assertEqual(botmonitor._see({**self.config, "triage_providers": {}}, b"png"), {"ok": False, "error": "没有配置智谱的服务商。"})


class LookTest(unittest.TestCase):
    """A bot asking to see the screen: it is shown the cloud computer's window, and answered from that picture."""

    def test_a_question_is_answered_from_a_capture_of_the_window(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            seen: list[tuple[bytes, str]] = []
            answer = botmonitor.look(config, "聊天列表最上面是哪个群？", windows=lambda app: [PANE], screenshot=lambda window: png(426, 787),
                                     vision=lambda config, data, question: seen.append((data, question)) or {"ok": True, "text": "新云犀-使用反馈群。"})
            self.assertEqual(answer, {"ok": True, "shots": [{"number": 1680, "name": "cloudPhone-004", "data": png(426, 787)}],
                                      "text": "新云犀-使用反馈群。"})
            self.assertEqual(seen, [(png(426, 787), "聊天列表最上面是哪个群？")])

    def test_no_window_to_look_at_and_a_model_that_does_not_answer_are_said(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            gone = botmonitor.look(config, "看什么", windows=lambda app: [{"number": 7, "name": "", "onscreen": False, "size": [500, 500]}],
                                  screenshot=lambda window: self.fail("nothing to capture"))
            self.assertEqual(gone, {"ok": False, "error": "「云电脑」的窗口不在屏幕上。"})
            blind = botmonitor.look(config, "看什么", windows=lambda app: [PANE], screenshot=lambda window: png(4, 4),
                                   vision=lambda config, data, question: {"ok": False, "error": "读图的模型没有答上来（MODEL_RATE_LIMITED）。"})
            self.assertEqual(blind, {"ok": False, "error": "读图的模型没有答上来（MODEL_RATE_LIMITED）。"})

    def test_the_question_goes_to_the_reading_model_with_the_picture_and_a_word_against_guessing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            sent: list[tuple[dict, list]] = []
            original = botmodel.complete
            replies = [
                lambda *args, **kwargs: sent.append((args[1], args[2])) or {"role": "assistant", "content": "看到了两个群。"},
                lambda *args, **kwargs: (_ for _ in ()).throw(botmodel.ModelError("MODEL_NO_QUOTA")),
                lambda *args, **kwargs: {"role": "assistant", "content": "  "},
            ]
            answers = []
            try:
                for reply in replies:
                    botmodel.complete = reply  # type: ignore[assignment]
                    answers.append(botmonitor._ask_screen(config, b"png-bytes", "有几个群？"))
            finally:
                botmodel.complete = original  # type: ignore[assignment]
            bot, messages = sent[0]
            text, picture = messages[0]["content"]
            self.assertEqual(bot, botmonitor.READER)
            self.assertIn("有几个群？", text["text"])
            self.assertIn("不要猜", text["text"])
            self.assertEqual(picture["image_url"]["url"], "data:image/png;base64," + base64.b64encode(b"png-bytes").decode("ascii"))
            self.assertEqual(answers[0], {"ok": True, "text": "看到了两个群。"})
            self.assertEqual((answers[1]["ok"], "MODEL_NO_QUOTA" in answers[1]["error"]), (False, True))
            self.assertEqual(answers[2], {"ok": False, "error": "读图的模型没有说出看到了什么。"})

class CoveredTest(unittest.TestCase):
    """A window covered whole by other windows stands still: the round brings it out before it reads, and never reads the frame it was stuck on."""

    def round(self, tmp: str, idle: float, shot: Any, raise_: Any = "System Events") -> tuple[dict, list, list]:
        lines: list[tuple[str, str]] = []
        raised: list[dict] = []
        patched(self, _idle_seconds=lambda: idle, _raise=lambda pane: raised.append(pane) or (raise_(pane) if callable(raise_) else raise_), RAISE_POLL=0)
        answer = botmonitor.sweep_round(home_config(Path(tmp)), windows=lambda app: [dict(COVERED_PANE)], screenshot=shot, vision=read,
                                        note=lambda kind, text: lines.append((kind, text)))
        return answer, lines, raised

    def test_whether_the_windows_in_front_cover_a_window_whole(self) -> None:
        whole = standing(1, OVER)
        top, rest = standing(2, {"X": 893.0, "Y": 82.0, "Width": 426.0, "Height": 400.0}), standing(3, {"X": 893.0, "Y": 482.0, "Width": 426.0, "Height": 387.0})
        strip = standing(4, {"X": 893.0, "Y": 82.0, "Width": 426.0, "Height": 739.0})
        self.assertTrue(botmonitor._covered(CLOUD_BOX, [whole]))
        self.assertTrue(botmonitor._covered(CLOUD_BOX, [top, rest]))
        self.assertTrue(botmonitor._covered(CLOUD_BOX, [strip, top, whole]))
        # A corner left showing is enough for the window to go on drawing.
        self.assertFalse(botmonitor._covered(CLOUD_BOX, [strip]))
        self.assertFalse(botmonitor._covered(CLOUD_BOX, [strip, top]))
        # The Dock's kind of window, a see-through one and one that is not on this screen do not stop a window from drawing.
        self.assertFalse(botmonitor._covered(CLOUD_BOX, [standing(5, OVER, kCGWindowLayer=3)]))
        self.assertFalse(botmonitor._covered(CLOUD_BOX, [standing(6, OVER, kCGWindowAlpha=0.5)]))
        self.assertFalse(botmonitor._covered(CLOUD_BOX, [standing(7, OVER, kCGWindowIsOnscreen=False)]))
        self.assertFalse(botmonitor._covered(CLOUD_BOX, [standing(8, None)]))
        self.assertFalse(botmonitor._covered(CLOUD_BOX, [{"kCGWindowNumber": 9}]))
        self.assertFalse(botmonitor._covered(CLOUD_BOX, []))
        self.assertFalse(botmonitor._covered(None, [whole]))
        self.assertFalse(botmonitor._covered((10.0, 10.0, 10.0, 40.0), [whole]))

    def test_what_the_system_says_stands_in_front_is_kept_with_the_window(self) -> None:
        rows = [standing(1, {"X": 0.0, "Y": 30.0, "Width": 1440.0, "Height": 791.0}), CLOUD, standing(9, {"X": 0.0, "Y": 0.0, "Width": 1440.0, "Height": 30.0})]
        patched(self, _listed=lambda: rows)
        pane = botmonitor._windows("云电脑")[0]
        self.assertEqual((pane["number"], pane["pid"], pane["box"], pane["covered"]), (1680, 29638, CLOUD_BOX, False))
        patched(self, _listed=lambda: [rows[0], standing(2, {"X": 893.0, "Y": 821.0, "Width": 426.0, "Height": 48.0}), CLOUD])
        self.assertTrue(botmonitor._windows("云电脑")[0]["covered"])

    def test_with_the_screen_locked_a_covered_window_is_left_alone_and_it_is_said_to_be_the_lock_not_the_grant(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            trail: list[tuple[str, str]] = []
            raised: list[dict] = []
            with mock.patch.object(cuahelper, "locked", lambda *args, **kwargs: True), \
                    mock.patch.object(botmonitor, "_raise", lambda pane: raised.append(dict(pane)) or "辅助功能"), \
                    mock.patch.object(botmonitor, "_idle_seconds", lambda: 600.0), mock.patch.object(botmonitor, "_screenshot", lambda window: self.fail("captured")):
                answer = botmonitor.sweep_round(config, windows=lambda app: [dict(COVERED_PANE)], vision=read, note=lambda kind, text: trail.append((kind, text)))
            # Nothing is brought out, nothing is captured, the owner is not sent to the settings: the screen is locked, and that is that until they come back.
            self.assertEqual(answer, {"ok": False, "error": botmonitor.LOCKED_COVERED.format(app="云电脑"), "waits": True})
            self.assertEqual((raised, trail), ([], []))

    def test_a_covered_window_is_brought_out_and_only_the_picture_that_moved_is_read(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            taken: list[bytes] = []

            def raise_(pane: dict) -> str:
                taken.append(b"brought out")
                return "System Events"

            def shot(window: int) -> bytes:
                return b"stuck frame" if not taken else b"now"

            answer, lines, raised = self.round(tmp, idle=600.0, shot=shot, raise_=raise_)
            self.assertEqual(raised, [COVERED_PANE])
            self.assertEqual(taken, [b"brought out"])
            self.assertEqual(answer["new"], [{"group": "新云犀-使用反馈群", "who": "希诺", "text": "怎么空白了"}])
            self.assertIn(("line", "窗口被完全挡住了，画面停着：把它提到前面…"), lines)
            self.assertEqual([text for kind, text in lines if "截到" in text], ["截到「云电脑」的窗口（看不出大小）"])

    def test_the_owner_at_the_keyboard_is_not_disturbed_and_the_round_says_why(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            answer, lines, raised = self.round(tmp, idle=12.0, shot=lambda window: self.fail("nothing captured while the owner types"))
            self.assertEqual(raised, [])
            self.assertEqual(answer, {"ok": False, "error": botmonitor.BUSY.format(app="云电脑")})
            self.assertEqual(lines, [("line", "窗口被完全挡住了，画面停着：把它提到前面…")])
            self.assertFalse((Path(tmp) / "hlj-team" / "monitor-state.json").exists())

    def test_a_window_that_cannot_be_brought_out_ends_the_round_with_what_to_do(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            answer, lines, raised = self.round(tmp, idle=600.0, shot=lambda window: b"stuck frame", raise_="")
            self.assertEqual(raised, [COVERED_PANE])
            self.assertEqual(answer, {"ok": False, "error": botmonitor.COVERED.format(app="云电脑")})
            self.assertEqual(lines, [("line", "窗口被完全挡住了，画面停着：把它提到前面…")])

    def test_a_window_brought_out_whose_picture_does_not_move_is_not_read(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            answer, lines, _ = self.round(tmp, idle=600.0, shot=lambda window: b"stuck frame")
            self.assertEqual(answer, {"ok": False, "error": botmonitor.STILL.format(app="云电脑")})

    def test_a_picture_exactly_like_the_round_before_is_brought_out_and_read_again(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            self.assertTrue(botmonitor.sweep_round(config, windows=lambda app: [dict(PANE)], screenshot=lambda window: b"same frame", vision=read)["ok"])
            state = config["data_dir"] / "monitor-state.json"
            kept = json.loads(state.read_text("utf-8"))
            # The round before is put a while back: a picture that has not changed since then is a picture standing still.
            kept["shot"]["at"] = time.time() - botmonitor.SHOT_LEAST - 1
            state.write_text(json.dumps(kept), "utf-8")
            moved: list[str] = []
            lines: list[tuple[str, str]] = []
            patched(self, _idle_seconds=lambda: 600.0, _raise=lambda pane: moved.append("out") or "辅助功能", RAISE_POLL=0)
            answer = botmonitor.sweep_round(config, windows=lambda app: [dict(PANE)], screenshot=lambda window: b"same frame" if not moved else b"another frame",
                                            vision=lambda config, shot, groups: {"ok": True, "read": {"新云犀-使用反馈群": None, "门店新系统-反馈群": {"who": "方舟", "text": "服务正常了" if moved else "还是那句"}}},
                                            note=lambda kind, text: lines.append((kind, text)))
            self.assertEqual(moved, ["out"])
            self.assertEqual(answer["new"], [{"group": "门店新系统-反馈群", "who": "方舟", "text": "服务正常了"}])
            self.assertIn(("line", "这一帧和上一轮一模一样，画面停着：把它提到前面再看一次…"), lines)
            self.assertEqual(json.loads(state.read_text("utf-8"))["shot"]["digest"], botmonitor._digest([b"another frame"]))

    def test_a_picture_that_stood_still_and_cannot_be_moved_leaves_the_baseline_where_it_was(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            first = botmonitor.sweep_round(config, windows=lambda app: [dict(PANE)], screenshot=lambda window: b"same frame", vision=read)
            state = config["data_dir"] / "monitor-state.json"
            before = json.loads(state.read_text("utf-8"))["groups"]
            kept = json.loads(state.read_text("utf-8"))
            kept["shot"]["at"] = time.time() - botmonitor.SHOT_LEAST - 1
            state.write_text(json.dumps(kept), "utf-8")
            patched(self, _idle_seconds=lambda: 600.0, _raise=lambda pane: "")
            again = botmonitor.sweep_round(config, windows=lambda app: [dict(PANE)], screenshot=lambda window: b"same frame", vision=read)
            self.assertEqual(again, {"ok": False, "error": botmonitor.COVERED.format(app="云电脑")})
            self.assertEqual(json.loads(state.read_text("utf-8"))["groups"], before)
            self.assertEqual(first["new"], [{"group": "新云犀-使用反馈群", "who": "希诺", "text": "怎么空白了"}])

    def test_a_bot_looking_while_the_owner_types_is_told_and_shown_nothing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            patched(self, _idle_seconds=lambda: 3.0)
            answer = botmonitor.look(home_config(Path(tmp)), "看什么", windows=lambda app: [dict(COVERED_PANE)], screenshot=lambda window: self.fail("nothing captured"),
                                    vision=lambda *args: self.fail("nothing read"))
            self.assertEqual(answer, {"ok": False, "error": botmonitor.BUSY.format(app="云电脑")})

    def test_a_sleeping_screen_is_lit_for_the_capture_and_put_back_to_sleep(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            events: list[str] = []
            asleep = {"now": True}

            def wake() -> bool:
                events.append("wake")
                asleep["now"] = False
                return True

            def capture(window: int) -> bytes:
                events.append("capture")
                self.assertFalse(asleep["now"])
                return png(3024, 1964)

            patched(self, _display_asleep=lambda: asleep["now"], _wake_display=wake, _sleep_display=lambda: events.append("sleep"), _screenshot=capture)
            lines: list[tuple[str, str]] = []
            answer = botmonitor.sweep_round(home_config(Path(tmp)), windows=lambda app: [dict(PANE)], vision=read, note=lambda kind, text: lines.append((kind, text)))
            self.assertEqual(events, ["wake", "capture", "sleep"])
            self.assertEqual(lines[0], ("line", "屏幕睡着了：叫醒它来截一张…"))
            self.assertTrue(answer["ok"])


class ScheduleTest(unittest.TestCase):
    """The rhythm by band of the week: often in working hours, slower after work, at night and at the weekend, never nowhere."""

    def at(self, text: str) -> datetime:
        return datetime.fromisoformat(text)

    def test_the_rhythm_follows_the_band_of_the_moment(self) -> None:
        bands = botmonitor._schedule(None)
        self.assertEqual([band["every"] for band in bands], [20, 30, 60, 60])
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-14T10:00")), (20, "工作时间"))
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-18T19:00")), (30, "下班后"))
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-19T02:30")), (60, "周末"))
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-19T10:00")), (60, "周末"))
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-20T23:59")), (60, "周末"))
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-21T09:00")), (20, "工作时间"))
        self.assertEqual([band["days"] for band in bands], ["周一到周五", "周一到周五", "周一到周五", "周六、周日"])

    def test_a_band_may_run_past_midnight_take_some_days_only_or_all_day(self) -> None:
        bands = botmonitor._schedule([{"name": "上午", "days": [1, 3], "from": "08:00", "to": "12:00", "every": 10},
                                      {"name": "通宵", "days": [2], "from": "22:00", "to": "02:00", "every": 15},
                                      {"name": "其余", "days": "everyday", "every": 45}])
        self.assertEqual([band["days"] for band in bands], ["周一、周三", "周二", "每天"])
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-16T09:00")), (10, "上午"))
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-15T23:00")), (15, "通宵"))
        # The small hours after a band that runs past midnight belong to the day they fall on.
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-16T01:00")), (45, "其余"))
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-15T09:00")), (45, "其余"))
        nights = botmonitor._schedule([{"name": "通宵", "days": [2, 3], "from": "22:00", "to": "02:00", "every": 15}])
        self.assertEqual(botmonitor.rhythm(nights, self.at("2026-12-16T01:00")), (15, "通宵"))
        self.assertEqual(botmonitor.rhythm(nights, self.at("2026-12-16T02:00")), (0, ""))
        self.assertEqual(botmonitor.rhythm(bands, self.at("2026-12-17T09:00")), (45, "其余"))

    def test_bands_that_are_not_bands_are_not_kept(self) -> None:
        for bad in ({"days": "sometime", "every": 20}, {"days": [0], "every": 20}, {"days": "周一", "every": 20}, {"from": "9am", "to": "17:00", "every": 20},
                    {"from": "09:00", "every": 20}, {"from": "09:00", "to": "09:00", "every": 20}, {"from": "25:00", "to": "26:00", "every": 20},
                    {"every": 0}, {"every": True}, {"every": "20"}, {"from": "09:00", "to": "17:00"}, "everyday", None):
            with self.subTest(bad=bad):
                self.assertIsNone(botmonitor._band(bad))
        self.assertEqual(botmonitor._band({"days": "weekend", "every": 90}), {"name": "", "days": [6, 7], "from": None, "to": None, "every": 90})
        self.assertEqual(botmonitor._band({"name": "夜里" * 30, "days": [5, 5, 6], "from": "23:00", "to": "24:00", "every": 60}),
                         {"name": "夜里" * 10, "days": [5, 6], "from": 23 * 60, "to": 24 * 60, "every": 60})
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            (config["data_dir"] / "monitor.json").write_text(json.dumps({"groups": ["狸猫"], "schedule": [{"days": "weekend", "every": 2000}]}), "utf-8")
            self.assertEqual([band["every"] for band in botmonitor.read(config)["schedule"]], [20, 30, 60, 60])

    def test_a_home_without_a_configuration_watches_the_factory_groups_at_the_factory_rhythm(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            patched(self, os=mock.Mock(environ={}))
            watch = botmonitor.read(config)
            self.assertEqual((watch["groups"], watch["defaulted"], watch["interval"], watch["app"]), (["新云犀-使用反馈群", "门店新系统-反馈群"], True, 20, "云电脑"))
            self.assertEqual((watch["rhythm"]["every"], watch["schedule"][0]["name"]), (watch["rhythm"]["every"], "工作时间"))
            self.assertEqual(watch["rhythm"]["rule"] in ("工作时间", "下班后", "夜里", "周末"), True)

    def test_a_test_environment_runs_every_few_minutes_whatever_the_band(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            botmonitor.save(config, {"groups": ["狸猫"]})
            for value in ("3",):
                with self.subTest(value=value), mock.patch.dict(os.environ, {botmonitor.TEST_INTERVAL: value}):
                    self.assertEqual(botmonitor.read(config)["rhythm"], {"every": 3, "rule": "测试环境"})
            for value in ("0", "often", "", "721"):
                with self.subTest(value=value), mock.patch.dict(os.environ, {botmonitor.TEST_INTERVAL: value}):
                    pace = botmonitor.read(config)["rhythm"]
                self.assertIn((pace["every"], pace["rule"]), ((20, "工作时间"), (30, "下班后"), (60, "夜里"), (60, "周末")))

    def test_saving_keeps_the_bands_the_app_and_the_rhythm_and_refuses_what_is_not_a_band(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            bands = [{"name": "营业时间", "days": "everyday", "from": "10:00", "to": "22:00", "every": 15}, {"name": "打烊", "days": "everyday", "every": 120}]
            saved = botmonitor.save(config, {"groups": ["狸猫"], "schedule": bands, "app": "无影云电脑", "interval": 7})
            self.assertEqual((saved[1], saved[0]["ok"]), (200, True))
            written = json.loads((config["data_dir"] / "monitor.json").read_text("utf-8"))
            self.assertEqual((written["app"], written["interval"]), ("无影云电脑", 7))
            self.assertEqual([(band["name"], band["every"], band["from"], band["to"]) for band in saved[0]["schedule"]], [("营业时间", 15, 600, 1320), ("打烊", 120, None, None)])
            self.assertEqual(botmonitor.rhythm(saved[0]["schedule"], self.at("2026-12-19T23:00")), (120, "打烊"))
            # The page only moves groups and the rhythm: the bands and the app it was set to stay, as they were written.
            again = botmonitor.save(config, {"groups": ["狸猫", "门店新系统-反馈群"]})
            self.assertEqual((again[0]["app"], [band["every"] for band in again[0]["schedule"]]), ("无影云电脑", [15, 120]))
            written = json.loads((config["data_dir"] / "monitor.json").read_text("utf-8"))
            self.assertEqual(written["schedule"], [{"name": "营业时间", "days": list(range(1, 8)), "from": "10:00", "to": "22:00", "every": 15},
                                                   {"name": "打烊", "days": list(range(1, 8)), "every": 120}])
            refused = botmonitor.save(config, {"groups": ["狸猫"], "schedule": [{"days": "weekday", "every": 0}]})
            self.assertEqual((refused[1], refused[0]["ok"]), (200, False))
            self.assertIn("schedule", refused[0]["error"])

    def test_the_watch_can_be_paused_and_keeps_it_through_other_changes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            self.assertFalse(botmonitor.read(config)["paused"])
            saved = botmonitor.save(config, {"paused": True})
            self.assertEqual((saved[1], saved[0]["ok"], saved[0]["paused"]), (200, True, True))
            # 别的改动不把暂停冲掉。
            again = botmonitor.save(config, {"groups": ["狸猫"]})
            self.assertEqual((again[0]["ok"], again[0]["paused"]), (True, True))
            self.assertFalse(botmonitor.save(config, {"paused": False})[0]["paused"])

    def test_the_next_round_follows_the_rhythm_and_a_round_that_did_not_finish_comes_back_sooner(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            w = botmonitor.Watcher(lambda: home_config(Path(tmp)), lambda news: {"ok": True})
            for failed, every, rule, seconds in ((False, 20, "工作时间", 1200), (True, 60, "夜里", 300), (True, 5, "测试环境", 300), (False, 3, "测试环境", 180)):
                with self.subTest(failed=failed, every=every), mock.patch.object(botmonitor, "read", return_value={"rhythm": {"every": every, "rule": rule}}):
                    with mock.patch.object(botmonitor.threading, "Timer") as timer:
                        w.last = {"ok": not failed}
                        before = time.time()
                        w._schedule()
                self.assertEqual(timer.call_args.args[0], seconds)
                self.assertLess(abs(w.next_at - before - seconds), 5)
            # Stopped by a standing state — the owner at the keyboard, the screen locked, no hand: back in five minutes it would be the same.
            with mock.patch.object(botmonitor, "read", return_value={"rhythm": {"every": 60, "rule": "夜里"}}):
                with mock.patch.object(botmonitor.threading, "Timer") as timer:
                    w.last = {"ok": False, "waits": True}
                    w._schedule()
            self.assertEqual(timer.call_args.args[0], 3600)
            # A configuration that cannot be read is no reason to stop: the factory rhythm stands in.
            with mock.patch.object(botmonitor, "read", side_effect=OSError("gone")):
                with mock.patch.object(botmonitor.threading, "Timer") as timer:
                    w._schedule()
            self.assertEqual(timer.call_args.args[0], botmonitor.DEFAULT_INTERVAL * 60)
            w.stop()
            self.assertEqual(w.next_at, 0.0)


class WatcherTest(unittest.TestCase):
    def watcher(self, tmp: str, sweep: Any) -> botmonitor.Watcher:
        w = botmonitor.Watcher(lambda: home_config(Path(tmp)), lambda news: {"ok": True})
        original = botmonitor.sweep_round
        botmonitor.sweep_round = sweep  # type: ignore[assignment]
        self.addCleanup(setattr, botmonitor, "sweep_round", original)
        return w

    def test_a_paused_watch_runs_no_timed_round_but_still_takes_one_by_hand(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            rounds: list[int] = []

            def round_fn(*args: Any, **kwargs: Any) -> dict[str, Any]:
                rounds.append(1)
                return {"ok": True, "groups": ["狸猫"], "new": [], "made": []}

            w = botmonitor.Watcher(lambda: config, lambda news: {"ok": True}, round_fn=round_fn)
            botmonitor.save(config, {"groups": ["狸猫"], "paused": True})
            with mock.patch.object(botmonitor.threading, "Timer"):
                w._run()
            self.assertEqual((rounds, w.next_at), ([], 0.0))
            # 主人点的那一轮照跑。
            w.run_now()
            self.assertEqual(len(rounds), 1)
            # 恢复之后重新排，下一轮又有了时间。
            botmonitor.save(config, {"groups": ["狸猫"], "paused": False})
            with mock.patch.object(botmonitor.threading, "Timer"):
                w.reschedule()
            self.assertGreater(w.next_at, time.time())
            w.stop()

    def test_a_round_is_kept_as_it_happened_and_its_thinking_grows_in_one_line(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            handed: list[Any] = []

            def sweep(config: dict, hand_over: Any = None, stage: Any = None, note: Any = None) -> dict:
                stage("截屏…")
                note("line", "截到屏幕 1×1")
                stage("让模型读聊天列表…")
                note("think", "Looking")
                note("think", " for the list.")
                note("say", "{}")
                stage("比对基线…")
                note("think", "a" * botmonitor.LOG_CHARS)
                note("think", "b")
                handed.append(hand_over([{"group": "狸猫", "who": "狸猫", "text": "在吗"}]))
                return {"ok": True, "groups": ["狸猫"], "new": [{"group": "狸猫", "who": "狸猫", "text": "在吗"}], "made": ["狸猫"]}

            w = self.watcher(tmp, sweep)
            result = w.run_now()
            self.assertEqual((result["made"], result["seconds"] >= 0), (["狸猫"], True))
            # The thread is wired to the hand-over it was given.
            self.assertEqual(handed, [{"ok": True}])
            self.assertFalse(w.running)
            self.assertEqual(w.stage, "")
            self.assertEqual([(entry["kind"], entry["text"]) for entry in w.log], [
                ("stage", "截屏…"), ("line", "截到屏幕 1×1"), ("stage", "让模型读聊天列表…"),
                ("think", "Looking for the list."), ("say", "{}"), ("stage", "比对基线…"),
                ("think", "a" * botmonitor.LOG_CHARS),
                ("done", "本轮结束：新消息 1 · 交给采集 1 条 · " + f"{result['seconds']:g}" + " 秒"),
            ])
            self.assertTrue(all(re.fullmatch(r"\d\d:\d\d:\d\d", entry["t"]) for entry in w.log))
            self.assertEqual(len(w.history), 1)
            self.assertEqual((w.history[0]["made"], w.history[0]["seconds"], w.history[0]["error"]), (1, result["seconds"], ""))
            self.assertEqual(w.last["made"], ["狸猫"])

    def test_news_that_stayed_behind_is_on_the_record_with_why(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            w = self.watcher(tmp, lambda *args, **kwargs: {"ok": True, "groups": ["狸猫"], "new": [{"group": "狸猫", "who": "狸猫", "text": "在吗"}],
                                                          "made": [], "handover": "它正在回复。等这一轮结束，或者先停止它。"})
            result = w.run_now()
            self.assertTrue(result["ok"])
            self.assertEqual([(entry["kind"], entry["text"]) for entry in w.log][-1], ("done", "本轮结束：新消息 1 · 交给采集 0 条 · " + f"{result['seconds']:g}" + " 秒"))
            self.assertEqual((w.history[0]["ok"], w.history[0]["error"]), (True, "它正在回复。等这一轮结束，或者先停止它。"))

    def test_a_failed_round_ends_its_lines_with_why(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            w = self.watcher(tmp, lambda *args, **kwargs: {"ok": False, "error": "截屏没有成功。", "new": [], "made": []})
            w.run_now()
            self.assertEqual([(entry["kind"], entry["text"]) for entry in w.log][-1], ("fail", "本轮没有跑完：截屏没有成功。"))
            self.assertEqual((w.history[0]["ok"], w.history[0]["error"]), (False, "截屏没有成功。"))

    def test_a_round_that_blows_up_says_it_did_and_leaves_the_trace_in_the_log(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            def blow(*args: Any, **kwargs: Any) -> dict:
                raise RuntimeError("boom from inside the round")

            said: io.StringIO = io.StringIO()
            w = self.watcher(tmp, blow)
            with contextlib.redirect_stderr(said):
                result = w.run_now()
            self.assertEqual((result["ok"], result["error"]), (False, "巡检一轮出了错。"))
            self.assertIn("RuntimeError: boom from inside the round", said.getvalue())
            self.assertEqual(w.log[-1]["kind"], "fail")

    def test_the_next_round_starts_its_own_lines(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            w = self.watcher(tmp, lambda *args, **kwargs: {"ok": True, "groups": [], "new": [], "made": [], "note": "没有配置要监控的群。"})
            w.run_now()
            w.run_now()
            self.assertEqual([(entry["kind"], entry["text"]) for entry in w.log], [("done", "没有配置要监控的群。")])
            self.assertEqual(len(w.history), 2)


GROUP = "新云犀-使用反馈群"
OTHER = "门店新系统-反馈群"
# 云电脑的窗口在屏幕上的位置和大小都清楚，也没有被挡：巡检的手伸得进去。
OPEN_PANE = {**COVERED_PANE, "covered": False}
CONFIG: dict[str, Any] = {"data_dir": Path("/nowhere"), "triage_providers": {}, "values": {}}
# 上一轮在列表上看到的那个群最新的一条。
BEFORE = {"who": "森森", "text": "婚宴标签下酒店足迹列表是空的", "unread": 1}
WIDE, HIGH = 852, 1574
BACK = (botmonitor.BACK_AT[0] * WIDE, botmonitor.BACK_AT[1] * HIGH)


def at(x: float, y: float) -> tuple[float, float]:
    """A place on the captured window, in its pixels, as the same place on the screen."""
    return (CLOUD_BOX[0] + x * (CLOUD_BOX[2] - CLOUD_BOX[0]) / WIDE, CLOUD_BOX[1] + y * (CLOUD_BOX[3] - CLOUD_BOX[1]) / HIGH)


def said(who: str, text: str, *pictures: tuple[int, int]) -> dict:
    return {"who": who, "text": text, "images": [{"x": x, "y": y} for x, y in pictures] or None}


OLDER = said("森森", BEFORE["text"])
NEWER = said("苏茜", "这个还是昨天一样的，外面是婚宴标签 点进去以后里面是空的", (300, 900), (300, 1050))
LAST = said("苏茜", "你看下")
FIRST_PICTURE = "客户档案的推荐记录页面，四个分类下都写着「暂无数据」"
SECOND_PICTURE = "婚宴标签下酒店足迹列表，是空的"
FULL = ("点进会话读到的全文（从旧到新，共 2 条）：\n- 苏茜：这个还是昨天一样的，外面是婚宴标签 点进去以后里面是空的\n- 苏茜：你看下\n"
        "点开图片看到的内容：\n- 第 1 张（苏茜）：" + FIRST_PICTURE + "\n- 第 2 张（苏茜）：" + SECOND_PICTURE)


class Cloud:
    """云电脑的替身：截图只报它停在哪一页，读图只答测试交好的话；巡检点在哪里、拖到哪里，都记下来。"""

    def __init__(self, *pages: tuple[str, dict[str, Any]], slow: bool = False, deaf: int = 0):
        self.pages = list(pages)  # 第一项是此刻显示的页面；巡检每动一下，就换成下一项
        self.touches: list[list[tuple[float, float]]] = []
        self.panes: list[dict] = []  # 每一下被告知点在哪个窗口上
        self.deaf = deaf  # 开头这么多下云电脑没反应：事件没有送到
        self.state: dict = {}  # 这一轮跑完，状态文件里写着什么
        # slow：第一下点完，画面过一张截图才换页——页面切得慢。
        self.pending = 0
        self.slow = slow

    def grab(self, window: int) -> bytes:
        if self.pending:
            self.pending -= 1
            if not self.pending and len(self.pages) > 1:
                self.pages.pop(0)
        return png(WIDE, HIGH) + self.pages[0][0].encode("ascii")

    def ask(self, config: dict, shot: bytes, what: str = "page") -> dict:
        page = shot[len(png(WIDE, HIGH)):].decode("ascii")
        return {"ok": True, "read": dict(self.pages[0][1].get(what, {"page": page}))}

    def press(self, pane: dict, path: list[tuple[float, float]]) -> bool:
        self.touches.append(path)
        self.panes.append(dict(pane))
        if self.deaf:
            self.deaf -= 1
            return True
        self.pending = 2 if self.slow else 1
        self.slow = False
        return True

    def shapes(self) -> list[int]:
        """每次动作几个点：1 是点一下，13 是拖一下。"""
        return [len(path) for path in self.touches]


def on_list(*rows: tuple[str, int, int]) -> tuple[str, dict[str, Any]]:
    return "list", {"rows": {"page": "list", "title": "消息", "rows": [{"name": name, "y": y, "unread": unread} for name, y, unread in rows]}}


def in_chat(title: str = GROUP, bottom: bool = True, messages: tuple = ()) -> tuple[str, dict[str, Any]]:
    seen = {"page": "chat", "title": title + "(48)", "at_bottom": bottom}
    return "chat", {"page": seen, "chat": {**seen, "messages": list(messages)}}


def picture(content: str) -> tuple[str, dict[str, Any]]:
    return "image", {"image": {"page": "image", "title": "图片", "content": content}}


def picture_unnamed(content: str) -> tuple[str, dict[str, Any]]:
    """The picture viewer as the model sometimes names it on the real cloud computer: no title, and filed under other pages."""
    return "image", {"image": {"page": "other", "title": None, "content": content}}


def somewhere(title: str) -> tuple[str, dict[str, Any]]:
    place = {"page": "other", "title": title}
    return "other", {"page": place, "image": place, "chat": place, "rows": place}


class DeepReadTest(unittest.TestCase):
    """点进一个会话：认出这一行、点开、核对标题、读比上一轮新的消息、点开图片、退回列表；每一步都先看清是哪一页。"""

    def read_deep(self, cloud: Cloud, idle: Any = 999.0, unread: int = 5, entry: dict | None = None, step: Any = None) -> tuple[dict, list[str]]:
        lines: list[str] = []
        moments = iter(idle) if isinstance(idle, list) else None
        # 列表上说这个群有 `unread` 条未读，预览是苏茜的「你看下」；上一轮看到的是 BEFORE。
        answer = botmonitor._deep_read(CONFIG, OPEN_PANE, cloud.grab, cloud.press,
                                       entry or {"group": GROUP, "who": "苏茜", "text": "你看下", "unread": unread, "before": BEFORE},
                                       lambda kind, text: lines.append(text), ask=cloud.ask,
                                       idle=(lambda: next(moments)) if moments else (lambda: idle), sleep=lambda seconds: None, step=step)
        return answer, lines

    def test_the_conversation_is_opened_read_in_full_its_pictures_opened_and_left_for_the_list(self) -> None:
        cloud = Cloud(on_list(("云犀POD", 558, 10), (GROUP, 686, 5)), in_chat(messages=(OLDER, NEWER, LAST)), picture(FIRST_PICTURE),
                      in_chat(messages=(OLDER, NEWER, LAST)), picture(SECOND_PICTURE), in_chat(messages=(OLDER, NEWER, LAST)), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["error"], answer.get("quiet")), (True, "", None))
        # Only what is newer than the last round's message: the first one read was that message.
        self.assertEqual([(message["who"], message["text"]) for message in answer["messages"]],
                         [("苏茜", "这个还是昨天一样的，外面是婚宴标签 点进去以后里面是空的"), ("苏茜", "你看下")])
        self.assertEqual(answer["pictures"], [{"who": "苏茜", "text": FIRST_PICTURE}, {"who": "苏茜", "text": SECOND_PICTURE}])
        # Touched: the row where its name is — not its avatar —, each picture, and back out of each and of the conversation.
        row, first, back_one, second, back_two, out = cloud.touches
        self.assertEqual(row, [at(botmonitor.ROW_X * WIDE, 686)])
        self.assertEqual((first, second), ([at(300, 900)], [at(300, 1050)]))
        for back in (back_one, back_two, out):
            self.assertEqual(back, [at(*BACK)])
        # Every place the hand went is inside the cloud computer's window.
        for path in cloud.touches:
            for x, y in path:
                self.assertTrue(CLOUD_BOX[0] <= x <= CLOUD_BOX[2] and CLOUD_BOX[1] <= y <= CLOUD_BOX[3])

    def test_what_was_read_is_said_in_full_and_then_what_the_pictures_show(self) -> None:
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, NEWER, LAST)), picture(FIRST_PICTURE), in_chat(messages=(OLDER, NEWER, LAST)),
                      picture(SECOND_PICTURE), in_chat(messages=(OLDER, NEWER, LAST)), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual(botmonitor._deeper(answer), FULL)
        # A message with words only makes a shorter text; nothing read makes none.
        self.assertEqual(botmonitor._deeper({"messages": [LAST], "pictures": []}), "点进会话读到的全文（从旧到新，共 1 条）：\n- 苏茜：你看下")
        self.assertEqual(botmonitor._deeper({"messages": [], "pictures": []}), "")

    def test_a_page_that_is_not_the_conversation_is_left_at_once_and_said(self) -> None:
        # The name of the page opened is not the group's: whatever it is, it is backed out of at once.
        cloud = Cloud(on_list((GROUP, 686, 5)), somewhere("花农"), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["opened"], answer["messages"]), (False, True, []))
        self.assertEqual(answer["error"], "点开的不是「新云犀-使用反馈群」（是「花农」），已经退回列表。")
        self.assertEqual(cloud.shapes(), [1, 1])
        self.assertEqual(cloud.touches[1], [at(*BACK)])
        # A chat page with another conversation's name is just as wrong.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(title="云犀POD"), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual(answer["error"], "点开的不是「新云犀-使用反馈群」（是「云犀POD(48)」），已经退回列表。")

    def test_not_on_the_list_nothing_is_touched(self) -> None:
        cloud = Cloud(in_chat(messages=(OLDER,)))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["error"], answer["opened"], cloud.touches), (False, "云电脑现在不在消息列表页。", False, []))

    def test_a_row_that_opens_nothing_is_tapped_once_more_and_never_backed_out_of(self) -> None:
        # Still on the list: a back pressed here would walk out of the chat app. A tap that changed nothing is tapped once
        # more — the first press through the system's mouse may only wake the window — and that is all.
        cloud = Cloud(on_list((GROUP, 686, 5)), on_list((GROUP, 686, 5)), on_list((GROUP, 686, 5)), on_list((GROUP, 686, 5)))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["opened"], cloud.shapes()), (False, False, [1, 1]))
        self.assertEqual(answer["error"], "点了「新云犀-使用反馈群」这一行，会话没有打开。")
        # With another way to send it the second tap goes that way — and one the cloud computer takes opens the conversation.
        steps: list[int] = []
        words = said("苏茜", "这个还是昨天一样的，外面是婚宴标签 点进去以后里面是空的")
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(words, LAST)), ("list", {}), deaf=1)
        answer, _ = self.read_deep(cloud, unread=2, step=lambda: steps.append(1) or len(steps) == 1)
        self.assertEqual((answer["ok"], [message["who"] for message in answer["messages"]], cloud.shapes(), steps), (True, ["苏茜", "苏茜"], [1, 1, 1], [1]))
        # Nor when the row is not to be found, or its place is not given.
        cloud = Cloud(on_list(("云犀POD", 558, 10)))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["error"], cloud.touches), ("列表里没找到「新云犀-使用反馈群」这一行。", []))
        cloud = Cloud(on_list((GROUP, None, 5)))
        self.assertEqual(self.read_deep(cloud)[0]["error"], "列表里没找到「新云犀-使用反馈群」这一行。")
        self.assertEqual(cloud.touches, [])
        # Two rows whose names differ only in punctuation: which one is meant cannot be told, so neither is touched.
        cloud = Cloud(on_list((GROUP, 686, 5), ("新云犀 使用反馈群", 814, 1)))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["error"], cloud.touches), ("列表里有 2 行都叫「新云犀-使用反馈群」，分不出是哪一行。", []))

    def test_a_page_slow_to_change_is_waited_for_before_it_is_taken_for_not_opening(self) -> None:
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, LAST)), ("list", {}), slow=True)
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["error"], answer["opened"], [message["text"] for message in answer["messages"]], cloud.shapes()),
                         (True, "", True, ["你看下"], [1, 1]))

    def test_the_owner_back_at_the_keyboard_stops_the_hand_and_the_cloud_computer_is_left_where_it_is(self) -> None:
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, NEWER)), picture(FIRST_PICTURE))
        answer, _ = self.read_deep(cloud, idle=[999.0, 1.0])
        self.assertEqual((answer["ok"], answer["opened"]), (False, True))
        self.assertEqual(answer["error"], "主人回来用电脑了，巡检停了手，云电脑先停在「新云犀-使用反馈群」里，下一轮主人离开时先退回列表。")
        self.assertEqual(cloud.shapes(), [1])

    def test_opened_away_from_the_newest_it_flips_down_to_it_before_reading(self) -> None:
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(bottom=False), in_chat(bottom=False), in_chat(messages=(OLDER, NEWER, LAST)),
                      picture(FIRST_PICTURE), in_chat(messages=(OLDER, NEWER, LAST)), picture(SECOND_PICTURE), in_chat(messages=(OLDER, NEWER, LAST)), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["error"], len(answer["messages"]), len(answer["pictures"])), (True, "", 2, 2))
        self.assertEqual(cloud.shapes(), [1, 13, 13, 1, 1, 1, 1, 1])
        for swipe in cloud.touches[1:3]:
            # A drag up the middle of the screen: from low to high, so newer messages come into view.
            self.assertEqual(len({round(x[0], 9) for x in swipe}), 1)
            self.assertAlmostEqual(swipe[0][1], at(0, botmonitor.SWIPE_LOW * HIGH)[1], places=9)
            self.assertAlmostEqual(swipe[-1][1], at(0, botmonitor.SWIPE_HIGH * HIGH)[1], places=9)
            self.assertAlmostEqual(swipe[6][1], (swipe[0][1] + swipe[-1][1]) / 2, places=9)
        # A flip that leaves the conversation is not gone on with.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(bottom=False), somewhere("花农"), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["error"], cloud.shapes()), (False, "往最新翻的时候离开了「新云犀-使用反馈群」，已经退回列表。", [1, 13, 1]))

    def test_more_unread_than_one_screen_shows_it_reads_a_screen_further_back(self) -> None:
        second, third, fourth = said("苏茜", "第二条"), said("苏茜", "第三条"), said("苏茜", "第四条")
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(third, fourth)), in_chat(messages=(OLDER, second, third, fourth)), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], [message["text"] for message in answer["messages"]]), (True, ["第二条", "第三条", "第四条"]))
        # Back up the screen: a drag from high to low.
        self.assertEqual(cloud.shapes(), [1, 13, 1])
        self.assertAlmostEqual(cloud.touches[1][0][1], at(0, botmonitor.SWIPE_HIGH * HIGH)[1], places=9)
        self.assertAlmostEqual(cloud.touches[1][-1][1], at(0, botmonitor.SWIPE_LOW * HIGH)[1], places=9)
        # All of the unread messages on one screen already: no flipping.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, second, third, fourth, LAST)), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((len(answer["messages"]), cloud.shapes()), (4, [1, 1]))

    def test_nothing_newer_than_the_last_round_saw(self) -> None:
        # The preview is what it was and only the unread count grew: looked, and nothing new — said so, not handed over.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER,)), ("list", {}))
        answer, _ = self.read_deep(cloud, entry={"group": GROUP, "who": "森森", "text": BEFORE["text"], "unread": 2, "before": BEFORE})
        self.assertEqual((answer["ok"], answer.get("quiet"), answer["messages"], cloud.shapes()), (True, True, [], [1, 1]))
        # The preview did change, and still nothing newer was read: that is not having looked.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER,)), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer.get("quiet")), (False, None))
        self.assertEqual(answer["error"], "点进了「新云犀-使用反馈群」，没读到比上一轮新的消息，已经退回列表。")

    def test_a_picture_that_opens_something_else_is_left_and_no_more_pictures_are_opened(self) -> None:
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(said("苏茜", "[图片]", (300, 900), (300, 1050)), LAST)), somewhere("花农"), in_chat(messages=(OLDER,)), ("list", {}))
        answer, lines = self.read_deep(cloud, unread=2)
        self.assertEqual((answer["ok"], answer["error"], len(answer["messages"]), answer["pictures"], cloud.shapes()), (True, "", 2, [], [1, 1, 1, 1]))
        self.assertEqual(lines, ["第 1 张点开的不是图片（是「花农」）：退回去，后面的图不点了。"])
        # Out of a picture and not back in the conversation: said, and not gone on with.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(NEWER, LAST)), picture(FIRST_PICTURE), somewhere("花农"), ("list", {}))
        answer, _ = self.read_deep(cloud, unread=2)
        self.assertEqual((answer["ok"], answer["error"]), (False, "看完第 1 张图不在「新云犀-使用反馈群」里，已经退回列表。"))

    def test_not_getting_back_to_the_list_is_said_and_nothing_more_is_pressed(self) -> None:
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, LAST)), somewhere("花农"), somewhere("花农"), somewhere("花农"), somewhere("花农"))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["error"], cloud.shapes()), (False, "云电脑没有回到消息列表页。", [1, 1]))
        # Still in the conversation after one back — a panel closed, perhaps: back is pressed once more.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, LAST)), in_chat(messages=(OLDER, LAST)), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], len(answer["messages"]), cloud.shapes()), (True, 1, [1, 1, 1]))

    def test_a_picture_viewer_the_model_files_under_other_pages_is_still_the_picture(self) -> None:
        # Seen on the real cloud computer: the viewer is a dark page with the picture on it, and the model does not always call it image.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, NEWER, LAST)), picture_unnamed("黑底，中间一张表格截图：待跟进 0，跟进中 1"),
                      in_chat(messages=(OLDER, NEWER, LAST)), picture("第二张"), in_chat(messages=(OLDER, NEWER, LAST)), ("list", {}))
        answer, lines = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["pictures"], cloud.shapes()), (True, [{"who": "苏茜", "text": "黑底，中间一张表格截图：待跟进 0，跟进中 1"},
                                                                                    {"who": "苏茜", "text": "第二张"}], [1, 1, 1, 1, 1, 1]))
        # A page that is not the conversation and says nothing is not taken for a picture.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, NEWER, LAST)), ("image", {"image": {"page": "other", "title": "花农", "content": None}}),
                     in_chat(messages=(OLDER, NEWER, LAST)), ("list", {}))
        answer, lines = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["pictures"], lines[-1]), (True, [], "第 1 张点开的不是图片（是「花农」）：退回去，后面的图不点了。"))

    def test_a_picture_is_opened_on_the_screen_it_was_read_on(self) -> None:
        # The bottom screen shows the third and fourth messages; scrolling back a screen brings the first and second into view.
        second, third, fourth = said("苏茜", "第二条", (300, 500)), said("苏茜", "第三条"), said("苏茜", "第四条", (300, 1300))
        older = in_chat(bottom=False, messages=(OLDER, second, third))
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(third, fourth)), older,
                      picture("第二条的图"), older,
                      in_chat(messages=(third, fourth)), picture("第四条的图"), in_chat(messages=(third, fourth)), ("list", {}))
        answer, lines = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["error"], [message["text"] for message in answer["messages"]]), (True, "", ["第二条", "第三条", "第四条"]))
        self.assertEqual(answer["pictures"], [{"who": "苏茜", "text": "第二条的图"}, {"who": "苏茜", "text": "第四条的图"}])
        # Touched: the row, back a screen, the second message's picture where it stands on that screen, back out of it,
        # forward a screen again, the fourth message's picture where it stands on the bottom screen, back out of it, back to the list.
        self.assertEqual(cloud.shapes(), [1, 13, 1, 1, 13, 1, 1, 1])
        self.assertEqual((cloud.touches[2][0], cloud.touches[5][0]), (at(300, 500), at(300, 1300)))
        self.assertEqual(cloud.shapes().count(13), 2)
        # A screen read again that does not line up with what was read: its pictures are left alone, and said.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(third, fourth)), in_chat(bottom=False, messages=(OLDER, said("苏茜", "第二条"), third)),
                      in_chat(messages=(said("花农", "对不上的"), fourth)), ("list", {}))
        answer, lines = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["pictures"], cloud.shapes()), (True, [], [1, 13, 13, 1]))
        self.assertEqual(lines, ["往最新翻回来的时候对不上读过的消息：这一屏的图不点了。"])

    def test_only_so_many_pictures_are_opened(self) -> None:
        pictures = [(300, 900 + 150 * index) for index in range(botmonitor.DEEP_IMAGES + 2)]
        pages: list[tuple[str, dict[str, Any]]] = [on_list((GROUP, 686, 5)), in_chat(messages=(said("苏茜", "都是图", *pictures),))]
        for _ in range(botmonitor.DEEP_IMAGES):
            pages += [picture("一张图"), in_chat(messages=(OLDER,))]
        pages.append(("list", {}))
        answer, _ = self.read_deep(Cloud(*pages), unread=1)
        self.assertEqual((answer["ok"], answer["error"], len(answer["pictures"])), (True, "", botmonitor.DEEP_IMAGES))

    def test_what_the_model_did_not_read_as_a_message_is_not_one(self) -> None:
        page = {"messages": [OLDER, "删掉", None, {"who": "苏茜", "text": "  "}, {"who": "花农", "images": [{"x": "300", "y": 900}, {"x": None, "y": 1}]},
                            {"who": "尔言", "text": "@花农", "images": "没有"}, {"text": "谁说的不知道"}]}
        self.assertEqual(botmonitor._messages(page), [{**OLDER, "images": []}, {"who": "花农", "text": "", "images": [{"x": 300.0, "y": 900.0}]},
                                                     {"who": "尔言", "text": "@花农", "images": []}, {"who": "", "text": "谁说的不知道", "images": []}])
        self.assertEqual(botmonitor._messages({"messages": None}), [])
        self.assertEqual(botmonitor._messages({}), [])

    def test_where_the_last_rounds_message_stands_and_how_two_screens_are_one_list(self) -> None:
        preview = {"who": "苏茜", "text": "[图片][图片]这个还是昨天一样的 外面是婚宴标签 点进..."}
        # The preview is how the message begins — spaces, wide and narrow commas and the picture marks do not matter.
        self.assertTrue(botmonitor._is_the_one(said("苏茜", "[图片][图片]这个还是昨天一样的，外面是婚宴标签 点进去以后里面是空的"), preview))
        # Nor do pictures sent as messages of their own before the words.
        self.assertTrue(botmonitor._is_the_one(said("苏茜", "这个还是昨天一样的 外面是婚宴标签 点进去以后里面是空的"), preview))
        self.assertFalse(botmonitor._is_the_one(said("花农", "这个还是昨天一样的 外面是婚宴标签 点进去以后里面是空的"), preview))
        self.assertFalse(botmonitor._is_the_one(said("苏茜", "这个不是昨天那个"), preview))
        self.assertFalse(botmonitor._is_the_one(said("苏茜", "这个还是昨天一样的"), {"who": "", "text": ""}))
        twice = said("苏茜", "你看下")
        messages = [OLDER, NEWER, twice, twice]
        self.assertEqual(botmonitor._place(messages, BEFORE), 0)
        # Said twice: the last round saw the later one.
        self.assertEqual(botmonitor._place(messages, {"who": "苏茜", "text": "你看下"}), 3)
        self.assertIsNone(botmonitor._place(messages, {"who": "", "text": ""}))
        self.assertEqual(botmonitor._join([OLDER, NEWER, LAST], [NEWER, LAST, twice]), [OLDER, NEWER, LAST, twice])
        self.assertEqual(botmonitor._join([OLDER], [OLDER]), [OLDER])
        self.assertEqual(botmonitor._join([OLDER], [LAST]), [OLDER, LAST])
        self.assertEqual(botmonitor._join([], [LAST]), [LAST])
        # One message in two halves — seen on the real cloud computer: the older screen shows only its picture, the newer the words.
        whole = said("九日", "这个转不了销售，帮看一下什么问题", (264, 404))
        self.assertEqual(botmonitor._join([OLDER, said("九日", "[图片]", (267, 1352))], [whole, LAST]), [OLDER, whole, LAST])
        self.assertEqual(botmonitor._join([OLDER, said("九日", "这个转不了销售")], [whole, LAST]), [OLDER, whole, LAST])
        # Two messages by the same who, the first whole: not one message in halves.
        self.assertEqual(botmonitor._join([said("九日", "看这个")], [whole]), [said("九日", "看这个"), whole])
        self.assertEqual(botmonitor._join([said("九日", "[图片]", (1, 1))], [said("花农", "看这个")]), [said("九日", "[图片]", (1, 1)), said("花农", "看这个")])

    def test_screens_are_folded_into_one_list_and_a_screen_read_again_is_found_in_it(self) -> None:
        first, second, third, fourth = said("苏茜", "第一条"), said("苏茜", "第二条"), said("苏茜", "第三条"), said("苏茜", "第四条")
        self.assertEqual(botmonitor._fold([[first, second, third], [third, fourth]]), [first, second, third, fourth])
        self.assertEqual(botmonitor._fold([[], [first], []]), [first])
        whole = [first, second, third, fourth]
        # The whole screen where it stands, or else its first message — and only past the screen before it.
        self.assertEqual(botmonitor._align([third, fourth], whole, 1), 2)
        self.assertEqual(botmonitor._align([second, said("苏茜", "第三条 有一点不一样")], whole, 0), 1)
        self.assertIsNone(botmonitor._align([first, second], whole, 1))
        self.assertIsNone(botmonitor._align([said("花农", "别的")], whole, -1))
        self.assertIsNone(botmonitor._align([], whole, -1))

    def test_a_row_whose_name_is_read_another_way_is_still_found_and_two_such_rows_are_not_told_apart(self) -> None:
        # Seen on the real cloud computer: "犀" came back as "屏" two times out of three.
        cloud = Cloud(on_list(("云屏POD", 558, 10), ("新云屏-使用反馈群", 687, 0)), in_chat(title="新云犀-使用反馈群", messages=(OLDER, LAST)), ("list", {}))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["ok"], answer["error"], cloud.touches[0]), (True, "", [at(botmonitor.ROW_X * WIDE, 687)]))
        # The chat page's title read the other way round is still this conversation.
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(title="新云屏-使用反馈群", messages=(OLDER, LAST)), ("list", {}))
        self.assertTrue(self.read_deep(cloud)[0]["ok"])
        # Two rows a character apart: not told apart, so neither is touched.
        cloud = Cloud(on_list((GROUP, 686, 5), ("新云屏-使用反馈群", 814, 1)))
        answer, _ = self.read_deep(cloud)
        self.assertEqual((answer["error"], cloud.touches), ("列表里有 2 行都叫「新云犀-使用反馈群」，分不出是哪一行。", []))

    def test_one_message_read_two_ways_on_two_screens_is_one_message(self) -> None:
        first = said("五月", "13800138001能帮我看一下这单客户吗 应该是推荐过酒店的 现在被删除了")
        again = said("五月", "13800138001能帮我看一下这单客户吗 应该是推荐过酒店的 现在被刪除了")
        self.assertTrue(botmonitor._alike(first, again))
        self.assertTrue(botmonitor._alike(said("", "又崩了"), said("楼高", "又崩了")))
        # Another who, or other words: not one message. A few words have to match exactly.
        self.assertFalse(botmonitor._alike(first, said("麦麦", first["text"])))
        self.assertFalse(botmonitor._alike(said("楼高", "好了"), said("楼高", "好啦")))
        self.assertFalse(botmonitor._alike(said("五月", "这个客户怎么不能录客资呀"), said("五月", "那个订单怎么不能录客资呀")))
        # A digit read wrong is still one message; five characters apart is another message, however long the rest matches.
        whole = "13800138001能帮我看一下这单客户吗 应该是推荐过酒店的 现在被删除了"
        self.assertTrue(botmonitor._alike(said("五月", whole), said("五月", whole.replace("13800138001", "13800138002"))))
        self.assertFalse(botmonitor._alike(said("五月", whole), said("五月", whole.replace("这单客户", "那个订单的"))))
        self.assertEqual(botmonitor._join([OLDER, first], [again, LAST]), [OLDER, again, LAST])
        self.assertEqual(botmonitor._align([again, LAST], [OLDER, first, LAST], 0), 1)
        # The last round's message, read another way this time: still where the new messages begin.
        before = {"who": "森森", "text": "婚宴标签下酒店足迹列表是空的"}
        self.assertTrue(botmonitor._is_the_one(said("森森", "婚宴标签下酒店足迹列表昰空的"), before))
        self.assertFalse(botmonitor._is_the_one(said("森森", "婚宴标签下酒店推荐列表是空的"), before))

    def test_a_conversations_name_is_read_the_same_off_the_list_and_off_the_chat_page(self) -> None:
        self.assertTrue(botmonitor._same_title(GROUP + "(48)", GROUP))
        self.assertTrue(botmonitor._same_title(GROUP + "（48）", GROUP))
        self.assertTrue(botmonitor._same_title("门店 新系统-反馈群", OTHER))
        # Seen on the real cloud computer: the chat page's title leaves the hyphen out and adds the member count.
        self.assertTrue(botmonitor._same_title("门店新系统反馈群(40)", OTHER))
        # And a small glyph is read one way off the list and another way off the chat page: one character apart is still it.
        self.assertTrue(botmonitor._same_title("新云屏-使用反馈群(47)", GROUP))
        self.assertTrue(botmonitor._same_title("门店新系统-反馈群", "门店新系统反馈群"))
        # Two apart is another conversation; a short name has to be the same.
        self.assertFalse(botmonitor._same_title("新云犀-使用建议群", GROUP))
        self.assertFalse(botmonitor._same_title("狸猫", "狸猫猫"))
        self.assertFalse(botmonitor._same_title("云犀POD", "犀PAD"))
        self.assertTrue(botmonitor._same_title(GROUP, "新云犀 使用反馈群（48）"))
        self.assertFalse(botmonitor._same_title("云犀POD", "云犀POD-告警群"))
        self.assertFalse(botmonitor._same_title("", GROUP))
        self.assertFalse(botmonitor._same_title(None, None))

    def test_what_is_asked_about_the_window_by_what_is_wanted_of_it(self) -> None:
        for what in ("page", "rows", "chat", "image"):
            question = botmonitor._question(WIDE, HIGH, what)
            self.assertIn(f"宽 {WIDE} 像素、高 {HIGH} 像素", question)
            self.assertIn('"page": "list、chat、image、other 之一"', question)
            self.assertIn("看不清或图里没有的写 null，不要猜。", question)
        # What each page looks like is said every time: on the real cloud computer the picture viewer has no title at all.
        self.assertIn("image 是看图页：整屏是黑色或深色的底，中间放着一张图片", botmonitor._question(WIDE, HIGH, "image"))
        # The long telling of the picture viewer is asked only once a picture was tapped: every sentence costs seconds on each look.
        self.assertNotIn("看图页", botmonitor._question(WIDE, HIGH, "page"))
        self.assertNotIn("看图页", botmonitor._question(WIDE, HIGH, "chat"))
        rows, chat, image = (botmonitor._question(WIDE, HIGH, what) for what in ("rows", "chat", "image"))
        self.assertEqual(('"rows"' in rows, '"messages"' in rows, '"content"' in rows), (True, False, False))
        self.assertEqual(('"messages"' in chat, '"at_bottom"' in chat, '"images"' in chat, '"rows"' in chat), (True, True, True, False))
        self.assertEqual(('"content"' in image, '"messages"' in image, '"at_bottom"' in image), (True, False, True))
        self.assertIn("最多 20 行", image)
        self.assertIn("不是图片的内容", image)

    def test_how_many_changes_turn_one_word_into_another(self) -> None:
        self.assertEqual([botmonitor._apart("删除", "删除"), botmonitor._apart("删除", "刪除"), botmonitor._apart("删除", "删"), botmonitor._apart("删除", "删除啦"),
                          botmonitor._apart("足迹", "推荐"), botmonitor._apart("新云犀使用反馈群", "新云屏使用反馈群")], [0, 1, 1, 1, 2, 1])
        # Further apart than asked about: said so without counting to the end.
        self.assertEqual((botmonitor._apart("婚礼", "婚宴标签下酒店足迹列表是空的怎么办才好"), botmonitor._apart("婚礼", "婚礼标签", 1), botmonitor._apart("a", "b", 0)), (13, 2, 1))
        self.assertTrue(botmonitor._one_apart("云犀POD", "犀POD"))
        self.assertFalse(botmonitor._one_apart("好的", "好"))
        self.assertFalse(botmonitor._one_apart("狸猫猫", "狸猫"))

    def test_a_number_the_model_gave(self) -> None:
        self.assertEqual([botmonitor._number(value) for value in (5, 5.0, "5", " 428 ", -1, 0)], [5.0, 5.0, 5.0, 428.0, -1.0, 0.0])
        for value in (None, True, False, "", "5条", float("nan"), float("inf"), [], {}):
            self.assertIsNone(botmonitor._number(value), value)


class HandTest(unittest.TestCase):
    """巡检的手：面板自己的进程有授权就自己点，不然请小助手点，再不然不点；提窗口也是这样；主人一碰键盘就收回。"""

    def test_the_panel_s_own_hand_presses_by_the_app_and_the_helper_s_by_the_window(self) -> None:
        with mock.patch.object(cuahelper, "post", return_value=True) as post:
            self.assertTrue(botmonitor._presser("system")(OPEN_PANE, [at(300, 900)]))
        post.assert_called_once_with(29638, [at(300, 900)], "pid", 1680)
        with mock.patch.object(cuahelper, "press", return_value={"ok": True}) as press:
            self.assertTrue(botmonitor._presser("helper")(OPEN_PANE, [at(300, 900), at(426, 800)]))
        press.assert_called_once_with(1680, [at(300, 900), at(426, 800)], "pid")
        with mock.patch.object(cuahelper, "press", return_value=None) as press, mock.patch.object(cuahelper, "post") as post:
            self.assertFalse(botmonitor._presser("helper")(OPEN_PANE, [at(300, 900)]))  # the helper not answering
            press.assert_called_once_with(1680, [at(300, 900)], "pid")
            # No hand at all, no app to press in, no window of it, no place to press: nothing is sent anywhere.
            for how, where in (("", OPEN_PANE), ("system", {"pid": 0}), ("helper", {"pid": 29638}), ("system", PANE)):
                self.assertFalse(botmonitor._presser(how)(where, [at(300, 900)]))
            self.assertFalse(botmonitor._presser("helper")(OPEN_PANE, []))
        self.assertEqual(press.call_count, 1)
        post.assert_not_called()

    def test_sent_through_the_system_s_mouse_the_window_is_brought_to_the_front_first(self) -> None:
        lift, top, post = mock.Mock(return_value="辅助功能"), mock.Mock(return_value=True), mock.Mock(return_value=True)
        with mock.patch.multiple(cuahelper, lift=lift, on_top=top, post=post):
            self.assertTrue(botmonitor._presser("system", lambda: "hid")(OPEN_PANE, [at(300, 900)]))
        lift.assert_called_once_with(29638, CLOUD_BOX)
        # And the window on top where it lands must be the cloud computer's own.
        top.assert_called_once_with(29638, at(300, 900))
        post.assert_called_once_with(29638, [at(300, 900)], "hid", 1680)
        # The window could not be brought out — or another stands on top of it there: nothing is pressed.
        for raised, on_top in (("", True), ("辅助功能", False)):
            lift, top, post = mock.Mock(return_value=raised), mock.Mock(return_value=on_top), mock.Mock()
            with mock.patch.multiple(cuahelper, lift=lift, on_top=top, post=post):
                self.assertFalse(botmonitor._presser("system", lambda: "hid")(OPEN_PANE, [at(300, 900)]))
            post.assert_not_called()
        # The other way does not touch the windows at all; the window is named in what is sent.
        lift, top, post = mock.Mock(), mock.Mock(), mock.Mock(return_value=True)
        with mock.patch.multiple(cuahelper, lift=lift, on_top=top, post=post):
            self.assertTrue(botmonitor._presser("system")(OPEN_PANE, [at(300, 900)]))
        lift.assert_not_called()
        top.assert_not_called()
        post.assert_called_once_with(29638, [at(300, 900)], "pid", 1680)
        # By the helper's hand the way is told to it; bringing the window out is its own to do.
        press, lift = mock.Mock(return_value={"ok": True}), mock.Mock()
        with mock.patch.multiple(cuahelper, press=press, lift=lift):
            self.assertTrue(botmonitor._presser("helper", lambda: "hid")(OPEN_PANE, [at(300, 900)]))
        press.assert_called_once_with(1680, [at(300, 900)], "hid")
        lift.assert_not_called()

    def test_the_window_is_brought_out_by_the_panel_s_own_hand_or_by_the_helper_s(self) -> None:
        lift, call = mock.Mock(return_value="辅助功能"), mock.Mock()
        with mock.patch.multiple(cuahelper, trusted=lambda: True, lift=lift, call=call):
            self.assertEqual(botmonitor._raise(OPEN_PANE), "辅助功能")
        lift.assert_called_once_with(29638, CLOUD_BOX)
        call.assert_not_called()
        lift, call = mock.Mock(), mock.Mock(return_value={"ok": True, "how": "辅助功能"})
        with mock.patch.multiple(cuahelper, trusted=lambda: False, lift=lift, call=call):
            self.assertEqual(botmonitor._raise(OPEN_PANE), "辅助功能")
        lift.assert_not_called()
        call.assert_called_once_with({"method": "raise", "window": 1680}, 15.0)
        # The helper not up, or without the grant: the window stays where it is.
        for answer in (None, {"ok": False, "error": "not_granted"}, {"ok": True, "how": ""}):
            lift, call = mock.Mock(), mock.Mock(return_value=answer)
            with mock.patch.multiple(cuahelper, trusted=lambda: False, lift=lift, call=call):
                self.assertEqual(botmonitor._raise(OPEN_PANE), "")
            lift.assert_not_called()
        # No app behind the window: nothing is asked of anyone.
        lift, call = mock.Mock(), mock.Mock()
        with mock.patch.multiple(cuahelper, trusted=lambda: True, lift=lift, call=call):
            self.assertEqual(botmonitor._raise(dict(PANE)), "")
        lift.assert_not_called()
        call.assert_not_called()

    def test_the_page_is_told_whose_hand_there_is_by_looking_only(self) -> None:
        status, made = mock.Mock(), mock.Mock()
        with mock.patch.multiple(cuahelper, trusted=lambda: True, status=status, install=made, start=made):
            self.assertEqual(botmonitor.hand_state(CONFIG), {"grant": True, "hand": "system"})
        # The panel's own process holds the grant: the helper is not asked, and nothing is made or started.
        status.assert_not_called()
        made.assert_not_called()
        for granted, want in ((True, {"grant": True, "hand": "helper"}), (False, {"grant": False, "hand": ""}), (None, {"grant": False, "hand": ""})):
            # The last is the helper not there at all — still only looked at.
            status = mock.Mock(return_value={"ok": True, "granted": granted} if granted is not None else None)
            with mock.patch.multiple(cuahelper, trusted=lambda: False, status=status, install=made, start=made):
                self.assertEqual(botmonitor.hand_state(CONFIG), want)
            self.assertEqual(status.call_args.kwargs.get("ask", False), False)
        made.assert_not_called()

    def test_the_finger_will_not_press_while_the_owner_is_at_the_keyboard(self) -> None:
        presses: list[tuple[dict, list[tuple[float, float]]]] = []
        finger = botmonitor._Finger(OPEN_PANE, (WIDE, HIGH), lambda pane, path: presses.append((pane, path)) or True, idle=lambda: 2.0)
        self.assertFalse(finger.tap(botmonitor.ROW_X * WIDE, 686))
        self.assertEqual((finger.refused, presses), ("owner", []))
        finger.idle = lambda: None  # the system not saying how long: treated as away
        self.assertTrue(finger.tap(botmonitor.ROW_X * WIDE, 686))
        # The press is told which window, as the system lists it: the helper checks the place against it.
        self.assertEqual((finger.refused, presses), ("", [(OPEN_PANE, [at(botmonitor.ROW_X * WIDE, 686)])]))
        # Where the window stands is not known, or the app is not there: nothing is pressed.
        for pane, size in ((dict(PANE), (WIDE, HIGH)), (OPEN_PANE, None), (OPEN_PANE, (0, 0))):
            self.assertFalse(botmonitor._Finger(pane, size, lambda pane, path: True, idle=lambda: None).back())


class DeepRoundTest(unittest.TestCase):
    """一轮里：有新消息的会话点进去读全文，读到的跟着预览一起交给采集；没有能点的手、主人在用电脑时只交预览并说清楚。"""

    def reading(self, shot: dict) -> Any:
        return lambda config, shot_bytes, groups: {"ok": True, "read": {group: dict(shot.get(group) or {}) if shot.get(group) else None for group in groups}}

    def run_round(self, cloud: Cloud, reading: Any, hand: tuple[str, str] = ("system", ""), idle: float = 999.0, deep: bool = True, seed: dict | None = None,
                  hand_over: Any = lambda news: {"ok": True}, through: Any = "cloud", way: str = "") -> tuple[dict, list, dict]:
        trail: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            if not deep:
                botmonitor.save(config, {"deep": False})
            if seed:
                botmonitor._keep(config, seed)
            if way:
                botmonitor._keep(config, {}, way=way)  # 之前的一轮记下的送法
            # through：这只手怎么落到云电脑上——测试自己的假云电脑，或者交给真的那套（小助手）。
            answer = botmonitor.sweep_round(
                config, hand_over=hand_over, windows=lambda app: [dict(OPEN_PANE)], screenshot=cloud.grab, vision=reading,
                stage=lambda word: trail.append(("stage", word)), note=lambda kind, text: trail.append((kind, text)),
                press=cloud.press if through == "cloud" else through, see=cloud.ask, idle=lambda: idle, sleep=lambda seconds: None,
                hand=lambda config: hand(config) if callable(hand) else hand)
            state = config["data_dir"] / "monitor-state.json"
            cloud.state = json.loads(state.read_text("utf-8")) if state.exists() else {}
            seen = cloud.state.get("groups") or {}
        return answer, trail, seen

    def test_a_round_clicks_into_the_conversations_with_news_and_hands_over_what_it_read_with_the_preview(self) -> None:
        got: list[list[dict]] = []
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, NEWER, LAST)), picture(FIRST_PICTURE), in_chat(messages=(OLDER, NEWER, LAST)),
                      picture(SECOND_PICTURE), in_chat(messages=(OLDER, NEWER, LAST)), ("list", {}))
        reading = self.reading({GROUP: {"who": "苏茜", "text": "你看下", "unread": 5}})
        answer, trail, seen = self.run_round(cloud, reading, seed={GROUP: BEFORE}, hand_over=lambda news: got.append(news) or {"ok": True})
        self.assertEqual((answer["ok"], answer["made"]), (True, [GROUP]))
        (entry,) = got[0]
        self.assertEqual((entry["group"], entry["who"], entry["text"], entry["more"]), (GROUP, "苏茜", "你看下", FULL))
        # Every press is told the window it lands in, as the system lists it.
        self.assertTrue(all(pane["number"] == 1680 and pane["pid"] == 29638 and tuple(pane["box"]) == CLOUD_BOX for pane in cloud.panes))
        self.assertEqual(trail[-5:], [
            ("line", "新消息 · 新云犀-使用反馈群：苏茜：你看下"),
            ("stage", "点开会话读全文…"),
            ("line", "点开「新云犀-使用反馈群」读全文…"),
            ("line", "读到全文 2 条、图片 2 张 · 新云犀-使用反馈群"),
            ("line", "交给采集 · 新云犀-使用反馈群：苏茜：你看下"),
        ])
        # The preview was cut short; the baseline keeps what the list says, with no unread left: the conversation was opened.
        self.assertEqual(seen[GROUP], {"who": "苏茜", "text": "你看下", "unread": 0})
        # Read in full by its own hand: nothing is left waiting for another.
        self.assertEqual((answer["waiting"], "pending" in cloud.state), ([], False))

    def test_without_the_grant_or_with_the_owner_at_the_keyboard_only_the_preview_is_handed_over(self) -> None:
        reading = self.reading({GROUP: {"who": "苏茜", "text": "你看下", "unread": 5}})
        said_line = botmonitor.NO_GRANT.format(why=cuahelper.NOT_GRANTED)
        cloud = Cloud(("list", {}))
        answer, trail, seen = self.run_round(cloud, reading, hand=NO_HAND)
        self.assertEqual((answer["made"], [entry[1] for entry in trail[-3:]]),
                         ([GROUP], [said_line, "交给采集 · 新云犀-使用反馈群：苏茜：你看下", botmonitor.WAIT_LEFT.format(group=GROUP)]))
        self.assertEqual(seen[GROUP], {"who": "苏茜", "text": "你看下", "unread": 5})
        # What went as the preview alone waits for a hand that can click into it — the client's — with the preview it went with,
        # and with what stood in the baseline before, the message the reading back is to stop at.
        self.assertEqual(answer["waiting"], [GROUP])
        self.assertEqual([{key: value for key, value in row.items() if key != "since"} for row in cloud.state["pending"]],
                         [{"group": GROUP, "who": "苏茜", "text": "你看下", "after": ""}])
        answer, trail, seen = self.run_round(Cloud(("list", {})), reading, idle=12.0)
        self.assertEqual(trail[-3], ("line", "主人正在用电脑：巡检没点进会话，只交了列表里的预览。"))
        self.assertEqual(answer["waiting"], [GROUP])
        # Switched off in the configuration: nothing is clicked and nothing is said about the grant — and nothing waits.
        cloud = Cloud(("list", {}))
        answer, trail, seen = self.run_round(cloud, reading, deep=False)
        self.assertEqual(trail[-2:], [("line", "新消息 · 新云犀-使用反馈群：苏茜：你看下"), ("line", "交给采集 · 新云犀-使用反馈群：苏茜：你看下")])
        self.assertEqual((answer["waiting"], "pending" in cloud.state), ([], False))

    def test_what_the_client_read_in_full_is_handed_over_and_the_conversation_stops_waiting(self) -> None:
        other = "狸猫"
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            botmonitor._keep(config, {GROUP: BEFORE, other: {"who": "", "text": "在吗"}}, pending=[
                {"group": GROUP, "who": "苏茜", "text": "你看下", "since": 1.0}, {"group": other, "who": "", "text": "在吗", "since": 2.0}])
            self.assertEqual([row["group"] for row in botmonitor.pending(config)], [GROUP, other])
            got: list[list[dict]] = []
            hand_over = lambda news: got.append(news) or {"ok": True}  # noqa: E731 - the one hand-over
            # Nothing read is nothing to hand over, and a conversation that is not waiting is not read twice.
            self.assertEqual(botmonitor.read_full(config, {"group": GROUP}, hand_over), {"ok": False, "error": "要写清是哪个群、读到了什么。"})
            self.assertFalse(botmonitor.read_full(config, {"group": "云犀POD", "more": FULL}, hand_over)["ok"])
            self.assertEqual(got, [])
            # The team would not take it: it stays waiting.
            refused = botmonitor.read_full(config, {"group": GROUP, "text": "你看下", "more": FULL}, lambda news: {"ok": False, "error": "它正在回复。"})
            self.assertEqual((refused["ok"], [row["group"] for row in botmonitor.pending(config)]), (False, [GROUP, other]))
            read = {"group": GROUP, "who": "苏茜", "text": "最后一条", "more": FULL}
            self.assertEqual(botmonitor.read_full(config, read, hand_over), {"ok": True, "group": GROUP})
            # Handed over as the round would have handed it: the newest message as read, and behind it the full text.
            self.assertEqual(got, [[{"group": GROUP, "who": "苏茜", "text": "最后一条", "more": FULL}]])
            self.assertEqual([row["group"] for row in botmonitor.pending(config)], [other])
            # The conversation stands in the baseline where it was read to, with nothing unread: the next round finds nothing new in it.
            kept = json.loads((config["data_dir"] / "monitor-state.json").read_text("utf-8"))["groups"]
            self.assertEqual((kept[GROUP], kept[other]), ({"who": "苏茜", "text": "最后一条", "unread": 0}, {"who": "", "text": "在吗"}))
        answer, _, _ = self.run_round(Cloud(("list", {})), self.reading({GROUP: {"who": "苏茜", "text": "最后一条", "unread": 0}}), seed=kept)
        self.assertEqual((answer["new"], answer["made"], answer["waiting"]), ([], [], []))

    def test_a_press_the_cloud_computer_does_not_take_is_sent_again_another_way_and_that_way_is_kept(self) -> None:
        stuck = {"page": {"page": "chat", "title": "云犀POD"}}
        reading = self.reading({})
        # 这台云电脑不收第一种送法：第一下按了没反应。巡检换一种再按，退回了列表，并把管用的那种记下来。
        cloud = Cloud(("chat", stuck), ("list", {}), deaf=1)
        answer, trail, _ = self.run_round(cloud, reading)
        self.assertEqual((answer["ok"], answer["error"]), (False, "云电脑刚才停在别的页面，已经退回消息列表：这一轮不读了，稍后再来。"))
        self.assertEqual(trail[-2:], [
            ("line", "云电脑停在「云犀POD」里：退回消息列表…"),
            ("line", "按了没有反应：换一种送法再按——走系统的鼠标，云电脑的窗口先提到前面。")])
        self.assertEqual((cloud.shapes(), cloud.state.get("way")), ([1, 1], "hid"))
        # 下一轮一开头就用它：一下就退回。
        cloud = Cloud(("chat", stuck), ("list", {}))
        self.run_round(cloud, reading, way="hid")
        self.assertEqual((cloud.shapes(), cloud.state.get("way")), ([1], "hid"))
        # 最后一种也按了没反应：再按一次就停，如实报。
        cloud = Cloud(("chat", stuck), ("chat", stuck), ("chat", stuck), deaf=9)
        answer, trail, _ = self.run_round(cloud, reading, way="hid")
        self.assertEqual((answer["error"], cloud.shapes(), cloud.state.get("way")), ("云电脑没有回到消息列表页。", [1, 1], "hid"))
        self.assertNotIn(("line", "按了没有反应：换一种送法再按——走系统的鼠标，云电脑的窗口先提到前面。"), trail)

    def test_with_the_screen_locked_nothing_is_touched_the_reason_is_said_and_the_round_is_not_brought_back_soon(self) -> None:
        reading = self.reading({GROUP: {"who": "苏茜", "text": "你看下", "unread": 5}})
        stuck = {"page": {"page": "chat", "title": "云犀POD"}}
        with mock.patch.object(cuahelper, "locked", lambda *args, **kwargs: True):
            # News on the list: the preview goes on as it is, and why nothing was clicked into is said.
            cloud = Cloud(("list", {}))
            answer, trail, seen = self.run_round(cloud, reading)
            self.assertEqual((cloud.touches, answer["made"], seen[GROUP]), ([], [GROUP], {"who": "苏茜", "text": "你看下", "unread": 5}))
            self.assertEqual(trail[-3], ("line", botmonitor.NO_GRANT.format(why=botmonitor.LOCKED + "。")))
            # It waits for a hand that can: the client's, once the screen is open again.
            self.assertEqual(answer["waiting"], [GROUP])
            # Stuck in a conversation: left alone, said so, and left to the next round of the rhythm.
            cloud = Cloud(("chat", stuck))
            answer, trail, _ = self.run_round(cloud, self.reading({}))
            self.assertEqual((cloud.touches, answer["waits"]), ([], True))
            self.assertEqual(answer["error"], "云电脑停在「云犀POD」里，巡检退不回消息列表：" + botmonitor.LOCKED + "。")

    def test_after_a_press_through_the_system_s_mouse_the_owner_s_seat_is_put_back(self) -> None:
        stuck = {"page": {"page": "chat", "title": "云犀POD"}}
        sent: list[str] = []
        back, moved = mock.Mock(return_value=True), mock.Mock(return_value=True)
        held: dict = {}

        def post(pid: int, path: list, how: str, window: int) -> bool:
            sent.append(how)
            return Cloud.press(held["cloud"], OPEN_PANE, [tuple(place) for place in path])

        def run(front: int) -> dict:
            held["cloud"] = Cloud(("chat", stuck), ("list", {}))
            with mock.patch.multiple(cuahelper, pointer=lambda: (10.0, 20.0), front_app=lambda: front, lift=lambda pid, box: "辅助功能",
                                     on_top=lambda pid, place: True, post=post, give_front_back=back, move_pointer=moved):
                answer, _, _ = self.run_round(held["cloud"], self.reading({}), way="hid", through=None)
            return answer

        answer = run(4242)
        # One press, sent through the system's mouse; then the app the owner was in is put back in front, and the pointer where it was.
        self.assertEqual((sent, answer["error"]), (["hid"], "云电脑刚才停在别的页面，已经退回消息列表：这一轮不读了，稍后再来。"))
        back.assert_called_once_with(4242, "system")
        moved.assert_called_once_with((10.0, 20.0))
        # The cloud computer was in front already: nothing to put back but the pointer.
        back.reset_mock()
        moved.reset_mock()
        run(29638)
        back.assert_not_called()
        moved.assert_called_once_with((10.0, 20.0))

    def test_the_round_asks_which_hand_there_is_once_and_only_when_reading_inside_conversations_is_on(self) -> None:
        asked: list[dict] = []

        def hand(config: dict) -> tuple[str, str]:
            asked.append(dict(config))
            return ("system", "")

        reading = self.reading({GROUP: {"who": "苏茜", "text": "你看下", "unread": 5}})
        cloud = Cloud(on_list((GROUP, 686, 5)), in_chat(messages=(OLDER, NEWER, LAST)), in_chat(messages=(OLDER, NEWER, LAST)), ("list", {}))
        answer, _, _ = self.run_round(cloud, reading, seed={GROUP: BEFORE}, hand=hand)
        # Asked once, before anything else, and told which app's window the helper may touch.
        self.assertEqual((answer["made"], len(asked)), ([GROUP], 1))
        self.assertEqual(asked[0]["touch_app"], botmonitor.read(asked[0])["app"])
        # No news this round, and still one answer for the round — or none at all with it switched off.
        asked.clear()
        self.run_round(Cloud(("list", {})), reading, hand=hand, deep=False)
        self.assertEqual(asked, [])

    def test_with_the_helper_for_a_hand_the_presses_go_to_it(self) -> None:
        stuck = {"page": {"page": "chat", "title": "云犀POD"}}
        cloud = Cloud(("chat", stuck), ("list", {}))
        sent: list[tuple[int, list[tuple[float, float]]]] = []

        def press(window: int, path: list, how: str = "pid", timeout: float = 15.0) -> dict:
            sent.append((window, [tuple(point) for point in path]))
            return {"ok": cloud.press(OPEN_PANE, [tuple(point) for point in path])}

        with mock.patch.object(cuahelper, "press", press):
            answer, trail, _ = self.run_round(cloud, self.reading({}), hand=("helper", ""), through=None)
        self.assertEqual((answer["ok"], answer["error"]), (False, "云电脑刚才停在别的页面，已经退回消息列表：这一轮不读了，稍后再来。"))
        # The back key, as a place on the screen — inside the cloud computer's window, where the helper checks it.
        back = (CLOUD_BOX[0] + botmonitor.BACK_AT[0] * 426, CLOUD_BOX[1] + botmonitor.BACK_AT[1] * 787)
        self.assertEqual(([(window, [(round(x, 3), round(y, 3)) for x, y in path]) for window, path in sent], cloud.shapes()), ([(1680, [(round(back[0], 3), round(back[1], 3))])], [1]))
        # The helper saying it has not the grant: said so, and nothing pressed.
        cloud = Cloud(("chat", stuck), ("list", {}))
        with mock.patch.object(cuahelper, "press", press):
            answer, _, _ = self.run_round(cloud, self.reading({}), hand=("", cuahelper.NOT_GRANTED), through=None)
        self.assertEqual(answer["error"], "云电脑停在「云犀POD」里，巡检退不回消息列表：" + cuahelper.NOT_GRANTED)
        self.assertEqual((len(sent), cloud.touches), (1, []))

    def test_the_same_words_with_a_grown_unread_count_are_news_and_a_quiet_conversation_moves_only_the_count(self) -> None:
        got: list[list[dict]] = []
        seed = {OTHER: {"who": "尔言", "text": "@花农", "unread": 4}}
        reading = self.reading({OTHER: {"who": "尔言", "text": "@花农", "unread": 5}})
        cloud = Cloud(on_list((OTHER, 430, 5)), in_chat(title=OTHER, messages=(said("尔言", "@花农"),)), ("list", {}))
        answer, trail, seen = self.run_round(cloud, reading, seed=seed, hand_over=lambda news: got.append(news) or {"ok": True})
        self.assertEqual((answer["new"], answer["made"], got), ([], [], []))
        self.assertEqual(trail[-5:], [("line", "新消息 · 门店新系统-反馈群：尔言：@花农"), ("stage", "点开会话读全文…"),
                                      ("line", "点开「门店新系统-反馈群」读全文…"),
                                      ("line", "点进「门店新系统-反馈群」看了：没有比上一轮更新的消息。"), ("line", "没有新消息")])
        self.assertEqual(seen[OTHER], {"who": "尔言", "text": "@花农", "unread": 0})
        # The same words and the count not grown: nothing is news, and nothing is clicked.
        reading = self.reading({OTHER: {"who": "尔言", "text": "@花农", "unread": 4}})
        cloud = Cloud(("list", {}))
        answer, trail, seen = self.run_round(cloud, reading, seed=seed)
        self.assertEqual((answer["new"], answer["made"], cloud.touches), ([], [], []))
        self.assertEqual(trail[-1], ("line", "没有新消息"))

    def test_the_unread_count_follows_the_list_even_when_nothing_is_new(self) -> None:
        seed = {GROUP: {"who": "苏茜", "text": "你看下"}}
        # A baseline from before counts were read: the count is taken in on the first round that sees one.
        answer, _, seen = self.run_round(Cloud(("list", {})), self.reading({GROUP: {"who": "苏茜", "text": "你看下", "unread": 5}}), seed=seed)
        self.assertEqual((answer["new"], seen[GROUP]), ([], {"who": "苏茜", "text": "你看下", "unread": 5}))
        # Read on the cloud computer by the owner: the count goes down, the words are left as they were, nothing is news.
        answer, _, seen = self.run_round(Cloud(("list", {})), self.reading({GROUP: {"who": "苏茜", "text": "你看下", "unread": 0}}), seed=seen)
        self.assertEqual((answer["new"], answer["made"], seen[GROUP]), ([], [], {"who": "苏茜", "text": "你看下", "unread": 0}))
        # The count not read this time: what was kept is kept.
        answer, _, seen = self.run_round(Cloud(("list", {})), self.reading({GROUP: {"who": "苏茜", "text": "你看下"}}), seed=seen)
        self.assertEqual(seen[GROUP], {"who": "苏茜", "text": "你看下", "unread": 0})

    def test_a_conversation_that_could_not_be_read_still_hands_over_the_preview_and_says_why(self) -> None:
        got: list[list[dict]] = []
        cloud = Cloud(on_list((GROUP, 686, 5)), somewhere("花农"), ("list", {}))
        reading = self.reading({GROUP: {"who": "苏茜", "text": "你看下", "unread": 5}})
        answer, trail, seen = self.run_round(cloud, reading, seed={GROUP: BEFORE}, hand_over=lambda news: got.append(news) or {"ok": True})
        self.assertEqual(answer["made"], [GROUP])
        self.assertNotIn("more", got[0][0])
        self.assertEqual(trail[-4:], [("line", "点开「新云犀-使用反馈群」读全文…"),
                                      ("line", "没读成全文：点开的不是「新云犀-使用反馈群」（是「花农」），已经退回列表。"),
                                      ("line", "交给采集 · 新云犀-使用反馈群：苏茜：你看下"),
                                      ("line", botmonitor.WAIT_LEFT.format(group=GROUP))])
        self.assertEqual(answer["waiting"], [GROUP])
        self.assertEqual({key: value for key, value in cloud.state["pending"][0].items() if key in ("group", "text", "after")},
                         {"group": GROUP, "text": "你看下", "after": BEFORE["text"]})
        self.assertEqual(seen[GROUP], {"who": "苏茜", "text": "你看下", "unread": 0})

    def test_no_group_to_be_read_on_a_page_that_is_not_the_list(self) -> None:
        none = self.reading({})
        stuck = {"page": {"page": "chat", "title": "云犀POD"}}
        # Still on the list, only none of the groups is on it: the round goes on as it always did.
        answer, trail, _ = self.run_round(Cloud(("list", {})), none)
        self.assertEqual((answer["ok"], trail[-1]), (True, ("line", "没有新消息")))
        # Left inside a conversation by a round that was interrupted, and no grant to step back: said, and not touched.
        # Nothing was touched in the first three — a standing state, not worth coming back for in five minutes.
        answer, trail, _ = self.run_round(Cloud(("chat", stuck)), none, hand=NO_HAND)
        self.assertEqual((answer["ok"], answer["waits"], answer["error"]), (False, True, "云电脑停在「云犀POD」里，巡检退不回消息列表：" + cuahelper.NOT_GRANTED))
        answer, _, _ = self.run_round(Cloud(("chat", stuck)), none, idle=4.0)
        self.assertEqual((answer["error"], answer["waits"]), ("云电脑停在「云犀POD」里，主人正在用电脑，巡检没有去动它。", True))
        answer, _, _ = self.run_round(Cloud(("chat", stuck)), none, deep=False)
        self.assertEqual((answer["error"], answer["waits"]), ("云电脑停在「云犀POD」里，巡检不动它：这一轮读不了聊天列表。", True))
        # Touched and it came back: the reading is left to the round after, soon.
        cloud = Cloud(("chat", stuck), ("list", {}))
        answer, trail, _ = self.run_round(cloud, none)
        self.assertEqual((answer["ok"], "waits" in answer, answer["error"], cloud.touches),
                         (False, False, "云电脑刚才停在别的页面，已经退回消息列表：这一轮不读了，稍后再来。", [[at(*BACK)]]))
        self.assertEqual(trail[-1], ("line", "云电脑停在「云犀POD」里：退回消息列表…"))
        # Touched and it did not come back: said so, pressed no further, and back in five minutes.
        cloud = Cloud(("chat", stuck), ("chat", stuck), ("chat", stuck), ("chat", stuck))
        answer, _, _ = self.run_round(cloud, none)
        self.assertEqual((answer["error"], "waits" in answer, cloud.shapes()), ("云电脑没有回到消息列表页。", False, [1, 1]))


class WayTest(unittest.TestCase):
    """按压怎么送：先用管用的那种；按了没反应就换下一种，换过的记在状态文件里。"""

    def test_the_quiet_way_first_and_what_comes_after_each(self) -> None:
        self.assertEqual(cuahelper.WAYS, ("pid", "hid"))
        self.assertEqual((botmonitor._next_way("pid"), botmonitor._next_way("hid"), botmonitor._next_way("别的"), botmonitor._next_way("")), ("hid", "", "", ""))

    def test_after_a_press_that_changed_nothing_another_way_and_then_once_more(self) -> None:
        step = mock.Mock(side_effect=[True, False, False])
        self.assertTrue(botmonitor._again(1, step))  # another way there was
        self.assertTrue(botmonitor._again(1, step))  # none left: the last way once more
        self.assertFalse(botmonitor._again(2, step))
        self.assertEqual(step.call_count, 3)
        self.assertFalse(botmonitor._again(1, lambda: False) is False)

    def test_the_way_is_kept_with_the_state_and_read_back(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            self.assertEqual(botmonitor._way(config), "pid")
            botmonitor._keep(config, {"狸猫": {"who": "森森", "text": "在"}}, {"digest": "abc", "at": 1.0}, way="hid")
            self.assertEqual(botmonitor._way(config), "hid")
            self.assertEqual(json.loads((config["data_dir"] / "monitor-state.json").read_text("utf-8")),
                             {"groups": {"狸猫": {"who": "森森", "text": "在"}}, "shot": {"digest": "abc", "at": 1.0}, "way": "hid"})
            botmonitor._keep(config, {"狸猫": {"who": "森森", "text": "在"}}, way="什么都不是")
            self.assertEqual((botmonitor._way(config), "way" in json.loads((config["data_dir"] / "monitor-state.json").read_text("utf-8"))), ("pid", False))


class ReadingConfigTest(unittest.TestCase):
    def test_reading_inside_conversations_is_on_unless_the_configuration_says_otherwise(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-monitor-") as tmp:
            config = home_config(Path(tmp))
            self.assertTrue(botmonitor.read(config)["deep"])
            self.assertEqual((botmonitor.save(config, {"deep": False})[0]["deep"], botmonitor.read(config)["deep"]), (False, False))
            # The groups are not named: they stay as they were — here the factory's.
            self.assertEqual(json.loads((config["data_dir"] / "monitor.json").read_text("utf-8")), {"groups": list(botmonitor.DEFAULT_GROUPS), "deep": False})
            self.assertFalse(botmonitor.save(config, {"groups": ["狸猫"]})[0]["deep"])
            self.assertTrue(botmonitor.save(config, {"deep": True, "groups": ["狸猫", OTHER]})[0]["deep"])
            self.assertTrue(botmonitor.save(config, {"groups": ["狸猫"]})[0]["deep"])
            # Only a plain false switches it off; a group list that is not a list is refused.
            self.assertTrue(botmonitor.save(config, {"deep": "no"})[0]["deep"])
            refused = botmonitor.save(config, {"groups": "狸猫"})
            self.assertEqual((refused[1], refused[0]["ok"]), (200, False))


if __name__ == "__main__":
    unittest.main()
