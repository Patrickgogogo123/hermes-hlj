#!/usr/bin/env python3
"""The assistant asks, acts through the panel's own doors, and reports what it did."""

from __future__ import annotations

import json
import stat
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
    "item_progress": lambda query: (
        {"ok": True, "items": [{"number": 1, "title": "支付回调超时", "status": "working", "stage": "裁定"}]} if str(query).strip() else {"ok": False, "error": "要说出事项编号或关键词。"},
        200,
    ),
    "create_item": lambda text: (
        {"ok": True, "bot": "glm-5-4", "turn_id": "turn-1", "started": True} if str(text).strip() else {"ok": False, "error": "流程图上没有采集 bot。"},
        200,
    ),
    "comment": lambda number, text: (
        {"ok": True, "number": number} if isinstance(number, int) and str(text).strip() else {"ok": False, "error": "要说出事项编号和评论内容。"},
        200,
    ),
    "retry_item": lambda number: ({"ok": True, "number": number}, 200),
    "close_item": lambda number, status, reason="": (
        {"ok": True, "number": number, "status": status, "reason": reason} if status in ("canceled", "done") else {"ok": False, "error": "只能取消或标记完成。"},
        200,
    ),
    "set_type": lambda number, payload: (
        {"ok": True, "number": number, "task_type": payload.get("task_type")}
        if isinstance(payload, dict) and str(payload.get("task_type") or "") in ("debug", "consultation", "requirement")
        else {"ok": False, "error": "事项类型只有 debug、consultation、requirement。"},
        200,
    ),
    # 面板的接线在“不是提问而是推送/MR 确认、又没带 confirmed=true”时会拒绝，这里照抄这条规则。
    "answer_ask": lambda ask_id, choice, text, confirmed: (
        {"ok": False, "error": "这是对外动作：先把要发出去的内容告诉主人，等主人明确确认后再试。"}
        if ask_id == "ask-out" and confirmed is not True
        else {"ok": True, "ask_id": ask_id, "choice": choice, "text": text, "confirmed": confirmed},
        200,
    ),
    "stop_turn": lambda turn_id: ({"ok": True, "turn_id": turn_id, "stopped": True}, 200),
    "gitlab_account": lambda action, host="", token="", root="": (
        {"ok": True, "host": host or "git.hunliji.com", "has_token": True, "username": "unit-bot", "message": "令牌能通。"} if action == "verify" else
        {"ok": True, "host": host or "git.hunliji.com", "default_host": "git.hunliji.com", "has_token": True, "from_shell": False, "account": "unit-bot", "repo_root": root or "/tmp", "repos": 0, "message": "存好了。"} if action == "save" else
        {"ok": True, "host": "git.hunliji.com", "default_host": "git.hunliji.com", "has_token": False, "from_shell": False, "account": "", "repo_root": "/tmp", "repos": 0},
        200,
    ),
    "gitlab_pull_start": lambda: ({"ok": True, "started": True, "job": "pull-1"}, 200),
    "gitlab_pull_status": lambda: (
        {"ok": True, "running": False, "job": "", "total": 0, "done": 0, "current": "", "cloned": 0, "updated": 0, "current_count": 0, "skipped": 0, "failed": 0, "problems": [], "started_at": "", "ended_at": "", "error": ""},
        200,
    ),
}

# The names the main chat adds to the twelve it already had, in the order of the design's table.
NEW_TOOL_NAMES = [
    "item_progress", "create_item", "comment_item", "retry_item", "close_item", "set_item_type",
    "answer_ask", "stop_turn", "gitlab_account", "pull_repos", "pull_status",
]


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


