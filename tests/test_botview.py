#!/usr/bin/env python3
"""What the page says about the team is read off the store's rows, for a scripted chat and a live one alike."""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))


def load(relative: str) -> types.ModuleType:
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_test_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


botstore = load("plugins/hlj-team/botstore.py")
botview = load("plugins/hlj-team/botview.py")
from bots import catalog  # noqa: E402

BOTS = catalog.definitions()
NAMES = {bot["id"]: bot["name"] for bot in BOTS}
T0 = datetime(2026, 12, 14, 8, 0, 0, tzinfo=timezone.utc)
NOW = T0 + timedelta(minutes=30)
ALIVE = lambda pid: True  # noqa: E731
DEAD = lambda pid: False  # noqa: E731


class TeamCase(unittest.TestCase):
    """A small team at work, written through the store's own functions."""

    def setUp(self) -> None:
        # Cleaned up as enterContext would, which the 3.9 the repository runs on has not got.
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = scratch.name
        self.db = Path(self.tmp) / "bots.sqlite3"
        botstore.ensure_home_chats(self.db, [bot["id"] for bot in BOTS])

    def sql(self, query: str, *args: object) -> None:
        conn = sqlite3.connect(str(self.db))
        try:
            conn.execute(query, args)
            conn.commit()
        finally:
            conn.close()

    def item(self, title: str, **kwargs: Any) -> dict:
        return botstore.create_item(self.db, "m4", "home-m4", title, made_by="bot", **kwargs)

    def running(self, bot_id: str, role: str, number: int | None = None, chat_id: str | None = None) -> dict:
        chat_id = chat_id or (botstore.item_chat(self.db, bot_id, number).get("id") if number else botstore.home_chat_id(bot_id))
        turn = botstore.create_turn(self.db, chat_id, bot_id, role, item_number=number)
        botstore.claim_turn(self.db, turn["id"], hash(turn["id"]) % 30000 + 1000)
        botstore.count_step(self.db, turn["id"])
        return botstore.turn(self.db, turn["id"])

    def all_rows(self, statuses: Any = None) -> dict[str, Any]:
        return {
            "chat_rows": botstore.chats(self.db),
            "turn_rows": botstore.turns(self.db, statuses=botstore.LIVE_TURN_STATES + ("done", "failed", "interrupted")),
            "ask_rows": botstore.asks(self.db, status=None),
            "item_rows": botstore.items(self.db, statuses=statuses or botstore.OPEN_STATUSES + botstore.CLOSED_STATUSES),
            "link_rows": botstore.links(self.db),
        }

    def side(self) -> dict[str, Any]:
        rows = self.all_rows()
        return {key: rows[key] for key in ("chat_rows", "turn_rows", "ask_rows", "link_rows", "item_rows")}

    def listing(self) -> dict[str, Any]:
        rows = self.all_rows()
        return {"item_list": rows["item_rows"], **{key: rows[key] for key in ("link_rows", "ask_rows", "turn_rows")}}


