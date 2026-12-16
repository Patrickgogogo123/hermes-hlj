#!/usr/bin/env python3
"""The bots' own work: a turn from its first model call to the item's next step."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botflow  # noqa: E402
import botmodel  # noqa: E402
import botstore  # noqa: E402
import bottools  # noqa: E402
import bothost  # noqa: E402
import triage  # noqa: E402
from bots import catalog  # noqa: E402


def load_runner() -> Any:
    path = ROOT / "plugins" / "hlj-team" / "bin" / "botrun.py"
    spec = importlib.util.spec_from_file_location("hlj_test_botrun", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


botrun = load_runner()


def make_config(tmp: Path, **values: str) -> dict[str, Any]:
    """A home of its own, so a test never reads the machine's settings."""
    home = tmp / "home"
    (home / "hlj-team").mkdir(parents=True, exist_ok=True)
    (home / ".env").write_text("".join(f"{name}={value}\n" for name, value in values.items()), encoding="utf-8")
    config = bothost.bot_config(home, {})
    config["repository_root"] = tmp / "repos"
    bothost.ensure(config)
    return config


def team(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {bot["id"]: bot for bot in bothost.bots(config)}


def start_item(config: dict[str, Any], title: str = "门店下不了单") -> int:
    db = config["bots_db"]
    item = botstore.create_item(db, "m4", botstore.home_chat_id("m4"), title, "顾客点提交没反应", made_by="bot")
    number = int(item["number"])
    botstore.set_status(db, number, "working", {"kind": "bot", "bot": "m4"})
    return number


def locator_turn(config: dict[str, Any], number: int, bot_id: str = "qwen") -> dict[str, Any]:
    """A locator's turn as the flow makes it: a chat, the request in it, a link, a waiting turn."""
    db = config["bots_db"]
    chat = botstore.item_chat(db, bot_id, number, f"#{number}")
    botstore.set_link(db, number, bot_id, "locator", chat["id"], "running")
    botstore.append(db, chat["id"], "message", "request", {"text": "M4 派来一件事。", "from": "m4", "item": number})
    return botstore.create_turn(db, chat["id"], bot_id, "locator", origin="flow", item_number=number)


def tool_call(name: str, **args: Any) -> dict[str, Any]:
    return {
        "role": "assistant", "content": "",
        "tool_calls": [{"id": f"call_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}],
    }


class FakeModel:
    """A model that answers what the test wrote, and keeps what it was asked."""

    def __init__(self, *answers: Any):
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, config: Any, bot: Any, messages: Any, tools: Any = None, timeout: int = 120,
                 force: str | None = None) -> dict[str, Any]:
        self.calls.append({
            "bot": bot["id"],
            "tools": [spec["function"]["name"] for spec in (tools or [])],
            "system": str(messages[0].get("content") or ""),
            "messages": list(messages),
            "force": force,
        })
        if not self.answers:
            return {"role": "assistant", "content": "没有更多要做的了。"}
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = make_config(self.tmp)
        self.db = self.config["bots_db"]

    def box(self, bot_id: str, role: str, item: dict[str, Any] | None = None, chat_id: str = "chat") -> bottools.Toolbox:
        return bottools.Toolbox(self.config, team(self.config)[bot_id], chat_id, role, item=item)


class ModelTests(Case):
    def test_the_key_is_read_by_the_name_the_provider_gives(self):
        self.config["values"] = {"ZHIPU_API_KEY": "sk-secret-value-1234567890"}
        url, key = botmodel.endpoint(self.config, {"id": "glm", "name": "GLM", "provider": "zhipu"})
        self.assertTrue(url.endswith("/api/paas/v4"))
        self.assertEqual(key, "sk-secret-value-1234567890")

    def test_a_missing_key_says_which_variable_and_never_a_value(self):
        self.config["values"] = {}
        with self.assertRaises(botmodel.ModelError) as caught:
            botmodel.endpoint(self.config, {"id": "glm", "name": "GLM", "provider": "zhipu"})
        self.assertEqual(caught.exception.code, "MODEL_NO_CREDENTIAL")
        self.assertIn("ZHIPU_API_KEY", caught.exception.message)

    def test_a_completion_keeps_the_tool_calls_and_drops_what_the_gateway_adds(self):
        self.config["values"] = {"DASHSCOPE_API_KEY": "sk-secret-value-1234567890"}
        sent: list[dict[str, Any]] = []

        def post(url: str, key: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
            sent.append(payload)
            return {"choices": [{"message": {
                "content": "", "reasoning_content": "我想想",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "sls_logs", "arguments": '{"service": "order"}'}}],
            }}]}

        with mock.patch.object(triage, "_post", post):
            answer = botmodel.complete(self.config, {"id": "qwen", "provider": "dashscope", "model": "qwen3.8-flash", "params": {"enable_thinking": True}},
                                       [{"role": "user", "content": "查"}], [{"function": {"name": "sls_logs"}}])
        self.assertEqual(answer["tool_calls"][0]["function"]["name"], "sls_logs")
        self.assertNotIn("reasoning_content", answer)
        self.assertEqual(botmodel.arguments(answer["tool_calls"][0]), {"service": "order"})
        self.assertTrue(sent[0]["tools"])
        self.assertEqual(sent[0]["tool_choice"], "auto")

    def test_a_gateway_that_refuses_the_thinking_parameter_is_tried_once_without_it(self):
        self.config["values"] = {"ZHIPU_API_KEY": "sk-secret-value-1234567890"}
        sent: list[dict[str, Any]] = []

        def post(url: str, key: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
            sent.append(payload)
            if len(sent) == 1:
                raise triage.TriageError("HTTP_400")
            return {"choices": [{"message": {"content": "好"}}]}

        with mock.patch.object(triage, "_post", post):
            answer = botmodel.complete(self.config, {"id": "glm", "provider": "zhipu", "model": "glm-5.3-flash", "params": {"enable_thinking": True}},
                                       [{"role": "user", "content": "查"}])
        self.assertEqual(len(sent), 2)
        self.assertNotIn("enable_thinking", sent[1])
        self.assertEqual(answer["content"], "好")

    def test_a_refusal_keeps_the_code_and_not_the_provider_body(self):
        self.config["values"] = {"MINIMAX_API_KEY": "sk-secret-value-1234567890"}
        with mock.patch.object(triage, "_post", lambda *args: (_ for _ in ()).throw(triage.TriageError("MODEL_NO_QUOTA"))):
            with self.assertRaises(botmodel.ModelError) as caught:
                botmodel.complete(self.config, {"id": "m4", "provider": "minimax", "model": "MiniMax-M4", "params": {}}, [])
        self.assertEqual(caught.exception.code, "MODEL_NO_QUOTA")
        self.assertNotIn("sk-secret", caught.exception.message)

    def test_a_tool_can_be_asked_for_by_name(self):
        self.config["values"] = {"ZHIPU_API_KEY": "sk-secret-value-1234567890"}
        sent: list[dict[str, Any]] = []

        def post(url: str, key: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
            sent.append(payload)
            return {"choices": [{"message": {"content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "submit_report", "arguments": "{}"}}]}}]}

        with mock.patch.object(triage, "_post", post):
            botmodel.complete(self.config, {"id": "glm", "provider": "zhipu", "model": "glm-5.3-flash", "params": {}},
                              [{"role": "user", "content": "交报告"}], [{"function": {"name": "submit_report"}}],
                              force="submit_report")
        self.assertEqual(sent[0]["tool_choice"], {"type": "function", "function": {"name": "submit_report"}})

    def test_a_gateway_that_refuses_a_named_tool_is_asked_again_without_it(self):
        self.config["values"] = {"ZHIPU_API_KEY": "sk-secret-value-1234567890"}
        sent: list[dict[str, Any]] = []

        def post(url: str, key: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
            sent.append(payload)
            if len(sent) == 1:
                raise triage.TriageError("HTTP_400")
            return {"choices": [{"message": {"content": "好"}}]}

        with mock.patch.object(triage, "_post", post):
            botmodel.complete(self.config, {"id": "glm", "provider": "zhipu", "model": "glm-5.3-flash", "params": {}},
                              [{"role": "user", "content": "交报告"}], [{"function": {"name": "submit_report"}}],
                              force="submit_report")
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[1]["tool_choice"], "auto")

    def test_arguments_survive_whatever_the_gateway_sent(self):
        self.assertEqual(botmodel.arguments({"function": {"arguments": "not json"}}), {})
        self.assertEqual(botmodel.arguments({"function": {"arguments": '{"a": 1}'}}), {"a": 1})


class ToolTests(Case):
    def test_a_query_script_sees_two_credentials_and_nothing_else(self):
        config = make_config(self.tmp, DASHSCOPE_API_KEY="sk-secret-value-1234567890",
                             HLJ_DWS_HOST="10.0.0.1", HLJ_DWS_USER="reader", HLJ_DWS_PASSWORD="pw", HLJ_DWS_PORT="9030")
        env = bottools.child_env(config)
        self.assertNotIn("DASHSCOPE_API_KEY", env)
        self.assertEqual(env["HLJ_DWS_HOST"], "10.0.0.1")
        self.assertEqual(env["HLJ_DWS_PORT"], "9030")

    def test_a_half_configured_warehouse_is_not_given_to_the_script(self):
        config = make_config(self.tmp, HLJ_DWS_HOST="10.0.0.1", HLJ_DWS_USER="reader")
        self.assertNotIn("HLJ_DWS_HOST", bottools.child_env(config))

    def test_the_log_tool_wants_a_trace_or_a_word(self):
        result = self.box("qwen", "locator").call("sls_logs", {"service": "order"})
        self.assertFalse(result["ok"])
        self.assertIn("trace_id", result["error"])

    def test_code_is_read_only_inside_the_snapshot(self):
        root = Path(self.config["repository_root"])
        (root / "order").mkdir(parents=True)
        (root / "order" / "Submit.java").write_text("class Submit {\n  void pay() {}\n}\n", encoding="utf-8")
        box = self.box("qwen", "locator")
        self.assertTrue(box.call("code_read", {"path": "order/Submit.java"})["ok"])
        self.assertFalse(box.call("code_read", {"path": "../home/.env"})["ok"])
        self.assertFalse(box.call("code_read", {"path": str(root / "order" / "Submit.java")})["ok"])
        found = box.call("code_search", {"query": "pay"})
        self.assertEqual(found["hits"][0]["path"], "order/Submit.java")

    def test_a_report_is_written_to_the_item_and_ends_the_turn(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "qwen", number)
        box = self.box("qwen", "locator", item, chat["id"])
        result = box.call("submit_report", {
            "category": "代码缺陷", "root_cause": "超时后没有重试", "location": "order/Submit.java:2",
            "evidence": ["日志: timeout"], "confidence": 0.8, "gaps": ["没查到当天发版"], "summary": "下单接口超时未重试",
        })
        self.assertTrue(result["ok"])
        self.assertTrue(box.finished)
        link = botstore.links(self.db, number=number, bot_id="qwen")[0]
        self.assertEqual((link["state"], link["report"]["root_cause"], link["report"]["confidence"]), ("done", "超时后没有重试", 0.8))
        self.assertEqual(botstore.events(self.db, number, kinds=["report"])[0]["actor"]["bot"], "qwen")

    def test_a_report_says_what_it_could_not_close_and_how_to_close_it(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "qwen", number)
        result = self.box("qwen", "locator", item, chat["id"]).call("submit_report", {
            "category": "证据不足", "root_cause": "查不到", "summary": "没查到这条客资",
            "gaps": ["截图里的用户 ID 读不准"],
            "missing": [{"kind": "标识符对不上", "what": "截图里的用户 ID", "how": "请提问人给客资 ID"}],
        })
        self.assertTrue(result["ok"])
        report = botstore.links(self.db, number=number, bot_id="qwen")[0]["report"]
        self.assertEqual(report["missing"], [{"kind": "标识符对不上", "what": "截图里的用户 ID", "how": "请提问人给客资 ID"}])
        self.assertEqual(report["gaps"], ["截图里的用户 ID 读不准"])

    def test_calling_the_evidence_short_without_saying_what_is_missing_is_refused(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "qwen", number)
        box = self.box("qwen", "locator", item, chat["id"])
        result = box.call("submit_report", {"category": "证据不足", "root_cause": "查不到", "summary": "没查到"})
        self.assertFalse(result["ok"])
        self.assertFalse(box.finished)

    def test_a_gap_without_a_thing_to_get_is_not_a_gap(self):
        report = bottools.normalize_report({"missing": ["字符串", {"kind": "其他"}, {"what": "缺时间", "how": "问提问人"}]})
        self.assertEqual(report["missing"], [{"kind": "其他", "what": "缺时间", "how": "问提问人"}])

    def test_a_verdict_of_insufficient_carries_what_is_missing(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "glm54", number)
        result = self.box("glm54", "judge", item, chat["id"]).call("submit_verdict", {
            "decision": "证据不足，判不了", "summary": "三份都卡在同一个标识符上",
            "reasoning": "三份都按 70664291 查不到", "confidence": 0.3,
            "feedback": "还缺一个信息：请确认点进去的是哪个客资。", "report": "查实到：推荐本身成功；卡在客资 ID 无法确认。",
            "insufficient": True,
            "missing": [{"kind": "标识符对不上", "what": "客资 ID", "how": "请提问人提供"}],
        })
        self.assertTrue(result["ok"])
        verdict = botstore.events(self.db, number, kinds=["verdict"])[0]["data"]
        self.assertTrue(verdict["insufficient"])
        self.assertEqual(verdict["missing"][0]["what"], "客资 ID")

    def test_a_verdict_of_insufficient_without_a_gap_is_refused(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "glm54", number)
        box = self.box("glm54", "judge", item, chat["id"])
        result = box.call("submit_verdict", {
            "decision": "证据不足，判不了", "summary": "判不了", "feedback": "缺信息", "report": "缺信息",
            "insufficient": True,
        })
        self.assertFalse(result["ok"])
        self.assertFalse(box.finished)

    def test_a_question_hands_the_item_to_its_owner(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "qwen", number)
        result = self.box("qwen", "locator", item, chat["id"]).call("ask_owner", {"question": "是哪家门店？", "options": ["A", "B"], "recommended": 1})
        self.assertTrue(result["ok"])
        ask = botstore.asks(self.db, item_number=number)[0]
        self.assertEqual((ask["question"], ask["options"], ask["recommended"]), ("是哪家门店？", ["A", "B"], 1))
        self.assertEqual(botstore.item(self.db, number)["status"], "needs_you")
        self.assertIn("是哪家门店", str(botstore.item(self.db, number)["wait_event"]))

    def test_a_draft_that_carries_a_secret_or_a_delete_is_not_sent(self):
        self.assertEqual(bottools.check_drafts({"feedback": "已定位", "report": "order/Submit.java 超时"}), [])
        self.assertTrue(bottools.check_drafts({"feedback": "", "report": "x"}))
        self.assertTrue(bottools.check_drafts({"feedback": "手机号 13800138000", "report": "x"}))
        self.assertTrue(bottools.check_drafts({"feedback": "好", "report": "先 delete from orders where 1=1"}))
        self.assertTrue(bottools.check_drafts({"feedback": "traceId 是 abc", "report": "x"}))

    def test_the_same_thing_from_the_same_person_is_made_once(self):
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            box = self.box("m4", "intake", None, botstore.home_chat_id("m4"))
            first = box.call("make_item", {"title": "门店下不了单", "description": "点提交没反应", "asker": "小王"})
            again = box.call("make_item", {"title": "门店下不了单", "description": "点提交没反应", "asker": "小王"})
        self.assertTrue(first["ok"])
        self.assertTrue(again["duplicate"])
        self.assertEqual(len(botstore.items(self.db)), 1)
        self.assertEqual(botstore.links(self.db, number=first["item"]), botstore.links(self.db, number=first["item"]))


class FlowTests(Case):
    def dispatch(self, number: int) -> list[dict[str, Any]]:
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            return botflow.dispatch(self.config, number)

    def finish(self, number: int, states: dict[str, str]) -> None:
        for bot_id, state in states.items():
            row = next(r for r in botstore.links(self.db, number=number, bot_id=bot_id) if r["role"] == "locator")
            if state == "done":
                botstore.set_link(self.db, number, bot_id, "locator", row["chat_id"], "done", {"root_cause": "超时", "summary": "下单超时"})
            else:
                botstore.set_link(self.db, number, bot_id, "locator", row["chat_id"], state, error_code="MODEL_NO_QUOTA")

    def test_an_item_goes_to_three_locators_each_with_its_own_chat_and_turn(self):
        number = start_item(self.config)
        started = self.dispatch(number)
        self.assertEqual([entry["bot"] for entry in started], list(catalog.LOCATORS))
        self.assertTrue(all(entry["ok"] for entry in started))
        for bot_id in catalog.LOCATORS:
            chat = botstore.chat(self.db, botstore.item_chat_id(bot_id, number))
            self.assertEqual((chat["kind"], chat["item_number"]), ("item", number))
            rows = botstore.journal(self.db, chat["id"])
            self.assertEqual(rows[0]["role"], "request")
            self.assertIn("门店下不了单", rows[0]["body"]["text"])
            link = botstore.links(self.db, number=number, bot_id=bot_id)[0]
            self.assertEqual((link["role"], link["state"]), ("locator", "running"))
        self.assertEqual(len(botstore.events(self.db, number, kinds=["handoff"])), 3)

    def test_the_judge_starts_only_when_all_three_reports_are_in(self):
        number = start_item(self.config)
        self.dispatch(number)
        self.finish(number, {"qwen": "done", "ds": "done"})
        self.assertEqual(botflow.converge(self.config, number)["state"], "waiting")
        self.assertEqual([row for row in botstore.links(self.db, number=number) if row["role"] == "judge"], [])
        self.finish(number, {"glm": "done"})
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            self.assertEqual(botflow.converge(self.config, number)["state"], "judging")
        judge = [row for row in botstore.links(self.db, number=number) if row["role"] == "judge"][0]
        self.assertEqual((judge["bot_id"], judge["state"]), (catalog.JUDGE, "running"))
        self.assertEqual(len(botstore.events(self.db, number, kinds=["answer"])), 3)

    def test_one_locator_failing_stops_the_item_with_its_owner(self):
        number = start_item(self.config)
        self.dispatch(number)
        self.finish(number, {"qwen": "done", "ds": "failed", "glm": "done"})
        self.assertEqual(botflow.converge(self.config, number)["state"], "needs_you")
        item = botstore.item(self.db, number)
        self.assertEqual(item["status"], "needs_you")
        self.assertIn("DS", str(item["wait_event"]))
        self.assertIn("MODEL_NO_QUOTA", str(item["wait_event"]))

    def test_retry_starts_again_only_what_failed(self):
        number = start_item(self.config)
        self.dispatch(number)
        self.finish(number, {"qwen": "done", "ds": "failed", "glm": "done"})
        botflow.converge(self.config, number)
        self.assertEqual(botstore.item(self.db, number)["status"], "needs_you")
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            answer = botflow.retry(self.config, number)
        self.assertTrue(answer["ok"])
        self.assertEqual([(entry["bot"], entry["role"], entry["ok"]) for entry in answer["started"]], [("ds", "locator", True)])
        link = botstore.links(self.db, number=number, bot_id="ds")[0]
        self.assertEqual((link["state"], link["error_code"]), ("running", None))
        self.assertEqual(botstore.item(self.db, number)["status"], "working")
        said = [row for row in botstore.journal(self.db, link["chat_id"]) if row["kind"] == "message"][-1]
        self.assertEqual(said["role"], "request")
        self.assertEqual(said["body"]["from"], "m4")
        # The first turn was never ended in this test; the retry added one of its own.
        self.assertEqual(len(botstore.turns(self.db, statuses=("queued", "running"), chat_id=link["chat_id"])), 2)
        # Nothing is failed any more, so there is nothing left to start again.
        self.assertFalse(botflow.retry(self.config, number)["ok"])

    def test_retry_says_no_when_nothing_failed_or_the_item_is_closed(self):
        number = start_item(self.config)
        self.dispatch(number)
        self.assertFalse(botflow.retry(self.config, number)["ok"])
        self.finish(number, {"qwen": "failed", "ds": "failed", "glm": "failed"})
        botstore.set_status(self.db, number, "canceled", {"kind": "owner"}, "不需要了")
        self.assertFalse(botflow.retry(self.config, number)["ok"])
        self.assertEqual(botstore.links(self.db, number=number, bot_id="qwen")[0]["state"], "failed")

    def test_off_records_the_drafts_and_closes_the_item(self):
        number = start_item(self.config)
        self.config["bot_push"] = "off"
        verdict = {"decision": "采信", "summary": "结论", "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        self.assertEqual(botflow.decide_push(self.config, number, verdict)["status"], "skipped")
        self.assertEqual(botstore.item(self.db, number)["status"], "done")
        self.assertEqual([push["status"] for push in botstore.pushes(self.db, number)], ["skipped", "skipped"])

    def test_auto_without_a_group_robot_waits_like_ask(self):
        number = start_item(self.config)
        self.config["bot_push"] = "auto"
        verdict = {"decision": "采信", "summary": "结论", "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        self.assertEqual(botflow.decide_push(self.config, number, verdict)["status"], "ask")
        self.assertEqual(botstore.asks(self.db, item_number=number)[0]["kind"], "push_confirm")

    def test_a_draft_that_fails_a_check_is_never_sent(self):
        number = start_item(self.config)
        drafts = {"feedback": "手机号 13800138000", "report": "order/Submit.java"}
        verdict = {"decision": "采信", "summary": "结论", "drafts": {**drafts, "errors": bottools.check_drafts(drafts)}}
        with mock.patch.object(botflow, "send_webhook", lambda *args: self.fail("不该发送")):
            self.assertEqual(botflow.decide_push(self.config, number, verdict)["status"], "blocked")
        self.assertEqual(botstore.pushes(self.db, number), [])
        self.assertEqual(botstore.item(self.db, number)["status"], "needs_you")

    def test_a_long_draft_goes_in_pieces_under_the_robot_budget(self):
        text = "\n".join("行" * 100 for _ in range(60))
        pieces = botflow._chunks(text)
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(len(piece.encode("utf-8")) <= botflow.WEBHOOK_BYTES for piece in pieces))
        self.assertEqual("\n".join(pieces), text)


class TurnTests(Case):
    def setUp(self) -> None:
        super().setUp()
        self.env = {"HLJ_BOTS_DB": str(self.db), "HLJ_REPO_ROOT": str(self.tmp / "repos")}

    def dispatch(self, number: int) -> None:
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            botflow.dispatch(self.config, number)

    def queued(self, bot_id: str) -> dict[str, Any]:
        return next(row for row in botstore.turns(self.db, statuses=("queued",)) if row["bot_id"] == bot_id)

    def test_a_locator_turn_hands_in_its_report(self):
        number = start_item(self.config)
        turn = locator_turn(self.config, number)
        claimed = botstore.claim_turn(self.db, turn["id"], 4242)
        model = FakeModel(
            tool_call("submit_report", root_cause="超时未重试", summary="下单接口超时", location="order/Submit.java:2"),
            {"role": "assistant", "content": "报告交了。"},
        )
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, claimed)
        self.assertEqual(botstore.turn(self.db, turn["id"])["status"], "done")
        rows = botstore.journal(self.db, botstore.item_chat_id("qwen", number))
        step = next(row for row in rows if row["kind"] == "tool_call")
        self.assertEqual((step["body"]["name"], step["body"]["state"]), ("submit_report", "completed"))
        self.assertEqual(rows[-1]["body"]["text"], "报告交了。")
        link = botstore.links(self.db, number=number, bot_id="qwen")[0]
        self.assertEqual((link["state"], link["report"]["root_cause"]), ("done", "超时未重试"))
        self.assertIn("门店下不了单", model.calls[0]["system"])
        self.assertIn("submit_report", model.calls[0]["tools"])

    def test_a_turn_that_hands_in_nothing_leaves_a_record(self):
        number = start_item(self.config)
        self.dispatch(number)
        turn = self.queued("qwen")
        claimed = botstore.claim_turn(self.db, turn["id"], 4242)
        with mock.patch.object(botmodel, "complete", FakeModel({"role": "assistant", "content": "我先看看。"})):
            botrun.run_turn(self.config, claimed)
        link = botstore.links(self.db, number=number, bot_id="qwen")[0]
        self.assertEqual((link["state"], link["error_code"]), ("failed", "BOT_NO_REPORT"))
        item = botstore.item(self.db, number)
        self.assertEqual(item["status"], "needs_you")
        self.assertIn("Qwen", str(item["wait_event"]))

    def test_a_model_failure_fails_the_turn_and_tells_the_item(self):
        number = start_item(self.config)
        self.dispatch(number)
        turn = self.queued("ds")
        model = FakeModel(botmodel.ModelError("MODEL_NO_QUOTA", "额度不足"))
        with mock.patch.object(botmodel, "complete", model), mock.patch.dict(os.environ, self.env):
            self.assertEqual(botrun.main(["--turn", turn["id"], "--home", str(self.config["home"])]), 0)
        row = botstore.turn(self.db, turn["id"])
        self.assertEqual((row["status"], row["error_code"]), ("failed", "MODEL_NO_QUOTA"))
        link = botstore.links(self.db, number=number, bot_id="ds")[0]
        self.assertEqual((link["state"], link["error_code"]), ("failed", "MODEL_NO_QUOTA"))
        item = botstore.item(self.db, number)
        self.assertEqual(item["status"], "needs_you")
        self.assertIn("MODEL_NO_QUOTA", str(item["wait_event"]))

    def test_a_turn_stopped_before_it_started_does_nothing(self):
        number = start_item(self.config)
        turn = locator_turn(self.config, number)
        botstore.request_stop(self.db, turn["id"])
        model = FakeModel()
        with mock.patch.object(botmodel, "complete", model), mock.patch.dict(os.environ, self.env):
            self.assertEqual(botrun.main(["--turn", turn["id"], "--home", str(self.config["home"])]), 0)
        self.assertEqual(model.calls, [])
        self.assertEqual(botstore.turn(self.db, turn["id"])["status"], "interrupted")

    def test_the_judge_reads_three_reports_and_its_push_card_can_be_answered(self):
        number = start_item(self.config)
        self.dispatch(number)
        for bot_id in catalog.LOCATORS:
            row = next(r for r in botstore.links(self.db, number=number, bot_id=bot_id) if r["role"] == "locator")
            botstore.set_link(self.db, number, bot_id, "locator", row["chat_id"], "done", {"root_cause": "超时", "summary": "下单超时"})
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            botflow.converge(self.config, number)
        turn = self.queued(catalog.JUDGE)
        claimed = botstore.claim_turn(self.db, turn["id"], 4242)
        model = FakeModel(
            tool_call("submit_verdict", decision="采信 Qwen", chosen=["qwen"], summary="下单接口超时未重试",
                      reasoning="日志里有超时", confidence=0.9,
                      feedback="已经定位到原因，正在处理。", report="order/Submit.java 超时后没有重试"),
            {"role": "assistant", "content": "裁定完成。"},
        )
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, claimed)
        self.assertIn("Qwen 的报告", model.calls[0]["system"])
        self.assertEqual(botstore.events(self.db, number, kinds=["verdict"])[0]["data"]["decision"], "采信 Qwen")
        item = botstore.item(self.db, number)
        self.assertEqual(item["status"], "needs_you")
        self.assertEqual(item["context"]["drafts"]["errors"], [])
        ask = botstore.asks(self.db, item_number=number)[0]
        self.assertEqual(ask["kind"], "push_confirm")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/one", "HLJ_DEEP_WEBHOOK_URL": "https://example.invalid/two"}
        sent: list[str] = []
        with mock.patch.object(botflow, "send_webhook", lambda url, content: (sent.append(content), (True, "已发送"))[1]):
            answered = bothost.answer(self.config, ask["id"], 0)
        self.assertTrue(answered["ok"])
        self.assertEqual(len(sent), 2)
        self.assertEqual(botstore.item(self.db, number)["status"], "done")
        self.assertEqual([push["status"] for push in botstore.pushes(self.db, number)], ["sent", "sent"])

    def test_the_owner_may_drop_both_drafts(self):
        number = start_item(self.config)
        verdict = {"decision": "采信", "summary": "结论", "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        ask_id = botflow.decide_push(self.config, number, verdict)["ask"]
        with mock.patch.object(botflow, "send_webhook", lambda *args: self.fail("不该发送")):
            answered = botflow.answer_push(self.config, ask_id, 1)
        self.assertEqual(answered["status"], "skipped")
        self.assertEqual(botstore.item(self.db, number)["status"], "done")
        self.assertEqual([push["status"] for push in botstore.pushes(self.db, number)], ["skipped", "skipped"])


class BudgetTests(Case):
    """A turn is bounded by its clock, and running out means writing the work down, not being cut off."""

    def claimed(self, number: int, bot_id: str = "qwen") -> dict[str, Any]:
        turn = locator_turn(self.config, number, bot_id)
        return botstore.claim_turn(self.db, turn["id"], 4242)

    def test_the_bot_is_told_what_it_may_spend(self):
        number = start_item(self.config)
        model = FakeModel(tool_call("submit_report", root_cause="超时未重试", summary="下单接口超时"))
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, self.claimed(number))
        self.assertIn("时间预算", model.calls[0]["system"])
        self.assertIn("submit_report", model.calls[0]["system"])

    def test_passing_the_soft_limit_only_warns(self):
        self.config["bot_soft_steps"], self.config["bot_max_steps"] = 2, 20
        number = start_item(self.config)
        model = FakeModel(
            tool_call("code_search", query="order"),
            tool_call("code_search", query="submit"),
            tool_call("code_search", query="timeout"),
            tool_call("submit_report", root_cause="超时未重试", summary="下单接口超时"),
            {"role": "assistant", "content": "报告交了。"},
        )
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, self.claimed(number))
        link = botstore.links(self.db, number=number, bot_id="qwen")[0]
        self.assertEqual((link["state"], link["report"]["root_cause"]), ("done", "超时未重试"))
        self.assertEqual(len(model.calls), 5)
        self.assertTrue(any("你已经用了" in str(row.get("content") or "") for row in model.calls[2]["messages"]))

    def test_the_step_ceiling_wraps_the_turn_up(self):
        self.config["bot_max_steps"] = 2
        number = start_item(self.config)
        model = FakeModel(
            tool_call("code_search", query="order"),
            tool_call("code_search", query="submit"),
            tool_call("submit_report", root_cause="超时未重试", summary="下单接口超时"),
            {"role": "assistant", "content": "报告交了。"},
        )
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, self.claimed(number))
        # The third call is the wrap-up: nothing but the tool that hands the work in, and it is named.
        self.assertEqual(model.calls[2]["tools"], ["submit_report"])
        self.assertEqual(model.calls[2]["force"], "submit_report")
        link = botstore.links(self.db, number=number, bot_id="qwen")[0]
        self.assertEqual((link["state"], link["report"]["root_cause"]), ("done", "超时未重试"))

    def test_the_clock_wraps_the_turn_up(self):
        self.config["bot_timeout"], self.config["bot_wrap_seconds"] = 30, 30
        number = start_item(self.config)
        model = FakeModel(
            tool_call("submit_report", root_cause="证据不足", summary="还没查完"),
            {"role": "assistant", "content": "交了。"},
        )
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, self.claimed(number))
        self.assertEqual(model.calls[0]["tools"], ["submit_report"])
        self.assertEqual(model.calls[0]["force"], "submit_report")
        link = botstore.links(self.db, number=number, bot_id="qwen")[0]
        self.assertEqual(link["state"], "done")

    def test_a_wrap_up_that_hands_in_nothing_still_fails_the_link(self):
        self.config["bot_max_steps"] = 1
        number = start_item(self.config)
        model = FakeModel(tool_call("code_search", query="order"), {"role": "assistant", "content": "还没查完。"})
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, self.claimed(number))
        link = botstore.links(self.db, number=number, bot_id="qwen")[0]
        self.assertEqual((link["state"], link["error_code"]), ("failed", "BOT_NO_REPORT"))

    def test_a_judge_wraps_up_with_its_verdict(self):
        number = start_item(self.config)
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            botflow.dispatch(self.config, number)
        for bot_id in catalog.LOCATORS:
            row = next(r for r in botstore.links(self.db, number=number, bot_id=bot_id) if r["role"] == "locator")
            botstore.set_link(self.db, number, bot_id, "locator", row["chat_id"], "done", {"root_cause": "超时", "summary": "下单超时"})
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            botflow.converge(self.config, number)
        turn = next(row for row in botstore.turns(self.db, statuses=("queued",)) if row["bot_id"] == catalog.JUDGE)
        claimed = botstore.claim_turn(self.db, turn["id"], 4242)
        self.config["bot_timeout"], self.config["bot_wrap_seconds"] = 30, 30
        model = FakeModel(
            tool_call("submit_verdict", decision="采信 Qwen", chosen=["qwen"], summary="下单接口超时",
                      reasoning="日志里有超时", confidence=0.9, feedback="已经定位到原因。", report="order/Submit.java 超时后没有重试"),
            {"role": "assistant", "content": "裁定完成。"},
        )
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, claimed)
        self.assertEqual(model.calls[0]["tools"], ["submit_verdict"])
        self.assertEqual(model.calls[0]["force"], "submit_verdict")
        self.assertEqual(botstore.events(self.db, number, kinds=["verdict"])[0]["data"]["decision"], "采信 Qwen")