class ToolsSchemaTest(unittest.TestCase):
    """What the model is offered: the twelve old tools, untouched, and the eleven the main chat adds."""

    def tools(self) -> dict[str, dict[str, Any]]:
        return {entry["function"]["name"]: entry["function"] for entry in botassist.TOOLS}

    def test_the_original_tools_and_the_new_ones_are_offered_once(self) -> None:
        names = [entry["function"]["name"] for entry in botassist.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(entry["type"] == "function" for entry in botassist.TOOLS))
        self.assertEqual(names[:12], [
            "panel_overview", "create_bot", "change_bot", "connect", "disconnect", "add_outlet",
            "remove_node", "monitor_groups", "write_soul", "save_secret", "try_provider_key", "list_items",
        ])
        self.assertEqual(names[12:], NEW_TOOL_NAMES)

    def test_new_tools_carry_the_arguments_and_mandatory_ones_the_design_lays_out(self) -> None:
        expected = {
            "item_progress": (["query"], ["query"]),
            "create_item": (["text"], ["text"]),
            "comment_item": (["number", "text"], ["number", "text"]),
            "retry_item": (["number"], ["number"]),
            "close_item": (["number", "status", "reason"], ["number", "status"]),
            "set_item_type": (["number", "task_type"], ["number", "task_type"]),
            "answer_ask": (["ask_id", "text", "choice", "confirmed"], ["ask_id"]),
            "stop_turn": (["turn_id"], ["turn_id"]),
            "gitlab_account": (["action", "host", "token", "root"], ["action"]),
            "pull_repos": ([], []),
            "pull_status": ([], []),
        }
        tools = self.tools()
        for name, (props, required) in expected.items():
            with self.subTest(tool=name):
                params = tools[name]["parameters"]
                self.assertEqual(params.get("required") or [], required)
                self.assertEqual(sorted((params.get("properties") or {}).keys()), sorted(props))
        self.assertEqual(tools["close_item"]["parameters"]["properties"]["status"]["enum"], ["canceled", "done"])
        self.assertEqual(tools["set_item_type"]["parameters"]["properties"]["task_type"]["enum"], ["debug", "consultation", "requirement"])
        self.assertEqual(tools["gitlab_account"]["parameters"]["properties"]["action"]["enum"], ["status", "verify", "save"])

    def test_the_prompt_is_now_the_main_chat_controller_and_the_old_rules_stay(self) -> None:
        prompt = botassist.SYSTEM
        for needle in (
            "总控", "panel_overview", "一次只问最要紧的一两条", "别替流程下结论", "别报密钥",
            "item_progress", "create_item", "推群消息、建 MR", "confirmed=true", "用中文",
        ):
            self.assertIn(needle, prompt)