class SidebarTests(TeamCase):
    def test_a_bot_at_work_on_an_item_says_where(self):
        item = self.item("订单列表为空")
        self.running("qwen", "locator", item["number"])
        rows = botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE)
        qwen = next(row for row in rows if row["id"] == "qwen")
        self.assertEqual((qwen["status"], qwen["line"], qwen["place"]), ("working", "正在回复", "#1"))
        self.assertEqual(qwen["chat_id"], "home-qwen")
        self.assertEqual(qwen["model"], "MiniMax-M3.1-Flash")

    def test_a_bot_talking_in_its_home_chat_has_no_place(self):
        self.running("m4", "talk")
        row = next(row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE) if row["id"] == "m4")
        self.assertEqual((row["status"], row["line"], row["place"]), ("working", "正在回复", None))

    def test_an_open_question_is_counted_but_never_a_status(self):
        item = self.item("图片打不开")
        botstore.create_ask(self.db, item["number"], "glm54", "home-glm54", "这两段稿子推吗？", ["推送", "不推送"], 0, kind="push_confirm")
        rows = botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE)
        judge = next(row for row in rows if row["id"] == "glm54")
        self.assertEqual((judge["status"], judge["line"], judge["needs_you"]), ("idle", judge["purpose"], 1))
        self.assertEqual(sum(row["needs_you"] for row in rows), 1)

    def test_a_locator_that_handed_in_its_report_waits_for_the_ruling(self):
        item = self.item("订单列表为空")
        for bot_id in catalog.LOCATORS:
            botstore.set_link(self.db, item["number"], bot_id, "locator", f"item-{item['number']}-{bot_id}", "done", {"summary": "查到了"})
        rows = {row["id"]: row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE)}
        self.assertEqual([(rows[bot_id]["status"], rows[bot_id]["line"]) for bot_id in catalog.LOCATORS], [("waiting", "等裁定")] * len(catalog.LOCATORS))
        # The judge rules: the locators are done waiting, and the judge says so.
        botstore.set_link(self.db, item["number"], "glm54", "judge", f"item-{item['number']}-glm54", "done", {"summary": "采信 Qwen"})
        rows = {row["id"]: row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE)}
        self.assertEqual([rows[bot_id]["status"] for bot_id in catalog.LOCATORS], ["idle"] * len(catalog.LOCATORS))
        self.assertEqual((rows["glm54"]["status"], rows["glm54"]["line"]), ("ruled", "已裁定"))

    def test_a_judge_whose_link_waits_for_the_push_has_ruled(self):
        item = self.item("稿子待确认")
        botstore.set_link(self.db, item["number"], "glm54", "judge", f"item-{item['number']}-glm54", "running")
        rows = {row["id"]: row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE)}
        self.assertEqual((rows["glm54"]["status"], rows["glm54"]["line"]), ("ruled", "已裁定"))

    def test_a_closed_item_leaves_its_bots_idle(self):
        item = self.item("已经结掉的")
        botstore.set_link(self.db, item["number"], "qwen", "locator", f"item-{item['number']}-qwen", "done", {"summary": "查到了"})
        botstore.set_link(self.db, item["number"], "glm54", "judge", f"item-{item['number']}-glm54", "done", {"summary": "采信 Qwen"})
        botstore.set_status(self.db, item["number"], "done", {"kind": "flow"}, "已推送")
        rows = {row["id"]: row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE)}
        self.assertEqual((rows["qwen"]["status"], rows["glm54"]["status"]), ("idle", "idle"))

    def test_a_turn_whose_process_is_gone_is_not_at_work(self):
        self.running("ds", "talk")
        row = next(row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=DEAD) if row["id"] == "ds")
        self.assertEqual(row["status"], "idle")
        self.assertEqual(row["line"], next(bot["purpose"] for bot in BOTS if bot["id"] == "ds"))

    def test_the_last_turn_failing_leaves_a_mark_until_one_succeeds(self):
        turn = self.running("ds", "talk")
        botstore.finish_turn(self.db, turn["id"], "failed", error_code="MODEL_NO_QUOTA")
        row = next(row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE) if row["id"] == "ds")
        self.assertEqual((row["status"], row["line"]), ("failed", "上一轮没有完成"))
        again = self.running("ds", "talk")
        botstore.finish_turn(self.db, again["id"], "done")
        row = next(row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE) if row["id"] == "ds")
        self.assertEqual(row["status"], "idle")

    def test_unread_words_are_counted_but_never_a_status(self):
        botstore.append(self.db, "home-glm", "message", "bot", {"text": "报告写好了。"})
        row = next(row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE) if row["id"] == "glm")
        self.assertEqual((row["status"], row["unread"]), ("idle", 1))
        self.assertEqual([row["id"] for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=ALIVE)], ["m4", "qwen", "ds", "glm", "glm54", "fixer"])


