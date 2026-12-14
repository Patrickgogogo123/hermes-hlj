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

    def __call__(self, config: Any, bot: Any, messages: Any, tools: Any = None, timeout: int = 120) -> dict[str, Any]:
        self.calls.append({
            "bot": bot["id"],
            "tools": [spec["function"]["name"] for spec in (tools or [])],
            "system": str(messages[0].get("content") or ""),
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
