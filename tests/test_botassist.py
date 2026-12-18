#!/usr/bin/env python3
"""The assistant asks, acts through the panel's own doors, and reports what it did."""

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

import botassist  # noqa: E402
import botgraph  # noqa: E402
import botmodel  # noqa: E402
from bots import catalog  # noqa: E402


def home_config() -> dict[str, Any]:
    """A home of the test's own: the flow and the assistant's choice live under one data_dir."""
    tmp = tempfile.TemporaryDirectory(prefix="hlj-assist-")
    root = Path(tmp.name).resolve()
    config = {
        "data_dir": root / "hlj-team",
        "bots_root": root / "hlj-team" / "bots",
        "triage_providers": {
            "zhipu": {"base_url": "https://zhipu.example/v4", "auth_env": "ZHIPU_API_KEY"},
            "dashscope": {"base_url": "https://dashscope.example/v1", "auth_env": "DASHSCOPE_API_KEY"},
        },
        "values": {"ZHIPU_API_KEY": "k-unit"},
    }
    config["data_dir"].mkdir(parents=True)
    config["bots_root"].mkdir(parents=True)
    config["_tmp"] = tmp
    return config


def free(config: dict[str, Any]) -> None:
    config["_tmp"].cleanup()


def answer(content: str = "", calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        value["tool_calls"] = calls
    return value


def call(name: str, args: dict[str, Any], identifier: str = "c1") -> dict[str, Any]:
    return {"id": identifier, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


# The doors validate what is handed through them, as the panel's own routes do: a model id must be
# one, and a secret only goes under a name the panel reads.
OPS: botassist.Ops = {
    "overview": lambda: {"bots": [], "edges": [], "outlets": [], "providers": [], "items": []},
    "make_bot": lambda payload: (
        {"ok": True, "id": "glm-5-4"} if catalog.MODEL_NAME.fullmatch(str(payload.get("model") or "")) else {"ok": False, "error": "模型 ID 只能用字母、数字和 . - _ : @"},
        200,
    ),
    "save_settings": lambda bot_id, payload: ({"ok": True}, 200),
    "save_soul": lambda bot_id, payload: (
        {"ok": True} if not str(payload.get("soul") or "").strip() or str(payload["soul"]).lstrip().startswith("#") else {"ok": False, "error": "要用 Markdown 写，第一行起个标题。"},
        200,
    ),
    "save_secret": lambda name, value: (
        {"ok": True, "name": name} if str(name) in ("ZHIPU_API_KEY", "DASHSCOPE_API_KEY", "GITLAB_TOKEN", "HLJ_FEEDBACK_WEBHOOK_URL") else {"ok": False, "error": "这个变量名不属于面板要用的密钥或地址。"},
        200,
    ),
    "try_key": lambda provider, value: ({"ok": True, "message": "这把密钥能通。"}, 200),
    "list_items": lambda status: ({"ok": True, "items": [{"number": 1, "title": "t", "status": "working"}]}, 200),
    "monitor_list": lambda: ({"ok": True, "groups": ["新云犀-使用反馈群"]}, 200),
    "monitor_change": lambda action, group: (
        {"ok": True, "groups": ["新云犀-使用反馈群", group]} if action == "add" and group else
        {"ok": True, "groups": [entry for entry in ["新云犀-使用反馈群"] if entry != group]} if action == "remove" and group else
        {"ok": False, "error": "要说出群的名字。"},
        200,
    ),
}


class SettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = home_config()
        self.addCleanup(free, self.config)

    def test_it_ships_with_a_choice_that_the_home_may_change(self) -> None:
        chosen = botassist.settings(self.config)
        self.assertEqual(chosen["provider"], "zhipu")
        self.assertEqual(chosen["model"], "glm-5.3-flash")
        answer_, status = botassist.save_settings_file(self.config, {"provider": "dashscope", "model": "qwen3.8-flash"})
        self.assertTrue(answer_["ok"])
        self.assertEqual(answer_["model"], "qwen3.8-flash")
        self.assertEqual(botassist.settings(self.config)["model"], "qwen3.8-flash")

    def test_an_unknown_provider_or_model_is_refused(self) -> None:
        self.assertFalse(botassist.save_settings_file(self.config, {"provider": "elsewhere", "model": "m"})[0]["ok"])
        self.assertFalse(botassist.save_settings_file(self.config, {"provider": "zhipu", "model": "bad model!"})[0]["ok"])


class FlowToolsTest(unittest.TestCase):
    """The flow edits go through the one validator the page uses, so nothing uphill can be drawn."""

    def setUp(self) -> None:
        self.config = home_config()
        self.addCleanup(free, self.config)
        self.actions: list[str] = []

    def nodes(self) -> set[str]:
        return {str(node.get("id")) for node in botgraph.load(self.config)["nodes"]}

    def edges(self) -> set[tuple[str, str]]:
        return {(str(edge["from"]), str(edge["to"])) for edge in botgraph.load(self.config)["edges"]}

    def test_another_group_robot_joins_the_flow(self) -> None:
        out = botassist._tool_call("add_outlet", {"way": "webhook"}, self.config, OPS, self.actions)
        self.assertTrue(out["ok"], out)
        self.assertIn(out["id"], self.nodes())
        self.assertEqual(out["id"], "webhook")
        self.assertTrue(any(a.startswith("加了出口") for a in self.actions))
        # A second one takes the next number, as the page's own dialog does.
        second = botassist._tool_call("add_outlet", {"way": "webhook"}, self.config, OPS, self.actions)
        self.assertEqual(second["id"], "webhook-2")

    def test_adding_an_outlet_of_an_unknown_way_is_refused(self) -> None:
        out = botassist._tool_call("add_outlet", {"way": "email"}, self.config, OPS, self.actions)
        self.assertFalse(out["ok"])
        self.assertEqual(self.nodes(), {str(node.get("id")) for node in botgraph.default()["nodes"]})

    def test_a_line_is_drawn_only_between_nodes_that_exist_and_downhill(self) -> None:
        out = botassist._tool_call("connect", {"from": "glm54", "to": "nowhere"}, self.config, OPS, self.actions)
        self.assertFalse(out["ok"])
        out = botassist._tool_call("connect", {"from": "glm54", "to": "outwebhook"}, self.config, OPS, self.actions)
        self.assertTrue(out["ok"], out)
        self.assertIn(("glm54", "outwebhook"), self.edges())
        out = botassist._tool_call("connect", {"from": "glm54", "to": "outwebhook"}, self.config, OPS, self.actions)
        self.assertTrue(out["ok"], out)
        self.assertEqual(sum(1 for edge in self.edges() if edge == ("glm54", "outwebhook")), 1)
        out = botassist._tool_call("disconnect", {"from": "glm54", "to": "outwebhook"}, self.config, OPS, self.actions)
        self.assertTrue(out["ok"], out)
        self.assertNotIn(("glm54", "outwebhook"), self.edges())

    def test_a_node_leaves_and_its_lines_go_with_it(self) -> None:
        botassist._tool_call("connect", {"from": "glm54", "to": "outwebhook"}, self.config, OPS, self.actions)
        out = botassist._tool_call("remove_node", {"node_id": "outwebhook"}, self.config, OPS, self.actions)
        self.assertTrue(out["ok"], out)
        self.assertNotIn("outwebhook", self.nodes())
        self.assertNotIn(("glm54", "outwebhook"), self.edges())
        out = botassist._tool_call("remove_node", {"node_id": "outwebhook"}, self.config, OPS, self.actions)
        self.assertFalse(out["ok"])

    def test_an_outlet_may_take_kinds_of_its_own(self) -> None:
        out = botassist._tool_call("add_outlet", {"way": "webhook", "types": ["debug", "nope"]}, self.config, OPS, self.actions)
        self.assertFalse(out["ok"])
        out = botassist._tool_call("add_outlet", {"way": "spec", "types": ["requirement", "consultation"]}, self.config, OPS, self.actions)
        self.assertTrue(out["ok"], out)
        node = next(node for node in botgraph.load(self.config)["nodes"] if str(node.get("id")) == "spec")
        self.assertEqual(sorted(node.get("types") or []), ["consultation", "requirement"])


class RunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = home_config()
        self.addCleanup(free, self.config)
        self.actions: list[str] = []

    def ops(self, **extra: Any) -> botassist.Ops:
        return {**OPS, **extra}

    def test_a_plain_answer_comes_back_with_no_deeds(self) -> None:
        with mock.patch.object(botmodel, "complete", return_value=answer("想建个什么样的？")):
            out, status = botassist.run(self.config, "帮我建个 bot", [], self.ops())
        self.assertEqual(status, 200)
        self.assertEqual(out["reply"], "想建个什么样的？")
        self.assertEqual(out["actions"], [])

    def test_a_tool_round_is_fed_back_and_the_deed_is_named(self) -> None:
        seen: list[list[dict[str, Any]]] = []

        def gateway(_config, _bot, messages, _tools=None, **_kw: Any) -> dict[str, Any]:
            seen.append(messages)
            if len(seen) == 1:
                return answer("", [call("create_bot", {"role": "judge", "model": "glm-5.4", "provider": "zhipu"})])
            return answer("建好了，一个裁定 bot。")

        with mock.patch.object(botmodel, "complete", side_effect=gateway):
            out, status = botassist.run(self.config, "建一个裁定 bot，用 glm-5.4", [], self.ops())
        self.assertEqual(status, 200)
        self.assertEqual(out["actions"], ["建了 bot glm-5-4（裁定 · glm-5.4）"])
        self.assertIn("建好了", out["reply"])
        # The model saw the tool's answer, in the message shape every gateway accepts.
        follow_up = seen[1]
        self.assertTrue(any(message.get("role") == "tool" for message in follow_up))
        tool_message = next(message for message in follow_up if message.get("role") == "tool")
        self.assertEqual(tool_message["tool_call_id"], "c1")
        self.assertIn('"ok": true', tool_message["content"])

    def test_a_tool_that_fails_says_so_to_the_model(self) -> None:
        def gateway(_config, _bot, messages, _tools=None, **_kw: Any) -> dict[str, Any]:
            if len(messages) == 2:
                return answer("", [call("create_bot", {"role": "judge", "model": "bad model", "provider": "zhipu"})])
            return answer("模型 ID 不对，请再给一个。")

        with mock.patch.object(botmodel, "complete", side_effect=gateway):
            out, _ = botassist.run(self.config, "建个 bot", [], self.ops())
        self.assertEqual(out["actions"], [])
        self.assertIn("不对", out["reply"])

    def test_a_deed_that_failed_is_not_named_as_done(self) -> None:
        def gateway(_config, _bot, messages, _tools=None, **_kw: Any) -> dict[str, Any]:
            if len(messages) == 2:
                return answer("", [call("save_secret", {"name": "NOT_OURS", "value": "x"})])
            return answer("这个名字不能存。")

        with mock.patch.object(botmodel, "complete", side_effect=gateway):
            out, _ = botassist.run(self.config, "把 x 存起来", [], self.ops())
        self.assertEqual(out["actions"], [])

    def test_a_bot_s_own_rules_are_written_and_cleared_through_the_assistant(self) -> None:
        def gateway(_config, _bot, messages, _tools=None, **_kw: Any):
            if len(messages) == 2:
                return answer("", [call("write_soul", {"bot_id": "glm", "text": "# 只看支付域的日志"})])
            return answer("写好了。")

        with mock.patch.object(botmodel, "complete", side_effect=gateway):
            out, _ = botassist.run(self.config, "给 glm 写个守则", [], self.ops())
        self.assertEqual(out["actions"], ["写了 bot glm 自己的守则"])
        # An empty text takes the own layer away, and is named as a clearing.
        def clearer(_config, _bot, messages, _tools=None, **_kw: Any) -> dict[str, Any]:
            if len(messages) == 2:
                return answer("", [call("write_soul", {"bot_id": "glm", "text": ""})])
            return answer("清掉了。")

        with mock.patch.object(botmodel, "complete", side_effect=clearer):
            out, _ = botassist.run(self.config, "把守则清掉", [], self.ops())
        self.assertEqual(out["actions"], ["清掉了 bot glm 自己的守则"])

    def test_monitor_groups_are_listed_added_and_removed_through_the_assistant(self) -> None:
        def gateway(_config, _bot, messages, _tools=None, **_kw: Any):
            if len(messages) == 2:
                return answer("", [call("monitor_groups", {"action": "add", "group": "客户成功交流群"})])
            return answer("加上了。")

        with mock.patch.object(botmodel, "complete", side_effect=gateway):
            out, _ = botassist.run(self.config, "再监控一个群：客户成功交流群", [], self.ops())
        self.assertEqual(out["actions"], ["加了监控群「客户成功交流群」"])

        def removing(_config, _bot, messages, _tools=None, **_kw: Any):
            if len(messages) == 2:
                return answer("", [call("monitor_groups", {"action": "remove", "group": "客户成功交流群"})])
            return answer("删掉了。")

        with mock.patch.object(botmodel, "complete", side_effect=removing):
            out, _ = botassist.run(self.config, "把那个群删了", [], self.ops())
        self.assertEqual(out["actions"], ["删掉了监控群「客户成功交流群」"])
        # 没说群名就不动手。
        def unnamed(_config, _bot, messages, _tools=None, **_kw: Any):
            if len(messages) == 2:
                return answer("", [call("monitor_groups", {"action": "add", "group": ""})])
            return answer("请说出群名。")

        with mock.patch.object(botmodel, "complete", side_effect=unnamed):
            out, _ = botassist.run(self.config, "加个群", [], self.ops())
        self.assertEqual(out["actions"], [])

    def test_a_home_without_the_provider_is_told_apart_from_a_missing_key(self) -> None:
        lonely = dict(self.config)
        lonely["triage_providers"] = {}
        out, _ = botassist.run(lonely, "在吗", [], self.ops())
        self.assertFalse(out["ok"])
        self.assertIn("模型服务商", out["error"])

    def test_a_model_refusal_comes_back_in_words(self) -> None:
        with mock.patch.object(botmodel, "complete", side_effect=botmodel.ModelError("MODEL_AUTH_FAILED")):
            out, _ = botassist.run(self.config, "在吗", [], self.ops())
        self.assertFalse(out["ok"])
        self.assertIn("密钥", out["error"])

    def test_deeds_made_before_the_model_died_are_reported(self) -> None:
        def gateway(_config, _bot, messages, _tools=None, **_kw: Any) -> dict[str, Any]:
            if len(messages) == 2:
                return answer("", [call("save_secret", {"name": "ZHIPU_API_KEY", "value": "k-unit"})])
            raise botmodel.ModelError("MODEL_UPSTREAM_ERROR")

        with mock.patch.object(botmodel, "complete", side_effect=gateway):
            out, _ = botassist.run(self.config, "存一下密钥", [], self.ops())
        self.assertTrue(out["ok"])
        self.assertEqual(out["actions"], ["把密钥存进了 ZHIPU_API_KEY"])
        self.assertIn("做了一半", out["reply"])

    def test_the_history_is_capped_in_both_count_and_length(self) -> None:
        history = [{"role": "user", "text": "好" * 5000} for _ in range(30)]
        messages = botassist._messages("现在呢", history)
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(len(messages), botassist.HISTORY_MESSAGES + 2)
        self.assertTrue(all(len(message["content"]) <= botassist.HISTORY_CHARS for message in messages[1:-1]))
        self.assertEqual(messages[-1]["content"], "现在呢")


if __name__ == "__main__":
    unittest.main()