class EndedTurnTests(Case):
    """A turn that ends without a report must not leave its item waiting for a bot that is gone."""

    def dispatch(self, number: int) -> list[dict[str, Any]]:
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            return botflow.dispatch(self.config, number)

    def link(self, number: int, bot_id: str) -> dict[str, Any]:
        return next(row for row in botstore.links(self.db, number=number, bot_id=bot_id) if row["role"] == "locator")

    def test_a_process_that_is_gone_fails_its_link_and_stops_the_item(self):
        number = start_item(self.config)
        started = self.dispatch(number)
        bot_id, turn_id = started[0]["bot"], started[0]["turn"]
        botstore.claim_turn(self.db, turn_id, 4242)
        with mock.patch.object(bothost.launcher, "alive", lambda pid: False):
            ended = bothost.reap(self.config)
        self.assertEqual([row["id"] for row in ended], [turn_id])
        link = self.link(number, bot_id)
        self.assertEqual((link["state"], link["error_code"]), ("failed", "BOT_CRASHED"))
        item = botstore.item(self.db, number)
        self.assertEqual(item["status"], "needs_you")
        self.assertIn("BOT_CRASHED", str(item["wait_event"]))

    def test_a_turn_the_owner_stops_fails_its_link(self):
        number = start_item(self.config)
        started = self.dispatch(number)
        bot_id, turn_id = started[0]["bot"], started[0]["turn"]
        botstore.claim_turn(self.db, turn_id, 4242)
        with mock.patch.object(bothost.launcher, "alive", lambda pid: False):
            stopped = bothost.stop(self.config, turn_id)
        self.assertEqual((stopped["ok"], stopped["status"]), (True, "interrupted"))
        link = self.link(number, bot_id)
        self.assertEqual((link["state"], link["error_code"]), ("failed", "BOT_STOPPED"))

    def test_a_link_that_already_ended_is_left_alone(self):
        number = start_item(self.config)
        started = self.dispatch(number)
        bot_id, turn_id = started[0]["bot"], started[0]["turn"]
        chat_id = self.link(number, bot_id)["chat_id"]
        botstore.set_link(self.db, number, bot_id, "locator", chat_id, "done", {"root_cause": "超时", "summary": "下单超时"})
        botstore.claim_turn(self.db, turn_id, 4242)
        with mock.patch.object(bothost.launcher, "alive", lambda pid: False):
            bothost.reap(self.config)
        link = self.link(number, bot_id)
        self.assertEqual((link["state"], link["error_code"]), ("done", None))

    def test_a_link_with_no_turn_behind_it_is_failed(self):
        number = start_item(self.config)
        for row in self.dispatch(number):
            botstore.finish_turn(self.db, row["turn"], "interrupted", error_code="BOT_CRASHED")
        with mock.patch.object(bothost, "_age", lambda stamp: 9999.0):
            bothost.reap(self.config)
        self.assertEqual({row["state"] for row in botstore.links(self.db, number=number)}, {"failed"})
        self.assertEqual(botstore.item(self.db, number)["status"], "needs_you")

    def test_a_link_whose_turn_is_at_work_is_left_alone(self):
        number = start_item(self.config)
        started = self.dispatch(number)
        for row in started:
            botstore.claim_turn(self.db, row["turn"], 4242)
        with mock.patch.object(bothost, "_age", lambda stamp: 9999.0), mock.patch.object(bothost.launcher, "alive", lambda pid: True):
            bothost.reap(self.config)
        self.assertEqual({row["state"] for row in botstore.links(self.db, number=number)}, {"running"})

    def test_a_record_shorter_than_the_question_says_so(self):
        self.assertEqual(bottools._cut("问题" * 150, 200), "问题" * 99 + "问题"[:1] + "…")
        self.assertEqual(bottools._cut("短问题", 200), "短问题")