class ItemListTests(TeamCase):
    def build(self) -> None:
        waiting = self.item("同步延迟", context={"group": "新云犀-使用反馈群"})
        botstore.set_status(self.db, waiting["number"], "waiting", {"kind": "flow"})
        botstore.set_item(self.db, waiting["number"], wait_event="等数仓同步到今天的数据")
        planned = self.item("还没派")
        working = self.item("付款失败")
        for bot_id in catalog.LOCATORS:
            botstore.set_link(self.db, working["number"], bot_id, "locator", f"item-{working['number']}-{bot_id}", "running")
        botstore.set_status(self.db, working["number"], "working", {"kind": "flow"})
        asking = self.item("客户搜不到人")
        botstore.create_ask(self.db, asking["number"], "ds", f"item-{asking['number']}-ds", "是在线索列表还是客户档案里搜的？", ["线索列表", "客户档案"], 1)
        botstore.set_status(self.db, asking["number"], "needs_you", {"kind": "bot", "bot": "ds"})
        done = self.item("佣金没显示")
        botstore.set_status(self.db, done["number"], "done", {"kind": "flow"}, "两段稿子已推送")
        canceled = self.item("重复的反馈")
        botstore.set_status(self.db, canceled["number"], "canceled", {"kind": "owner"})

    def rows(self, **extra: Any) -> list[dict[str, Any]]:
        return botview.item_rows(**self.listing(), bots=BOTS, now=NOW, alive=ALIVE, **extra)

    def test_groups_put_what_needs_the_owner_first_and_fold_the_closed_ones(self):
        self.build()
        groups = botview.groups(self.rows())
        self.assertEqual([group["key"] for group in groups], ["needs_you", "working", "waiting", "planned"])
        self.assertEqual([[row["number"] for row in group["items"]] for group in groups], [[4], [3], [1], [2]])
        closed = botview.groups(self.rows(), include_closed=True)[-1]
        self.assertEqual((closed["key"], closed["folded"], [row["number"] for row in closed["items"]]), ("closed", True, [6, 5]))

    def test_what_the_owner_closed_by_hand_sinks_below_what_the_flow_closed(self):
        self.build()
        rows = self.rows(closers=botstore.closers(self.db))
        self.assertEqual([(row["number"], row["by_hand"]) for row in rows if row["group"] == "closed"], [(5, False), (6, True)])
        self.assertEqual([row["number"] for row in rows if row["group"] != "closed"], [4, 3, 2, 1])

    def test_each_row_says_where_the_item_stands(self):
        self.build()
        stage = {row["number"]: row["stage"] for row in self.rows()}
        self.assertEqual(stage[2], "等采集派发")
        self.assertEqual(stage[3], "Qwen、DS、GLM 正在查")
        self.assertEqual(stage[4], "是在线索列表还是客户档案里搜的？")
        self.assertEqual(stage[1], "等数仓同步到今天的数据")
        self.assertEqual(stage[5], "两段稿子已推送")

    def test_progress_lists_what_each_bot_owes(self):
        self.build()
        row = next(row for row in self.rows() if row["number"] == 3)
        self.assertEqual([(step["name"], step["label"]) for step in row["progress"]], [("Qwen", "进行中"), ("DS", "进行中"), ("GLM", "进行中")])
        self.assertEqual((row["status_label"], row["reporter"], row["group"]), ("进行中", "", "working"))

    def test_the_judge_at_work_is_named(self):
        item = self.item("订单列表为空")
        botstore.set_status(self.db, item["number"], "working", {"kind": "flow"})
        botstore.set_link(self.db, item["number"], "glm54", "judge", "item-1-glm54", "running")
        row = self.rows()[0]
        self.assertEqual((row["stage"], row["progress"][0]["role"]), ("GLM 5.4 正在裁定", "judge"))

    def test_a_bot_back_at_work_after_its_question_shows_as_running(self):
        item = self.item("客户搜不到人")
        botstore.set_link(self.db, item["number"], "ds", "locator", f"item-{item['number']}-ds", "done")
        self.running("ds", "locator", item["number"])
        rows = botview.item_rows(**self.listing(), bots=BOTS, now=NOW, alive=ALIVE)
        self.assertEqual(rows[0]["progress"][0]["state"], "running")