class ControlToolsTest(unittest.TestCase):
    """The main chat's new doors: dispatch, arguments, tidy results, and what is said about them."""

    def setUp(self) -> None:
        self.config = home_config()
        self.addCleanup(free, self.config)
        self.actions: list[str] = []
        self.seen: list[tuple[str, tuple[Any, ...]]] = []

    def recording(self, **extra: Any) -> botassist.Ops:
        """The same doors, but each one says what it was handed; answers may be a dict or (dict, status)."""
        table: dict[str, Any] = {**OPS, **extra}
        ops: botassist.Ops = {}

        def wrap(key: str, door: Any) -> Any:
            def wrapped(*args: Any) -> Any:
                self.seen.append((key, args))
                return door(*args)
            return wrapped

        for key, door in table.items():
            ops[key] = wrap(key, door)
        return ops

    def test_each_new_tool_reaches_its_door_with_its_arguments(self) -> None:
        cases = [
            ("item_progress", {"query": "1"}, "item_progress", ("1",), None),
            ("item_progress", {"query": "支付"}, "item_progress", ("支付",), None),
            ("create_item", {"text": "支付回调偶尔超时"}, "create_item", ("支付回调偶尔超时",), "把这件事交给了采集 bot"),
            ("comment_item", {"number": 3, "text": "我这边也复现了"}, "comment", (3, "我这边也复现了"), "评论了事项 #3"),
            ("retry_item", {"number": 3}, "retry_item", (3,), "重试了事项 #3"),
            ("retry_item", {"number": "4"}, "retry_item", (4,), "重试了事项 #4"),
            ("close_item", {"number": 3, "status": "done", "reason": "已上线"}, "close_item", (3, "done", "已上线"), "标记完成了事项 #3"),
            ("close_item", {"number": 3, "status": "canceled"}, "close_item", (3, "canceled", ""), "取消了事项 #3"),
            ("set_item_type", {"number": 3, "task_type": "consultation"}, "set_type", (3, {"task_type": "consultation"}), "类型改成了 consultation"),
            ("answer_ask", {"ask_id": "ask-1", "text": "走 A 方案", "choice": 2}, "answer_ask", ("ask-1", 2, "走 A 方案", False), "回答了待答项 ask-1"),
            ("stop_turn", {"turn_id": "turn-9"}, "stop_turn", ("turn-9",), "停止了回合 turn-9"),
            ("gitlab_account", {"action": "status"}, "gitlab_account", ("status", "", "", ""), None),
            ("gitlab_account", {"action": "verify", "host": "git.example", "token": "glpat-unit-placeholder"}, "gitlab_account", ("verify", "git.example", "glpat-unit-placeholder", ""), None),
            ("gitlab_account", {"action": "save", "host": "git.example", "token": "glpat-unit-placeholder"}, "gitlab_account", ("save", "git.example", "glpat-unit-placeholder", ""), "保存了 GitLab 账号（git.example）"),
            ("gitlab_account", {"action": "save", "root": "/srv/hlj/snapshots"}, "gitlab_account", ("save", "", "", "/srv/hlj/snapshots"), "本地保存位置 /srv/hlj/snapshots"),
            ("pull_repos", {}, "gitlab_pull_start", (), "开始拉取 GitLab 仓库"),
            ("pull_status", {}, "gitlab_pull_status", (), None),
        ]
        for tool, args, key, expected_args, deed in cases:
            with self.subTest(tool=tool, args=args):
                self.seen.clear()
                self.actions.clear()
                out = botassist._tool_call(tool, args, self.config, self.recording(), self.actions)
                self.assertIsInstance(out, dict)
                self.assertTrue(out.get("ok"), out)
                self.assertEqual(self.seen, [(key, expected_args)])
                if deed:
                    self.assertTrue(any(deed in line for line in self.actions), self.actions)
                else:
                    self.assertEqual(self.actions, [])

    def test_a_door_that_answers_with_a_status_is_tidied_into_one_dict(self) -> None:
        out = botassist._tool_call("item_progress", {"query": "1"}, self.config, OPS, self.actions)
        self.assertEqual(out, {"ok": True, "items": [{"number": 1, "title": "支付回调超时", "status": "working", "stage": "裁定"}]})
        self.assertEqual(self.actions, [])
        # A door that hands back only a dict reads the same way.
        out = botassist._tool_call("gitlab_account", {"action": "status"}, self.config, OPS, self.actions)
        self.assertTrue(out["ok"])
        self.assertFalse(out["has_token"])

    def test_a_door_that_says_no_names_no_deed(self) -> None:
        ops = self.recording(create_item=lambda text: ({"ok": False, "error": "流程图上没有采集 bot。"}, 200))
        out = botassist._tool_call("create_item", {"text": "支付回调超时"}, self.config, ops, self.actions)
        self.assertEqual(out, {"ok": False, "error": "流程图上没有采集 bot。"})
        self.assertEqual(self.actions, [])

    def test_a_tool_the_panel_does_not_offer_says_so_without_raising(self) -> None:
        tools = [
            ("item_progress", {"query": "1"}), ("create_item", {"text": "t"}), ("comment_item", {"number": 1, "text": "t"}),
            ("retry_item", {"number": 1}), ("close_item", {"number": 1, "status": "done"}), ("set_item_type", {"number": 1, "task_type": "debug"}),
            ("answer_ask", {"ask_id": "ask-1", "text": "ok"}), ("stop_turn", {"turn_id": "t-1"}),
            ("gitlab_account", {"action": "status"}), ("pull_repos", {}), ("pull_status", {}),
        ]
        for tool, args in tools:
            with self.subTest(tool=tool):
                out = botassist._tool_call(tool, args, self.config, {}, self.actions)
                self.assertEqual(out, {"ok": False, "error": "面板没有提供这个能力。"})
        self.assertEqual(self.actions, [])

    def test_a_door_that_breaks_is_reported_by_type_and_no_deed_is_named(self) -> None:
        def broken(_text: str) -> Any:
            raise RuntimeError("boom")

        out = botassist._tool_call("create_item", {"text": "x"}, self.config, {"create_item": broken}, self.actions)
        self.assertFalse(out["ok"])
        self.assertIn("本机操作失败：RuntimeError", out["error"])
        self.assertEqual(self.actions, [])

    def test_answer_ask_hands_confirmation_through_as_it_was_given(self) -> None:
        ops = self.recording()
        out = botassist._tool_call("answer_ask", {"ask_id": "ask-out", "text": "要推到群里"}, self.config, ops, self.actions)
        self.assertFalse(out["ok"])
        self.assertIn("对外动作", out["error"])
        self.assertEqual(self.seen[-1], ("answer_ask", ("ask-out", None, "要推到群里", False)))
        self.assertEqual(self.actions, [])

        out = botassist._tool_call("answer_ask", {"ask_id": "ask-out", "confirmed": False}, self.config, ops, self.actions)
        self.assertFalse(out["ok"])
        self.assertEqual(self.seen[-1], ("answer_ask", ("ask-out", None, "", False)))

        out = botassist._tool_call("answer_ask", {"ask_id": "ask-out", "text": "发吧", "confirmed": True}, self.config, ops, self.actions)
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.seen[-1], ("answer_ask", ("ask-out", None, "发吧", True)))
        self.assertEqual(self.actions, ["确认了对外动作 ask-out"])

    def test_values_out_of_range_never_reach_a_door(self) -> None:
        ops = self.recording()
        bad = [
            ("close_item", {"number": 1, "status": "working"}),
            ("close_item", {"status": "done"}),
            ("set_item_type", {"number": 1, "task_type": "hotfix"}),
            ("set_item_type", {"number": 1}),
            ("gitlab_account", {"action": "delete"}),
            ("comment_item", {"number": 1, "text": "  "}),
            ("retry_item", {"number": "第一件"}),
            ("answer_ask", {"ask_id": ""}),
            ("answer_ask", {"ask_id": "ask-1", "choice": "第一个"}),
            ("stop_turn", {"turn_id": ""}),
            ("create_item", {"text": " "}),
            ("item_progress", {"query": ""}),
        ]
        for tool, args in bad:
            with self.subTest(tool=tool, args=args):
                out = botassist._tool_call(tool, args, self.config, ops, self.actions)
                self.assertFalse(out["ok"], out)
                self.assertTrue(out.get("error"))
        self.assertEqual(self.actions, [])
        self.assertEqual(self.seen, [])

    def test_a_gitlab_token_never_shows_up_in_actions_the_reply_or_the_tool_result(self) -> None:
        token = "glpat-unit-placeholder"
        handed: list[tuple[Any, ...]] = []
        seen_messages: list[list[dict[str, Any]]] = []

        def door(action: str, host: str = "", token_arg: str = "", root: str = "") -> Any:
            handed.append((action, host, token_arg, root))
            # Even a door that echoes what it was handed must not carry the token back to the model.
            return {"ok": True, "host": host, "has_token": True, "message": f"已保存 {token_arg}"}, 200

        def gateway(_config: Any, _bot: Any, messages: list[dict[str, Any]], _tools: Any = None, **_kw: Any) -> dict[str, Any]:
            seen_messages.append([dict(message) for message in messages])
            if len(seen_messages) == 1:
                return answer("", [call("gitlab_account", {"action": "save", "host": "git.example", "token": token})])
            return answer("令牌已经存进了 GITLAB_TOKEN。")

        ops = {**OPS, "gitlab_account": door}
        with mock.patch.object(botmodel, "complete", side_effect=gateway):
            out, status = botassist.run(self.config, "把 GitLab 令牌存好", [], ops)
        self.assertEqual(status, 200)
        self.assertTrue(out["ok"], out)
        self.assertEqual(handed, [("save", "git.example", token, "")])
        self.assertEqual(out["actions"], ["保存了 GitLab 账号（git.example）"])
        self.assertNotIn(token, json.dumps(out, ensure_ascii=False))
        tool_message = next(message for message in seen_messages[1] if message.get("role") == "tool")
        self.assertNotIn(token, tool_message["content"])
        self.assertIn("***", tool_message["content"])

    def test_a_token_echoed_in_a_failure_is_scrubbed_too(self) -> None:
        token = "glpat-unit-placeholder"
        ops = {"gitlab_account": lambda action, host="", token="", root="": ({"ok": False, "error": f"令牌不对：{token}"}, 200)}
        out = botassist._tool_call("gitlab_account", {"action": "verify", "token": token}, self.config, ops, self.actions)
        self.assertFalse(out["ok"])
        self.assertNotIn(token, json.dumps(out, ensure_ascii=False))
        self.assertEqual(self.actions, [])


