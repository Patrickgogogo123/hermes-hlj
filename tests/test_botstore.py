#!/usr/bin/env python3
"""The bots' store keeps chats, turns and items the way the item store of the app it copies does."""

from __future__ import annotations

import importlib.util
import sqlite3
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(relative: str) -> types.ModuleType:
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_test_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


botstore = load("plugins/hlj-team/botstore.py")


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        # Cleaned up as enterContext would, which the 3.9 the repository runs on has not got.
        scratch = __import__("tempfile").TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = scratch.name
        self.db = Path(self.tmp) / "bots.sqlite3"

    def sql(self, query: str, *args: object) -> list[tuple]:
        conn = sqlite3.connect(str(self.db))
        try:
            return conn.execute(query, args).fetchall()
        finally:
            conn.close()


class ChatTests(StoreCase):
    def test_every_bot_gets_one_home_chat_and_only_one(self):
        botstore.ensure_home_chats(self.db, ["m4", "qwen"])
        botstore.ensure_home_chats(self.db, ["m4", "qwen", "ds"])
        rows = botstore.chats(self.db)
        self.assertEqual(sorted(row["id"] for row in rows), ["home-ds", "home-m4", "home-qwen"])
        self.assertEqual({row["title"] for row in rows}, {"主聊天"})

    def test_an_item_chat_is_made_once_and_keeps_its_first_title(self):
        first = botstore.item_chat(self.db, "qwen", 12, "#12 · 订单为空")
        again = botstore.item_chat(self.db, "qwen", 12, "别的名字")
        self.assertEqual(first["id"], "item-12-qwen")
        self.assertEqual(again["title"], "#12 · 订单为空")
        self.assertEqual(again["kind"], "item")
        self.assertEqual(botstore.chats(self.db, "qwen", kind="item")[0]["item_number"], 12)

    def test_the_headline_follows_who_spoke_last(self):
        botstore.ensure_home_chats(self.db, ["m4"])
        chat_id = botstore.home_chat_id("m4")
        botstore.append(self.db, chat_id, "message", "owner", {"text": "扫一下两个群"})
        botstore.append(self.db, chat_id, "message", "bot", {"text": "好的，这一轮读到 6 条。"})
        botstore.append(self.db, chat_id, "message", "bot", {"text": "新建了 2 件事。"})
        row = botstore.chat(self.db, chat_id)
        self.assertEqual(row["last_asked"], "扫一下两个群")
        self.assertEqual(row["last_said"], "新建了 2 件事。")
        self.assertEqual(row["unread"], 2)
        botstore.mark_read(self.db, chat_id)
        self.assertEqual(botstore.chat(self.db, chat_id)["unread"], 0)

    def test_rows_keep_their_order_and_merge_when_changed(self):
        botstore.ensure_home_chats(self.db, ["m4"])
        chat_id = botstore.home_chat_id("m4")
        first = botstore.append(self.db, chat_id, "turn", None, {"turn": "t1"}, "t1")
        second = botstore.append(self.db, chat_id, "tool_call", None, {"name": "screenshot", "label": "截图"}, "t1")
        self.assertEqual((first["seq"], second["seq"]), (1, 2))
        merged = botstore.merge_entry(self.db, second["id"], {"state": "failed"})
        self.assertEqual((merged["body"]["name"], merged["body"]["state"]), ("screenshot", "failed"))
        self.assertIsNone(botstore.merge_entry(self.db, 9999, {"x": 1}))
        self.assertEqual([row["seq"] for row in botstore.journal(self.db, chat_id, after=1)], [2])

    def test_a_row_of_an_unknown_kind_is_refused(self):
        botstore.ensure_home_chats(self.db, ["m4"])
        with self.assertRaises(ValueError):
            botstore.append(self.db, botstore.home_chat_id("m4"), "shout", "owner", {"text": "x"})
        with self.assertRaises(ValueError):
            botstore.append(self.db, botstore.home_chat_id("m4"), "message", "stranger", {"text": "x"})