class TranscriptTests(TeamCase):
    def chat_rows(self, chat_id: str) -> list[dict[str, Any]]:
        return botview.transcript(botstore.journal(self.db, chat_id), botstore.turns(self.db, statuses=botstore.TURN_STATES), botstore.asks(self.db, status=None), now=NOW, alive=ALIVE)

    def test_a_turn_is_one_line_with_its_tool_calls_folded_under_it(self):
        botstore.append(self.db, "home-qwen", "message", "request", {"text": "M4 派来一件事：#3 订单列表为空", "from": "m4", "item": 3})
        turn = botstore.create_turn(self.db, "home-qwen", "qwen", "locator", item_number=3)
        botstore.claim_turn(self.db, turn["id"], 4242)
        botstore.append(self.db, "home-qwen", "tool_call", None, {"name": "sls_logs", "label": "查日志 · prod · hplus", "ms": 1834}, turn["id"])
        botstore.append(self.db, "home-qwen", "message", "bot", {"text": "先看当天有没有发版。"}, turn["id"])
        botstore.append(self.db, "home-qwen", "tool_call", None, {"name": "sls_logs", "label": "查发版时间线", "ms": 900}, turn["id"])
        botstore.append(self.db, "home-qwen", "message", "owner", {"text": "顺便看下 pre 环境"})
        blocks = self.chat_rows("home-qwen")
        self.assertEqual([block["type"] for block in blocks], ["message", "turn", "message", "message"])
        self.assertEqual((blocks[1]["label"], blocks[1]["status"], len(blocks[1]["steps"])), ("处理中…", "running", 2))
        self.assertEqual((blocks[0]["role"], blocks[0]["from"], blocks[0]["item"]), ("request", "m4", 3))
        self.assertEqual((blocks[3]["role"], blocks[3]["text"]), ("owner", "顺便看下 pre 环境"))

    def test_how_a_turn_ended(self):
        turn = botstore.create_turn(self.db, "home-ds", "ds", "talk")
        blocks = self.chat_rows("home-ds")
        self.assertEqual(blocks[-1]["label"], "思考中")
        botstore.claim_turn(self.db, turn["id"], 4242)
        self.sql("UPDATE turns SET started_at = ? WHERE id = ?", NOW.isoformat(), turn["id"])
        self.assertEqual(self.chat_rows("home-ds")[-1]["label"], "思考中")
        botstore.count_step(self.db, turn["id"])
        self.assertEqual(self.chat_rows("home-ds")[-1]["label"], "处理中…")
        botstore.finish_turn(self.db, turn["id"], "done")
        self.sql("UPDATE turns SET ended_at = ? WHERE id = ?", (NOW + timedelta(seconds=80)).isoformat(), turn["id"])
        block = self.chat_rows("home-ds")[-1]
        self.assertEqual((block["label"], block["status"], block["elapsed"]), ("已工作 1 分 20 秒", "done", 80))

    def test_a_turn_whose_process_died_says_so(self):
        turn = botstore.create_turn(self.db, "home-glm", "glm", "talk")
        botstore.claim_turn(self.db, turn["id"], 777)
        rows = botstore.turns(self.db, statuses=botstore.TURN_STATES)
        blocks = botview.transcript(botstore.journal(self.db, "home-glm"), rows, [], now=NOW, alive=DEAD)
        self.assertEqual((blocks[-1]["label"], blocks[-1]["error_code"]), ("已中断", "BOT_CRASHED"))

    def test_a_turn_whose_process_died_before_it_was_claimed_is_not_at_work(self):
        turn = botstore.create_turn(self.db, "home-glm", "glm", "talk")
        botstore.arm_turn(self.db, turn["id"], 777)
        row = next(row for row in botview.sidebar(BOTS, **self.side(), now=NOW, alive=DEAD) if row["id"] == "glm")
        self.assertEqual(row["status"], "idle")
        dead = botview.transcript(botstore.journal(self.db, "home-glm"), botstore.turns(self.db, statuses=botstore.TURN_STATES), [], now=NOW, alive=DEAD)[-1]
        self.assertEqual((dead["label"], dead["error_code"]), ("已中断", "BOT_CRASHED"))
        # One that is waiting with no process noted yet is between being made and being started.
        botstore.create_turn(self.db, "home-glm", "glm", "talk")
        self.assertEqual(botview.transcript(botstore.journal(self.db, "home-glm"), botstore.turns(self.db, statuses=botstore.TURN_STATES), [], now=NOW, alive=DEAD)[-1]["label"], "思考中")

    def test_how_long_a_cut_short_turn_lasted_is_said(self):
        turn = botstore.create_turn(self.db, "home-ds", "ds", "talk")
        botstore.claim_turn(self.db, turn["id"], 4242)
        self.sql("UPDATE turns SET started_at = ? WHERE id = ?", NOW.isoformat(), turn["id"])
        botstore.finish_turn(self.db, turn["id"], "interrupted", error_code="BOT_STOPPED", error_message="被你停止")
        self.sql("UPDATE turns SET ended_at = ? WHERE id = ?", (NOW + timedelta(seconds=80)).isoformat(), turn["id"])
        self.assertEqual(self.chat_rows("home-ds")[-1]["label"], "1 分 20 秒后中断")

    def test_failed_and_interrupted_turns_carry_their_reason(self):
        turn = botstore.create_turn(self.db, "home-glm54", "glm54", "judge")
        botstore.claim_turn(self.db, turn["id"], 1)
        botstore.finish_turn(self.db, turn["id"], "failed", error_code="MODEL_NO_QUOTA", error_message="额度不足")
        block = self.chat_rows("home-glm54")[-1]
        self.assertEqual((block["status"], block["label"].endswith("后失败"), block["error_message"]), ("failed", True, "额度不足"))

    def test_a_tool_call_without_its_turn_still_shows(self):
        botstore.append(self.db, "home-m4", "tool_call", None, {"name": "screenshot", "label": "截图"}, "lost")
        blocks = self.chat_rows("home-m4")
        self.assertEqual((blocks[0]["type"], len(blocks[0]["steps"]), blocks[0]["steps"][0]["label"]), ("turn", 1, "截图"))

    def test_a_question_card_shows_how_it_was_answered(self):
        ask = botstore.create_ask(self.db, 5, "ds", "home-ds", "哪个页面？", ["A", "B"], 0)
        botstore.append(self.db, "home-ds", "card", None, {"card": "ask", "ask": ask["id"]})
        self.assertEqual(self.chat_rows("home-ds")[-1]["ask_state"], "open")
        botstore.resolve_ask(self.db, ask["id"], "answered", {"text": "A"})
        card = self.chat_rows("home-ds")[-1]
        self.assertEqual((card["ask_state"], card["answer"]["text"], card["options"], card["recommended"]), ("answered", "A", ["A", "B"], 0))