class ServerHistoryTest(unittest.TestCase):
    """The talk kept under the home, so every browser that opens the panel sees the same one."""

    def setUp(self) -> None:
        self.config = home_config()
        self.addCleanup(free, self.config)

    def path(self) -> Path:
        return botassist.chat_path(self.config)

    def test_history_is_empty_before_anything_is_said(self) -> None:
        self.assertEqual(botassist.history(self.config), [])
        self.assertFalse(self.path().exists())

    def test_lines_are_appended_and_read_back_oldest_first(self) -> None:
        botassist.append(self.config, "user", "建一个裁定 bot")
        botassist.append(self.config, "assistant", "建好了。", ["建了 bot glm-5-4"], False)
        botassist.append(self.config, "assistant", "模型没有答上来", None, True)
        self.assertEqual(botassist.history(self.config), [
            {"role": "user", "text": "建一个裁定 bot"},
            {"role": "assistant", "text": "建好了。", "actions": ["建了 bot glm-5-4"]},
            {"role": "assistant", "text": "模型没有答上来", "err": True},
        ])
        self.assertEqual(stat.S_IMODE(self.path().stat().st_mode), 0o600)

    def test_only_the_last_sixty_lines_are_kept(self) -> None:
        for index in range(70):
            botassist.append(self.config, "user", f"第 {index} 句")
        kept = botassist.history(self.config)
        self.assertEqual(len(kept), botassist.CHAT_KEEP)
        self.assertEqual(kept[0]["text"], "第 10 句")
        self.assertEqual(kept[-1]["text"], "第 69 句")
        on_disk = json.loads(self.path().read_text(encoding="utf-8"))["messages"]
        self.assertEqual(len(on_disk), 60)
        self.assertEqual(stat.S_IMODE(self.path().stat().st_mode), 0o600)

    def test_a_line_without_words_is_not_kept(self) -> None:
        botassist.append(self.config, "user", "   ")
        botassist.append(self.config, "assistant", "")
        self.assertEqual(botassist.history(self.config), [])
        self.assertFalse(self.path().exists())

    def test_clearing_forgets_the_talk(self) -> None:
        botassist.append(self.config, "user", "在吗")
        self.assertTrue(self.path().exists())
        self.assertTrue(botassist.clear_history(self.config))
        self.assertEqual(botassist.history(self.config), [])
        self.assertFalse(self.path().exists())
        self.assertFalse(botassist.clear_history(self.config))

    def test_an_unreadable_file_reads_as_no_talk(self) -> None:
        self.path().write_text("{not json", encoding="utf-8")
        self.assertEqual(botassist.history(self.config), [])

    def test_run_without_a_history_keeps_both_sides_of_the_exchange(self) -> None:
        with mock.patch.object(botmodel, "complete", return_value=answer("想建个什么样的？")):
            out, status = botassist.run(self.config, "帮我建个 bot", None, OPS)
        self.assertEqual(status, 200)
        self.assertEqual(out["reply"], "想建个什么样的？")
        self.assertEqual(botassist.history(self.config), [
            {"role": "user", "text": "帮我建个 bot"},
            {"role": "assistant", "text": "想建个什么样的？"},
        ])

        def gateway(_config: Any, _bot: Any, messages: list[dict[str, Any]], _tools: Any = None, **_kw: Any) -> dict[str, Any]:
            if len(messages) == 4:  # system + the two kept lines + this turn's words
                return answer("", [call("create_item", {"text": "支付回调偶尔超时"})])
            return answer("交给采集 bot 了。")

        with mock.patch.object(botmodel, "complete", side_effect=gateway):
            out, _ = botassist.run(self.config, "新问题：支付回调偶尔超时", None, OPS)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["actions"], ["把这件事交给了采集 bot"])
        kept = botassist.history(self.config)
        self.assertEqual([entry["text"] for entry in kept[:2]], ["帮我建个 bot", "想建个什么样的？"])
        self.assertEqual(kept[2], {"role": "user", "text": "新问题：支付回调偶尔超时"})
        self.assertEqual(kept[3], {"role": "assistant", "text": "交给采集 bot 了。", "actions": ["把这件事交给了采集 bot"]})

    def test_run_without_a_history_records_a_refusal_as_an_error_line(self) -> None:
        with mock.patch.object(botmodel, "complete", side_effect=botmodel.ModelError("MODEL_AUTH_FAILED")):
            out, _ = botassist.run(self.config, "在吗", None, OPS)
        self.assertFalse(out["ok"])
        kept = botassist.history(self.config)
        self.assertEqual(kept[0], {"role": "user", "text": "在吗"})
        self.assertEqual(kept[1]["role"], "assistant")
        self.assertTrue(kept[1]["err"])
        self.assertIn("密钥", kept[1]["text"])

    def test_run_with_a_history_from_the_page_keeps_nothing_on_disk(self) -> None:
        with mock.patch.object(botmodel, "complete", return_value=answer("在的。")):
            out, _ = botassist.run(self.config, "在吗", [{"role": "user", "text": "你好"}], OPS)
        self.assertTrue(out["ok"], out)
        self.assertFalse(self.path().exists())
        self.assertEqual(botassist.history(self.config), [])


if __name__ == "__main__":
    unittest.main()
