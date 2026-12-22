#!/usr/bin/env python3
"""交给 mcode 做的一轮巡检：把要求写下来、交给 TUI、收结果、记基线、留待读、建事项。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botmonitor  # noqa: E402
import mcodetui  # noqa: E402
import mcoderound  # noqa: E402


def home_config(tmp: Path, groups: list[str] | None = None) -> dict[str, Any]:
    data = tmp / "hlj-team"
    data.mkdir(parents=True, exist_ok=True)
    config: dict[str, Any] = {"data_dir": data, "values": {}}
    botmonitor.save(config, {"groups": ["狸猫"] if groups is None else groups})
    return config


def reading(**over: Any) -> dict[str, Any]:
    entry = {"who": "阿花", "text": "收银台打不开", "unread": 2, "opened": True,
             "more": "阿花：收银台打不开\n阿花：[图片]", "pictures": ["报错截图"], "error": ""}
    entry.update(over)
    return entry


class RoundTest(unittest.TestCase):
    def setUp(self) -> None:
        for name, value in (("tabs", {"/dev/ttys009": "巡检窗口"}), ("timeout", 60), ("running", [])):
            patcher = mock.patch.object(mcodetui, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def round(self, config: dict[str, Any], doc: dict[str, Any], *, idle: float = 300.0, force: bool = False,
              ensure: Any = None, send: Any = None, made: Any = None) -> tuple[dict[str, Any], dict[str, Any]]:
        seen: dict[str, Any] = {"ensure": None, "send": "", "wait": None, "items": []}

        def do_ensure(cfg: Any, workdir: Any, prompt: str = "") -> dict[str, Any]:
            seen["ensure"] = str(workdir)
            seen["prompt"] = prompt
            return ensure or {"ok": True, "tty": "/dev/ttys009", "pid": 5, "started": False, "reused": True, "own": False, "prompted": False}

        def do_send(tty: str, line: str) -> dict[str, Any]:
            seen["send"] = line
            return send or {"ok": True}

        def do_wait(path: Any, round_id: str, **kwargs: Any) -> dict[str, Any]:
            seen["wait"] = {"path": str(path), "round": round_id, "timeout": kwargs.get("timeout")}
            path.write_text(json.dumps({**doc, "round": round_id}, ensure_ascii=False), "utf-8")
            return {"ok": True, "result": {**doc, "round": round_id}}

        def do_items(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
            seen["items"] = entries
            return made if made is not None else [{"number": 7, "title": entry["title"], "dispatched": []} for entry in entries]

        lines: list[tuple[str, str]] = []
        result = mcoderound.run(config, make_items=do_items, stage=lambda word: lines.append(("stage", word)),
                                note=lambda kind, text: lines.append((kind, text)), force=force,
                                ensure=do_ensure, send=do_send, wait=do_wait, idle=lambda: idle)
        seen["lines"] = lines
        return result, seen

    def test_a_round_hands_the_work_to_the_tui_and_takes_back_what_it_wrote(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp))
            botmonitor.keep(config, {"狸猫": {"who": "狸猫", "text": "在吗", "unread": 0}})
            doc = {"ok": True, "summary": "狸猫有一条新反馈", "groups": {"狸猫": reading()},
                   "items": [{"title": "收银台打不开", "description": "阿花：收银台打不开，附报错截图", "asker": "阿花", "task_type": "debug"}]}
            result, seen = self.round(config, doc)
            self.assertTrue(result["ok"])
            self.assertEqual([entry["group"] for entry in result["new"]], ["狸猫"])
            self.assertEqual((result["made"], result["waiting"]), ([7], []))
            self.assertEqual([entry["title"] for entry in seen["items"]], ["收银台打不开"])
            # 交给 TUI 的那一行只说去哪读要求、把结果写到哪；要求本身写在那一轮的目录里。
            self.assertIn("prompt.md", seen["send"])
            self.assertIn("result.json", seen["send"])
            prompt = Path(seen["ensure"]) / "prompt.md"
            self.assertTrue(prompt.is_file())
            self.assertIn("狸猫", prompt.read_text("utf-8"))
            self.assertIn(seen["wait"]["round"], prompt.read_text("utf-8"))
            # 基线跟到这一轮读到的最新一条；点进去读过的会话不再等全文。
            state = json.loads((config["data_dir"] / "monitor-state.json").read_text("utf-8"))
            # 点进去读过的会话红点已经消了：基线按 0 记，下一轮再冒出来的红点才看得见。
            self.assertEqual(state["groups"]["狸猫"], {"who": "阿花", "text": "收银台打不开", "unread": 0})
            self.assertEqual(state.get("pending", []), [])
            self.assertIn(("line", "mcode 会话：复用 /dev/ttys009（巡检窗口）"), seen["lines"])
            self.assertIn(("line", "建了事项 #7：收银台打不开"), seen["lines"])

    def test_a_conversation_that_was_not_opened_waits_for_its_full_text(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp))
            botmonitor.keep(config, {"狸猫": {"who": "狸猫", "text": "在吗", "unread": 0}})
            result, _ = self.round(config, {"ok": True, "groups": {"狸猫": reading(opened=False, more="", pictures=[])}, "items": []})
            self.assertEqual(result["waiting"], ["狸猫"])
            self.assertEqual([row["group"] for row in botmonitor.pending(config)], ["狸猫"])

    def test_nothing_new_and_nothing_cut_means_nothing_handed_on(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp))
            botmonitor.keep(config, {"狸猫": {"who": "阿花", "text": "收银台打不开", "unread": 2}})
            result, seen = self.round(config, {"ok": True, "groups": {"狸猫": reading(opened=False, more="", pictures=[])}, "items": []})
            self.assertEqual((result["new"], result["made"], seen["items"]), ([], [], []))
            self.assertIn(("line", "没有新消息"), seen["lines"])

    def test_a_conversation_that_was_opened_and_read_is_new_even_when_the_list_looks_the_same(self) -> None:
        # 列表上的字和基线一样、未读数也没涨，但 mcode 点进去读到了基线之后的消息：这就是新消息，红点也该消掉。
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp))
            botmonitor.keep(config, {"狸猫": {"who": "阿花", "text": "收银台打不开", "unread": 2}})
            result, seen = self.round(config, {"ok": True, "groups": {"狸猫": reading()}, "items": []})
            self.assertEqual([entry["group"] for entry in result["new"]], ["狸猫"])
            state = json.loads((config["data_dir"] / "monitor-state.json").read_text("utf-8"))
            self.assertEqual(state["groups"]["狸猫"]["unread"], 0)

    def test_what_the_tui_cut_is_made_even_where_the_baseline_says_nothing_new(self) -> None:
        # 切成事项是 mcode 读完屏幕后的事：它读了会话里基线之后的消息，就可能交出事项，面板照收。
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp))
            botmonitor.keep(config, {"狸猫": {"who": "阿花", "text": "收银台打不开", "unread": 2}})
            result, seen = self.round(config, {"ok": True, "groups": {"狸猫": reading(opened=False, more="", pictures=[])}, "items": [
                {"title": "收银台打不开", "description": "阿花：收银台打不开"}]})
            self.assertEqual((result["new"], result["made"]), ([], [7]))

    def test_the_owner_at_the_keyboard_stops_a_round_unless_it_was_asked_for_by_hand(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp))
            result, seen = self.round(config, {"ok": True, "groups": {}, "items": []}, idle=5.0)
            self.assertEqual((result["ok"], result.get("waits"), seen["ensure"]), (True, True, None))
            result, seen = self.round(config, {"ok": True, "groups": {}, "items": []}, idle=5.0, force=True)
            self.assertEqual((result["ok"], seen["ensure"] is not None), (True, True))

    def test_a_tui_that_cannot_be_reached_says_why_and_nothing_is_typed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp))
            result, seen = self.round(config, {"ok": True, "groups": {}, "items": []},
                                      ensure={"ok": False, "error": mcodetui.NO_MCODE})
            self.assertEqual((result["ok"], result["error"], seen["send"]), (False, mcodetui.NO_MCODE, ""))

    def test_a_tui_that_will_not_take_the_round_says_why(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp))
            result, _ = self.round(config, {"ok": True, "groups": {}, "items": []},
                                   send={"ok": False, "error": "/dev/ttys009 上已经没有 mcode 在跑了。"})
            self.assertFalse(result["ok"])
            self.assertIn("ttys009", result["error"])

    def test_a_round_without_a_group_to_watch_does_nothing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-mcode-") as tmp:
            config = home_config(Path(tmp), groups=[])
            result, seen = self.round(config, {"ok": True, "groups": {}, "items": []})
            self.assertEqual((result["ok"], result["note"], seen["ensure"]), (True, "没有配置要监控的群。", None))


class ParseTest(unittest.TestCase):
    def test_what_the_tui_wrote_is_kept_within_its_limits(self) -> None:
        doc = {"groups": {"狸猫": {"who": "阿" * 200, "text": "字" * 900, "unread": -3, "opened": 1, "more": "全" * 9000,
                                   "pictures": ["图" * 3000] * 20, "error": "读不到"}},
               "items": [{"title": "标题", "description": "经过", "asker": "阿花", "task_type": "requirement", "done_means": "能用了"},
                         {"title": "", "description": "没有标题的不要"},
                         {"title": "没有经过的不要", "description": ""},
                         "不是对象的不要"],
               "screenshots": ["/tmp/a.png"]}
        parsed = mcoderound.parse(doc, ["狸猫", "没人提的群"])
        entry = parsed["groups"]["狸猫"]
        self.assertEqual((len(entry["who"]), len(entry["text"]), len(entry["more"])), (64, 500, 6000))
        self.assertEqual((entry["unread"], entry["opened"], len(entry["pictures"]), len(entry["pictures"][0])), (None, True, 8, 1500))
        self.assertEqual([item["title"] for item in parsed["items"]], ["标题"])
        self.assertEqual(parsed["items"][0]["task_type"], "requirement")
        # 没提到的群也有一条：空的读数，问起来时如实说没读到。
        self.assertEqual(parsed["groups"]["没人提的群"], {"who": "", "text": "", "unread": None, "opened": False, "more": "",
                                                          "pictures": [], "error": ""})

    def test_nothing_written_is_nothing_read(self) -> None:
        parsed = mcoderound.parse({}, ["狸猫"])
        self.assertEqual((parsed["ok"], parsed["items"], parsed["summary"]), (True, [], ""))


class PromptTest(unittest.TestCase):
    def test_the_prompt_says_where_to_look_what_was_seen_and_where_to_write(self) -> None:
        text = mcoderound.prompt({"groups": ["狸猫", "门店群"], "app": "云电脑"},
                                 {"狸猫": {"who": "阿花", "text": "在吗", "unread": 3}}, "r-1", Path("/tmp/result.json"))
        for word in ("云电脑", "狸猫", "门店群", "阿花：在吗", "未读 3", "还没有基线", "/tmp/result.json", '"round": "r-1"',
                     "不要点输入框", "返回键", "有红点", "一律点开"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