class DetailTests(TeamCase):
    def build(self) -> dict:
        item = self.item("订单列表为空", description="顾问说订单 tab 是空的", done_means="说清楚为什么是空的",
                         context={"group": "门店新系统-反馈群", "reporter": "书瑶", "screenshots": ["items/1/shots/001.png"],
                                  "drafts": {"feedback": "这是使用问题。", "report": "根因：…", "errors": []}})
        number = item["number"]
        botstore.set_link(self.db, number, "qwen", "locator", "item-1-qwen", "done", {"root_cause": "账号未关联", "confidence": 0.8})
        botstore.set_link(self.db, number, "ds", "locator", "item-1-ds", "failed", error_code="MODEL_RATE_LIMITED")
        botstore.set_link(self.db, number, "glm", "locator", "item-1-glm", "done", {"root_cause": "账号未关联", "confidence": 0.7})
        botstore.set_link(self.db, number, "glm54", "judge", "item-1-glm54", "done")
        botstore.add_event(self.db, number, "handoff", {"kind": "bot", "bot": "m4"}, {"to": "qwen"})
        botstore.add_event(self.db, number, "report", {"kind": "bot", "bot": "qwen"}, {})
        botstore.add_event(self.db, number, "verdict", {"kind": "bot", "bot": "glm54"}, {"summary": "采信 Qwen 和 GLM"})
        botstore.add_event(self.db, number, "push", {"kind": "flow"}, {"target": "feedback", "status": "draft"})
        botstore.add_event(self.db, number, "commented", {"kind": "owner"}, {"text": "这个客户昨天才建的号"})
        botstore.record_push(self.db, number, "feedback", "这是使用问题。", "draft")
        botstore.create_ask(self.db, number, "glm54", "item-1-glm54", "这两段稿子推吗？", ["推送", "不推送"], 0, kind="push_confirm")
        return botstore.item(self.db, number)

    def test_the_detail_shows_each_bot_part_and_the_judgement(self):
        item = self.build()
        rows = self.all_rows()
        detail = botview.item_detail(item, botstore.events(self.db, item["number"]), rows["link_rows"], rows["ask_rows"], botstore.pushes(self.db, item["number"]), BOTS, now=NOW)
        self.assertEqual([(report["name"], report["state"]) for report in detail["reports"]], [("Qwen", "done"), ("DS", "failed"), ("GLM", "done")])
        self.assertEqual((detail["reports"][1]["reason"], detail["reports"][0]["report"]["confidence"]), ("被限流", 0.8))
        self.assertEqual((detail["judge"]["name"], detail["judge"]["state"]), ("GLM 5.4", "done"))
        self.assertEqual(detail["verdict"]["summary"], "采信 Qwen 和 GLM")
        self.assertEqual((detail["drafts"]["feedback"], detail["screenshots"], detail["reporter"]), ("这是使用问题。", ["items/1/shots/001.png"], "书瑶"))
        self.assertEqual((detail["pushes"][0]["target"], detail["asks"][0]["kind"]), ("feedback", "push_confirm"))
        self.assertEqual(detail["chats"]["qwen"], "item-1-qwen")
        self.assertEqual((detail["status_label"], detail["group_name"], detail["happened_at"]), ("已计划", "门店新系统-反馈群", ""))

    def test_the_timeline_reads_as_what_happened(self):
        item = self.build()
        detail = botview.item_detail(item, botstore.events(self.db, item["number"]), [], botstore.asks(self.db, status=None), [], BOTS, now=NOW)
        lines = [event["line"] for event in detail["timeline"]]
        self.assertEqual(lines, [
            "采集建了这件事", "采集把它交给了 Qwen", "Qwen 交了报告",
            "GLM 5.4 裁定：采信 Qwen 和 GLM", "流程没有推送反馈群摘要",
        ])
        self.assertEqual((detail["comments"][0]["who"], detail["comments"][0]["text"]), ("你", "这个客户昨天才建的号"))

    def test_a_name_in_chinese_reads_as_one_phrase_and_one_in_latin_is_set_off(self):
        self.assertEqual([botview.said("你", "建了这件事"), botview.said("流程", "没有推送反馈群摘要"), botview.said("GLM 5.4", "交了报告")], ["你建了这件事", "流程没有推送反馈群摘要", "GLM 5.4 交了报告"])

    def test_a_sent_push_and_a_bot_status_change_read_correctly(self):
        item = self.item("x")
        botstore.add_event(self.db, item["number"], "push", {"kind": "bot", "bot": "glm54"}, {"target": "deep", "status": "sent"})
        botstore.set_status(self.db, item["number"], "working", {"kind": "flow"})
        detail = botview.item_detail(botstore.item(self.db, item["number"]), botstore.events(self.db, item["number"]), [], [], [], BOTS, now=NOW)
        self.assertEqual([event["line"] for event in detail["timeline"]], ["采集建了这件事", "GLM 5.4 推送了研发群报告", "流程：已计划 → 进行中"])
        self.assertEqual((detail["verdict"], detail["drafts"]["errors"], detail["judge"]), (None, [], None))