class ScreenshotTests(Case):
    """The pictures the owner sent reach the bot that localizes the matter as pictures, not as file names."""

    def setUp(self) -> None:
        super().setUp()
        self.upload = Path(self.config["data_dir"]) / "attachments" / "abcdef123456"
        self.upload.mkdir(parents=True, exist_ok=True)
        self.picture = self.upload / "shot.png"
        self.picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)

    def say_with_picture(self) -> str:
        chat_id = botstore.home_chat_id("m4")
        botstore.append(self.db, chat_id, "message", "owner", {
            "text": "门店下不了单",
            "attachments": [{"path": str(self.picture), "url": "/api/files/uploads/abcdef123456/shot.png"}],
        })
        return chat_id

    def item_with_picture(self) -> dict[str, Any]:
        number = start_item(self.config)
        botstore.set_item(self.db, number, context={"screenshot_paths": [str(self.picture)]})
        return botstore.item(self.db, number)

    def pictures_in(self, role: str, item: dict[str, Any]) -> list[Any]:
        messages = botrun.build_messages(self.config, team(self.config)["qwen"], role, "chat", item, team(self.config))
        return [part for message in messages if isinstance(message.get("content"), list) for part in message["content"]]

    def test_an_item_keeps_the_pictures_of_the_message_it_was_made_from(self):
        chat_id = self.say_with_picture()
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            made = self.box("m4", "intake", chat_id=chat_id).call("make_item", {"title": "门店下不了单", "description": "点提交没反应"})
        context = botstore.item(self.db, made["item"])["context"]
        self.assertEqual(context["screenshots"], ["/api/files/uploads/abcdef123456/shot.png"])
        self.assertEqual(context["screenshot_paths"], [str(self.picture)])

    def test_a_locator_is_shown_the_picture_itself(self):
        parts = self.pictures_in("locator", self.item_with_picture())
        self.assertEqual([part["type"] for part in parts], ["text", "image_url"])
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_the_judge_is_not_shown_them(self):
        self.assertEqual(self.pictures_in("judge", self.item_with_picture()), [])

    def test_a_picture_outside_the_upload_directory_is_not_sent(self):
        outside = self.tmp / "elsewhere.png"
        outside.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        number = start_item(self.config)
        botstore.set_item(self.db, number, context={"screenshot_paths": [str(outside)]})
        self.assertEqual(self.pictures_in("locator", botstore.item(self.db, number)), [])

    def test_the_pictures_can_be_turned_off(self):
        self.config["values"] = {**self.config["values"], "HLJ_BOT_IMAGES": "off"}
        self.assertEqual(self.pictures_in("locator", self.item_with_picture()), [])