class TurnTests(StoreCase):
    def setUp(self) -> None:
        super().setUp()
        botstore.ensure_home_chats(self.db, ["m4"])
        self.chat_id = botstore.home_chat_id("m4")

    def test_a_turn_waits_then_runs_then_ends_once(self):
        turn = botstore.create_turn(self.db, self.chat_id, "m4", "intake", item_number=3)
        self.assertEqual(turn["status"], "queued")
        claimed = botstore.claim_turn(self.db, turn["id"], 4242)
        self.assertEqual((claimed["status"], claimed["pid"]), ("running", 4242))
        botstore.count_step(self.db, turn["id"])
        ended = botstore.finish_turn(self.db, turn["id"], "done")
        self.assertEqual((ended["status"], ended["steps"]), ("done", 1))
        self.assertTrue(ended["ended_at"])
        self.assertEqual(botstore.finish_turn(self.db, turn["id"], "failed")["status"], "done")
        self.assertEqual(botstore.turns(self.db), [])

    def test_the_turn_row_comes_before_what_the_turn_says(self):
        turn = botstore.create_turn(self.db, self.chat_id, "m4", "talk")
        rows = botstore.journal(self.db, self.chat_id)
        self.assertEqual((rows[0]["kind"], rows[0]["body"]), ("turn", {"turn": turn["id"]}))
        self.assertEqual(turn["entry_id"], rows[0]["id"])

    def test_stopping_a_turn_that_never_started_ends_it(self):
        turn = botstore.create_turn(self.db, self.chat_id, "m4", "talk")
        stopped = botstore.request_stop(self.db, turn["id"])
        self.assertEqual(stopped["status"], "interrupted")
        self.assertIsNone(botstore.claim_turn(self.db, turn["id"], 1))

    def test_stopping_a_running_turn_only_asks(self):
        turn = botstore.create_turn(self.db, self.chat_id, "m4", "talk")
        botstore.claim_turn(self.db, turn["id"], 4242)
        stopped = botstore.request_stop(self.db, turn["id"])
        self.assertEqual(stopped["status"], "running")
        self.assertTrue(botstore.stop_requested(self.db, turn["id"]))
        self.assertFalse(botstore.stop_requested(self.db, "missing"))

    def test_stopping_a_turn_that_ended_changes_nothing(self):
        turn = botstore.create_turn(self.db, self.chat_id, "m4", "talk")
        botstore.finish_turn(self.db, turn["id"], "done")
        self.assertIsNone(botstore.request_stop(self.db, turn["id"]))
        self.assertFalse(botstore.stop_requested(self.db, turn["id"]))
        self.assertIsNone(botstore.request_stop(self.db, "missing"))

    def test_the_process_started_for_a_waiting_turn_is_noted_and_never_overwrites_the_one_that_claimed_it(self):
        turn = botstore.create_turn(self.db, self.chat_id, "m4", "talk")
        botstore.arm_turn(self.db, turn["id"], 4242)
        self.assertEqual((botstore.turn(self.db, turn["id"])["status"], botstore.turn(self.db, turn["id"])["pid"]), ("queued", 4242))
        botstore.claim_turn(self.db, turn["id"], 777)
        botstore.arm_turn(self.db, turn["id"], 4242)
        self.assertEqual(botstore.turn(self.db, turn["id"])["pid"], 777)

    def test_unknown_roles_and_origins_are_refused(self):
        with self.assertRaises(ValueError):
            botstore.create_turn(self.db, self.chat_id, "m4", "shout")
        with self.assertRaises(ValueError):
            botstore.create_turn(self.db, self.chat_id, "m4", "talk", origin="stranger")