class HomeTests(TeamCase):
    def test_a_bots_home_shows_only_what_it_has_a_hand_in(self):
        mine = self.item("订单列表为空")
        other = self.item("别人建的", context={})
        botstore.create_item(self.db, "owner", "home-qwen", "你在聊天里问的", made_by="owner")
        for bot_id in ("qwen", "ds"):
            botstore.set_link(self.db, mine["number"], bot_id, "locator", f"item-{mine['number']}-{bot_id}", "running")
        botstore.set_status(self.db, mine["number"], "working", {"kind": "flow"})
        botstore.set_status(self.db, other["number"], "done", {"kind": "flow"}, "已完成")
        rows = botview.item_rows(**self.listing(), bots=BOTS, now=NOW, alive=ALIVE)
        home = botview.home("qwen", rows, now=NOW)
        self.assertEqual([[row["number"] for row in section["items"]] for section in home["sections"]], [[], [mine["number"]], [], []])
        self.assertEqual((home["headline"], home["working"]), ("1 个工作中", 1))
        m4_home = botview.home("m4", rows, now=NOW)
        # M4 made both items, so it still follows the one at work and lists the finished one folded at the end.
        self.assertEqual((m4_home["headline"], [row["number"] for row in m4_home["sections"][-1]["items"]]), ("1 个工作中", [other["number"]]))
        glm_home = botview.home("glm", rows, now=NOW)
        self.assertEqual((glm_home["headline"], len(glm_home["sections"])), ("空闲", 4))

    def test_an_automation_says_when_it_runs_next(self):
        botstore.put_automation(self.db, "scan", "m4", "扫群", 120, "09:00", "21:00", "扫一下两个群", enabled=True)
        botstore.set_automation(self.db, "scan", next_run_at=(NOW + timedelta(hours=2)).isoformat(), last_run_at=NOW.isoformat(), last_result="读到 6 条")
        view = botview.automations_view(botstore.automations(self.db), now=NOW)[0]
        self.assertEqual((view["label"], view["next_clock"], view["last_result"]), ("扫群", "18:30", "读到 6 条"))
        botstore.set_automation(self.db, "scan", enabled=0)
        self.assertEqual(botview.automations_view(botstore.automations(self.db), now=NOW)[0]["next_clock"], "")