class LogWindowTests(Case):
    """A matter that happened days ago is looked for in its own hours, not in the last half hour."""

    def sent(self, **args: Any) -> list[str]:
        seen: list[list[str]] = []
        with mock.patch.object(bottools, "run_script", lambda script, argv, config, timeout=120: (seen.append(argv), {"ok": True, "text": "[]"})[1]):
            result = self.box("qwen", "locator").call("sls_logs", {"service": "hplus", "keyword": "error", **args})
        self.assertTrue(result["ok"])
        return seen[0]

    def test_the_window_of_the_matter_is_asked_for(self):
        argv = self.sent(**{"from": "2026-11-26 09:00:00", "to": "2026-11-26 12:00:00"})
        self.assertIn("--from", argv)
        self.assertEqual(argv[argv.index("--from") + 1], "2026-11-26 09:00:00")
        self.assertEqual(argv[argv.index("--to") + 1], "2026-11-26 12:00:00")
        self.assertNotIn("--minutes", argv)

    def test_without_a_window_it_is_still_minutes_back(self):
        argv = self.sent(minutes=120)
        self.assertIn("--minutes", argv)
        self.assertNotIn("--from", argv)

    def test_half_a_window_is_refused(self):
        result = self.box("qwen", "locator").call("sls_logs", {"service": "hplus", "keyword": "error", "from": "2026-11-26 09:00:00"})
        self.assertFalse(result["ok"])
        self.assertIn("成对", result["error"])

    def test_the_step_shows_the_window_it_looked_at(self):
        label = bottools.step_label("sls_logs", {"service": "hplus", "keyword": "error", "from": "2026-11-26 09:00:00", "to": "2026-11-26 12:00:00"})
        self.assertIn("2026-11-26 09:00:00 ~ 2026-11-26 12:00:00", label)