class ItemTests(StoreCase):
    def setUp(self) -> None:
        super().setUp()
        botstore.ensure_home_chats(self.db, ["m4"])
        self.chat_id = botstore.home_chat_id("m4")

    def make(self, title: str = "订单列表为空") -> dict:
        return botstore.create_item(
            self.db, "m4", self.chat_id, title, description="顾问说订单 tab 是空的", done_means="说清楚为什么是空的",
            context={"group": "门店新系统-反馈群", "reporter": "书瑶"}, made_by="bot",
        )

    def test_items_are_numbered_in_order_and_start_planned(self):
        first, second = self.make(), self.make("图片打不开")
        self.assertEqual((first["number"], second["number"]), (1, 2))
        self.assertEqual((first["status"], first["version"]), ("planned", 1))
        self.assertEqual(first["context"], {"group": "门店新系统-反馈群", "reporter": "书瑶"})
        self.assertEqual(botstore.events(self.db, 1)[0]["kind"], "made")
        self.assertEqual(botstore.items(self.db)[0]["number"], 2)

    def test_a_status_change_is_versioned_and_written_down(self):
        item = self.make()
        moved = botstore.set_status(self.db, item["number"], "working", {"kind": "flow"})
        self.assertEqual((moved["status"], moved["version"]), ("working", 2))
        event = botstore.events(self.db, item["number"], kinds=("status",))[-1]
        self.assertEqual(event["data"], {"from": "planned", "to": "working", "note": ""})
        self.assertEqual(botstore.set_status(self.db, item["number"], "working", {"kind": "flow"})["version"], 2)
        self.assertEqual(len(botstore.events(self.db, item["number"], kinds=("status",))), 1)

    def test_closing_keeps_the_note_and_reopening_does_not_wipe_it(self):
        item = self.make()
        botstore.set_status(self.db, item["number"], "done", {"kind": "owner"}, "看过了")
        self.assertEqual(botstore.item(self.db, item["number"])["close_note"], "看过了")
        botstore.set_status(self.db, item["number"], "working", {"kind": "owner"})
        self.assertEqual(botstore.item(self.db, item["number"])["close_note"], "看过了")
        self.assertEqual([row["number"] for row in botstore.items(self.db)], [1])
        self.assertEqual(botstore.items(self.db, statuses=("done", "canceled")), [])

    def test_an_unknown_status_is_refused(self):
        item = self.make()
        with self.assertRaises(ValueError):
            botstore.set_status(self.db, item["number"], "finished", {"kind": "owner"})

    def test_text_changes_merge_the_context_and_keep_the_rest(self):
        item = self.make()
        changed = botstore.set_item(self.db, item["number"], title="新标题", context={"seen": "5 条消息"}, question={"q": "哪个页面"})
        self.assertEqual((changed["title"], changed["context"], changed["question"]), ("新标题", {"group": "门店新系统-反馈群", "reporter": "书瑶", "seen": "5 条消息"}, {"q": "哪个页面"}))
        botstore.set_item(self.db, item["number"], question=None)
        self.assertEqual(botstore.item(self.db, item["number"])["question"], {})
        self.assertIsNone(botstore.set_item(self.db, 99, title="x"))

    def test_what_each_bot_owes_is_one_record_per_bot(self):
        item = self.make()
        botstore.set_link(self.db, item["number"], "qwen", "locator", "item-1-qwen", "running")
        link = botstore.set_link(self.db, item["number"], "qwen", "locator", "item-1-qwen", "done", {"root_cause": "x"})
        self.assertEqual((link["state"], link["report"]), ("done", {"root_cause": "x"}))
        self.assertTrue(link["finished_at"] and link["dispatch_at"])
        self.assertEqual(len(botstore.links(self.db, item["number"])), 1)
        self.assertEqual([row["bot_id"] for row in botstore.links(self.db, bot_id="qwen", states=("done",))], ["qwen"])
        with self.assertRaises(ValueError):
            botstore.set_link(self.db, item["number"], "qwen", "locator", "c", "finished")


    def test_the_closer_is_whoever_moved_an_item_into_a_closed_status(self):
        by_flow, by_hand, still_open = self.make(), self.make("图片打不开"), self.make("还没派")
        botstore.set_status(self.db, by_flow["number"], "working", {"kind": "flow"})
        botstore.set_status(self.db, by_flow["number"], "done", {"kind": "flow"}, "合并请求已创建")
        botstore.set_status(self.db, by_hand["number"], "done", {"kind": "owner"}, "你标记为已完成")
        closers = botstore.closers(self.db)
        self.assertEqual((closers[by_flow["number"]], closers[by_hand["number"]]), ({"kind": "flow"}, {"kind": "owner"}))
        self.assertNotIn(still_open["number"], closers)