class WordingTests(unittest.TestCase):
    def test_durations_are_said_not_counted(self):
        self.assertEqual([botview.duration(value) for value in (5, 42, 60, 80, 3600, 7500, None, "x")], ["5 秒", "42 秒", "1 分", "1 分 20 秒", "1 小时", "2 小时 5 分", "", ""])

    def test_clock_follows_the_owners_day(self):
        base = datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)  # 16:00 in Beijing
        self.assertEqual(botview.clock(base.isoformat(), NOW), "16:00")
        self.assertEqual(botview.clock((base - timedelta(days=1)).isoformat(), NOW), "昨天 16:00")
        self.assertEqual(botview.clock("2026-11-30T08:00:00+00:00", NOW), "11月30日")
        self.assertEqual(botview.clock("2025-11-30T08:00:00+00:00", NOW), "2025年11月30日")
        self.assertEqual(botview.clock("", NOW), "")

    def test_a_reason_without_words_is_its_code(self):
        self.assertEqual((botview.reason("MODEL_NO_QUOTA"), botview.reason("SOMETHING_ELSE"), botview.reason(None)), ("额度不足", "SOMETHING_ELSE", "未知原因"))


class DialogueTests(TeamCase):
    """What a bot said to the other bots: one thread per item, and no words from a person."""

    def rows(self) -> dict[str, Any]:
        links = botstore.links(self.db)
        return {
            "item_list": botstore.items(self.db, statuses=botstore.OPEN_STATUSES + botstore.CLOSED_STATUSES),
            "link_rows": links,
            "turn_rows": botstore.turns(self.db, statuses=botstore.TURN_STATES),
            "ask_rows": botstore.asks(self.db, status=None),
            "journals": {str(link["chat_id"]): botstore.journal(self.db, str(link["chat_id"])) for link in links if link.get("chat_id")},
        }

    def dispatch(self, title: str = "订单列表为空") -> tuple[int, dict[str, str]]:
        number = self.item(title)["number"]
        chats = {}
        for bot_id in catalog.LOCATORS:
            chat = botstore.item_chat(self.db, bot_id, number, f"#{number} · {title}")
            botstore.append(self.db, chat["id"], "message", "request", {"text": "M4 派来一件事。", "from": "m4", "item": number})
            botstore.set_link(self.db, number, bot_id, "locator", chat["id"], "running")
            turn = botstore.create_turn(self.db, chat["id"], bot_id, "locator", origin="flow", item_number=number)
            botstore.claim_turn(self.db, turn["id"], 4242)
            chats[bot_id] = chat["id"]
        return number, chats

    def talk(self, bot_id: str) -> list[dict[str, Any]]:
        rows = self.rows()
        return botview.dialogue(bot_id, BOTS, rows["item_list"], rows["link_rows"], rows["journals"], rows["turn_rows"], rows["ask_rows"], now=NOW, alive=ALIVE)

    def test_a_locator_reads_the_request_and_its_own_report(self):
        number, chats = self.dispatch()
        botstore.append(self.db, chats["qwen"], "message", "bot", {"text": "查到了：订单没落库。"})
        threads = self.talk("qwen")
        self.assertEqual([thread["item"] for thread in threads], [number])
        self.assertEqual(threads[0]["state"], "running")
        said = [(block["type"], block.get("who")) for block in threads[0]["blocks"]]
        self.assertIn(("message", "m4"), said)
        self.assertIn(("message", "qwen"), said)
        self.assertIn(("turn", "qwen"), said)

    def test_what_a_person_wrote_is_left_out(self):
        _, chats = self.dispatch()
        botstore.append(self.db, chats["qwen"], "message", "owner", {"text": "再扫一遍门店群"})
        threads = self.talk("qwen")
        texts = [block.get("text") for block in threads[0]["blocks"] if block["type"] == "message"]
        self.assertNotIn("再扫一遍门店群", texts)
        self.assertEqual(len(texts), 1)

    def test_the_intake_bot_reads_the_chats_it_handed_work_to(self):
        _, chats = self.dispatch()
        for bot_id, chat in chats.items():
            botstore.append(self.db, chat, "message", "bot", {"text": f"{bot_id} 的报告"})
        threads = self.talk("m4")
        self.assertEqual(len(threads), 1)
        who = [block.get("who") for block in threads[0]["blocks"] if block["type"] == "message"]
        self.assertEqual(who.count("m4"), len(catalog.LOCATORS))
        for bot_id in catalog.LOCATORS:
            self.assertIn(bot_id, who)

    def test_a_question_to_the_owner_is_a_notice(self):
        number, chats = self.dispatch()
        ask = botstore.create_ask(self.db, number, "ds", chats["ds"], "是哪个账号下的单？", ["这个账号", "另一个账号"], 0)
        botstore.append(self.db, chats["ds"], "card", None, {"card": "ask", "ask": ask["id"]})
        notices = [block for block in self.talk("ds")[0]["blocks"] if block["type"] == "ask"]
        self.assertEqual(len(notices), 1)
        self.assertEqual((notices[0]["question"], notices[0]["ask_state"], notices[0]["who"]), ("是哪个账号下的单？", "open", "ds"))

    def test_threads_are_newest_first(self):
        first, _ = self.dispatch("旧的一件事")
        second, _ = self.dispatch("新的一件事")
        for number, stamp in ((first, "2026-12-14T08:00:00+00:00"), (second, "2026-12-14T09:00:00+00:00")):
            self.sql("UPDATE items SET updated_at = ? WHERE number = ?", stamp, number)
            self.sql("UPDATE journal SET at = ? WHERE chat_id IN (SELECT chat_id FROM item_links WHERE item_number = ?)", stamp, number)
        self.assertEqual([thread["item"] for thread in self.talk("qwen")], [second, first])


if __name__ == "__main__":
    unittest.main()