class TraceTests(Case):
    """A turn leaves the whole of what it did behind only when it is asked to."""

    def run_one_turn(self) -> dict[str, Any]:
        number = start_item(self.config)
        turn = locator_turn(self.config, number)
        claimed = botstore.claim_turn(self.db, turn["id"], 4242)
        model = FakeModel(
            tool_call("sls_logs", service="order", keyword="超时"),
            tool_call("submit_report", root_cause="下单接口超时", summary="超时", evidence=["日志"]),
            {"role": "assistant", "content": "交完了。"},
        )
        with mock.patch.object(botmodel, "complete", model), \
                mock.patch.object(bottools, "run_script", lambda *args, **kwargs: {"ok": True, "text": "日志 3 条", "detail": "prod · order"}):
            botrun.run_turn(self.config, claimed)
        return claimed

    def trace_of(self, turn: dict[str, Any]) -> list[dict[str, Any]]:
        path = Path(self.config["data_dir"]) / "logs" / f"trace-{turn['id'][:12]}.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_nothing_is_written_by_default(self):
        self.assertEqual(self.trace_of(self.run_one_turn()), [])

    def test_what_was_asked_and_what_came_back_is_kept_when_asked_for(self):
        self.config["values"] = {**self.config["values"], "HLJ_BOT_TRACE": "1"}
        rows = self.trace_of(self.run_one_turn())
        self.assertEqual([row["name"] for row in rows], ["sls_logs", "submit_report"])
        self.assertEqual(rows[0]["args"], {"service": "order", "keyword": "超时"})
        self.assertEqual(rows[0]["bot"], "qwen")