class AskTests(StoreCase):
    def test_an_open_question_is_answered_once(self):
        botstore.ensure_home_chats(self.db, ["qwen"])
        chat_id = botstore.home_chat_id("qwen")
        ask = botstore.create_ask(self.db, 7, "qwen", chat_id, "现象是在哪个后台页面？", ["客户档案", "订单列表"], recommended=1)
        self.assertEqual((ask["status"], ask["options"], ask["recommended"]), ("open", ["客户档案", "订单列表"], 1))
        answered = botstore.resolve_ask(self.db, ask["id"], "answered", {"option": 1, "text": "订单列表"})
        self.assertEqual((answered["status"], answered["answer"]["text"]), ("answered", "订单列表"))
        self.assertEqual(botstore.asks(self.db), [])
        self.assertEqual(botstore.resolve_ask(self.db, ask["id"], "answered", {})["status"], "answered")

    def test_a_recommendation_outside_the_options_is_dropped(self):
        ask = botstore.create_ask(self.db, None, "m4", "home-m4", "继续吗？", ["继续"], recommended=5)
        self.assertIsNone(ask["recommended"])

    def test_newer_questions_withdraw_the_older_ones_of_that_item(self):
        first = botstore.create_ask(self.db, 3, "m4", "home-m4", "窗口看不见，看到了说一声", kind="push_confirm")
        second = botstore.create_ask(self.db, 3, "glm54", "item-3-glm54", "这两段稿子推吗？", kind="push_confirm")
        self.assertEqual(botstore.withdraw_asks(self.db, 3, kind="push_confirm", bot_id="m4"), 1)
        self.assertEqual((botstore.ask(self.db, first["id"])["status"], botstore.ask(self.db, second["id"])["status"]), ("superseded", "open"))
        self.assertIsNone(botstore.ask(self.db, "missing"))


class PushAndAutomationTests(StoreCase):
    def test_pushes_are_kept_in_order_and_can_change_state(self):
        first = botstore.record_push(self.db, 4, "feedback", "第一段", "draft")
        botstore.record_push(self.db, 4, "deep", "第二段", "draft")
        sent = botstore.set_push(self.db, first["id"], "sent", {"ok": True})
        self.assertEqual((sent["status"], sent["result"]), ("sent", {"ok": True}))
        self.assertEqual([(row["target"], row["status"]) for row in botstore.pushes(self.db, 4)], [("feedback", "sent"), ("deep", "draft")])

    def test_an_automation_is_created_once_and_its_schedule_can_change(self):
        row = botstore.put_automation(self.db, "scan", "m4", "扫群", 120, "09:00", "21:00", "扫一下两个群", enabled=False)
        self.assertEqual((row["every_minutes"], row["enabled"]), (120, 0))
        botstore.set_automation(self.db, "scan", last_run_at="2026-12-14T08:00:00+00:00", enabled=1, unknown="ignored")
        row = botstore.put_automation(self.db, "scan", "m4", "扫群", 90, "09:00", "21:00", "扫一下两个群", enabled=True)
        self.assertEqual((row["every_minutes"], row["last_run_at"], row["enabled"]), (90, "2026-12-14T08:00:00+00:00", 1))
        self.assertEqual(botstore.put_automation(self.db, "x", "m4", "x", 1, "", "", "x", True)["every_minutes"], 15)
        self.assertEqual(len(botstore.automations(self.db)), 2)
        self.assertIsNone(botstore.automation(self.db, "missing"))


if __name__ == "__main__":
    unittest.main()