class CodeIndexTests(Case):
    """A search answers from an index of the snapshot, and the answer is the one reading every file gives."""

    def setUp(self) -> None:
        super().setUp()
        self.root = Path(self.config["repository_root"])
        (self.root / "order").mkdir(parents=True)
        (self.root / "order" / "Submit.java").write_text("class Submit {\n  void pay() { pay(); }\n  void Pay() {}\n}\n", encoding="utf-8")
        (self.root / "order" / "Note.md").write_text("订单支付失败\npay 两次\n", encoding="utf-8")
        (self.root / "crm").mkdir()
        (self.root / "crm" / "Lead.kt").write_text("val lead = 1\n// 客资 pay\n", encoding="utf-8")
        self.forget_indexes()

    def tearDown(self) -> None:
        self.forget_indexes()

    def forget_indexes(self) -> None:
        for entry in bottools._INDEXES.values():
            entry[0].close()
            entry[3].close()
        bottools._INDEXES.clear()

    def both_ways(self, query: str) -> tuple[Any, Any]:
        index = bottools._code_index(self.root, self.config["data_dir"])
        self.assertIsNotNone(index)
        return bottools._scan_search(self.root, query, 40), bottools._index_search(self.root, index, query, 40)

    def test_the_index_gives_what_reading_every_file_gives(self):
        for query in ("pay", "PAY", "客资", "Submit", "没有这个词", "lead", "pay()"):
            scanned, indexed = self.both_ways(query)
            self.assertEqual(scanned, indexed, query)

    def test_a_search_writes_an_index_and_answers_from_it(self):
        found = self.box("qwen", "locator").call("code_search", {"query": "pay"})
        self.assertTrue(found["ok"])
        self.assertEqual([(hit["path"], hit["line"]) for hit in found["hits"]],
                         [("crm/Lead.kt", 2), ("order/Note.md", 2), ("order/Submit.java", 2), ("order/Submit.java", 3)])
        self.assertEqual(found["hits"][2]["text"], "void pay() { pay(); }")
        self.assertEqual(len(list((Path(self.config["data_dir"]) / bottools.INDEX_DIR).glob("*.bin"))), 1)

    def test_a_snapshot_that_changed_is_indexed_again(self):
        box = self.box("qwen", "locator")
        self.assertEqual(box.call("code_search", {"query": "refund"})["hits"], [])
        (self.root / "order" / "Refund.java").write_text("class Refund { void refund() {} }\n", encoding="utf-8")
        with mock.patch.object(bottools, "INDEX_RECHECK_SECONDS", 0):
            found = box.call("code_search", {"query": "refund"})
        self.assertEqual([hit["path"] for hit in found["hits"]], ["order/Refund.java"])

    def test_several_words_are_turned_down_and_one_word_is_not(self):
        box = self.box("qwen", "locator")
        for query in ("停止跟进 审批", "stopFollow+transfer"):
            answer = box.call("code_search", {"query": query})
            self.assertFalse(answer["ok"])
            self.assertIn("一次只搜一个词", answer["error"])
        for query in ("+86", "C++", "pay"):
            self.assertTrue(box.call("code_search", {"query": query})["ok"], query)

    def test_a_machine_that_cannot_keep_an_index_still_searches(self):
        blocked = self.tmp / "blocked"
        blocked.write_text("not a directory", encoding="utf-8")
        self.config["data_dir"] = blocked
        found = self.box("qwen", "locator").call("code_search", {"query": "pay"})
        self.assertTrue(found["ok"])
        self.assertEqual(len(found["hits"]), 4)

class AliveTests(unittest.TestCase):
    def test_asking_whether_a_process_is_alive_leaves_it_running(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            self.assertTrue(bothost.launcher.alive(child.pid))
            self.assertIsNone(child.poll())
        finally:
            child.kill()
            child.wait()


if __name__ == "__main__":
    unittest.main()
