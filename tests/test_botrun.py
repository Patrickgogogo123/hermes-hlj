#!/usr/bin/env python3
"""The bots' own work: a turn from its first model call to the item's next step."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botfix  # noqa: E402
import botflow  # noqa: E402
import botgraph  # noqa: E402
import botkeys  # noqa: E402
import botmodel  # noqa: E402
import botstore  # noqa: E402
import bottools  # noqa: E402
import bothost  # noqa: E402
import botview  # noqa: E402
import triage  # noqa: E402
from bots import catalog  # noqa: E402

# The team as it stood before there were ways out, and the team as it ships: the judge over the fixer and the three ways out.
TEAM = ["m4", "qwen", "ds", "glm", "glm54"]
SHIPPED = [("m4", "qwen"), ("m4", "ds"), ("m4", "glm"), ("qwen", "glm54"), ("ds", "glm54"), ("glm", "glm54")]
LIBRARY = [*TEAM, "fixer"]
OUTLETS = ["outwebhook", "outgitlab", "outspec"]
DRAWN = [*SHIPPED, ("glm54", "fixer"), ("glm54", "outwebhook"), ("glm54", "outspec"), ("glm54", "outgitlab"), ("fixer", "outgitlab")]
VERDICT = {"decision": "采信", "summary": "结论", "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
STARTED = lambda config, turn_id: {"ok": True, "turn_id": turn_id}  # noqa: E731 - what starting a turn answers when it starts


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


def legacy(config: dict[str, Any]) -> None:
    """Draw the flow as the team shipped it before there were ways out: the judge at the bottom, the two drafts pushed to the groups."""
    _kept, problems = botgraph.save(config, {"nodes": [{"id": bot_id} for bot_id in TEAM], "edges": [{"from": a, "to": b} for a, b in SHIPPED]})
    assert not problems, problems


def snapshot(tmp: Path) -> Path:
    """One repository in the code snapshot, laid out as the real ones are: <root>/<group>/<repo>."""
    repo = tmp / "repos" / "limao" / "order"
    (repo / "src").mkdir(parents=True)
    (repo / "README.md").write_text("# order\n", encoding="utf-8")
    (repo / "src" / "Submit.java").write_text("public class Submit {\n    int timeout = 3;\n}\n", encoding="utf-8")
    # No git configuration of this machine, and nothing of its identity, reaches the scratch repository.
    environment = {"GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp / "nowhere"), "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.com",
                   "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.com"}
    with mock.patch.dict(os.environ, environment):
        for args in (("init", "-q"), ("add", "-A"), ("commit", "-q", "-m", "first")):
            done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
            assert done.returncode == 0, done.stderr
    return repo


def git_at(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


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
        # enterContext needs Python 3.11; the repository runs from 3.9.
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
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
        # Nobody asked to watch it form, so it was not asked for as a stream.
        self.assertNotIn("stream", sent[0])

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

    def test_a_model_that_counts_its_room_under_another_name_is_asked_that_way_once(self):
        self.config["values"] = {"OPENAI_API_KEY": "sk-secret-value-1234567890"}
        sent: list[dict[str, Any]] = []

        def post(url: str, key: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
            sent.append(payload)
            if "max_tokens" in payload:
                raise triage.TriageError("HTTP_400")
            return {"choices": [{"message": {"content": "好"}}]}

        with mock.patch.object(triage, "_post", post):
            answer = botmodel.complete(self.config, {"id": "astra", "provider": "openai", "model": "gpt-6.3-astra", "params": {"reasoning_effort": "low", "max_tokens": 16000}},
                                       [{"role": "user", "content": "查"}])
        # The parameters went as they are, then were dropped; only then is the room asked for by its other name, with the rest back.
        self.assertEqual((len(sent), answer["content"]), (3, "好"))
        self.assertNotIn("max_tokens", sent[-1])
        self.assertEqual((sent[-1]["max_completion_tokens"], sent[-1]["reasoning_effort"]), (16000, "low"))

    def test_when_that_name_is_refused_too_the_refusal_stands(self):
        self.config["values"] = {"OPENAI_API_KEY": "sk-secret-value-1234567890"}
        calls: list[dict[str, Any]] = []

        def post(url: str, key: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
            calls.append(payload)
            raise triage.TriageError("HTTP_400")

        with mock.patch.object(triage, "_post", post):
            with self.assertRaises(botmodel.ModelError) as caught:
                botmodel.complete(self.config, {"id": "astra", "provider": "openai", "model": "gpt-6.3-astra", "params": {}}, [{"role": "user", "content": "查"}])
        self.assertEqual((caught.exception.code, len(calls)), ("HTTP_400", 2))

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

    def test_a_completion_asked_for_as_it_forms_hands_over_the_thinking_then_the_answer(self):
        self.config["values"] = {"ZHIPU_API_KEY": "sk-secret-value-1234567890"}
        sent: list[dict[str, Any]] = []

        def post(url: str, key: str, payload: dict[str, Any], timeout: int, on_delta: Any = None) -> dict[str, Any]:
            sent.append(payload)
            on_delta("think", "先找")
            on_delta("think", "聊天列表")
            on_delta("say", "好")
            return {"choices": [{"message": {"content": "好", "reasoning_content": "先找聊天列表"}}]}

        seen: list[tuple[str, str]] = []
        with mock.patch.object(triage, "_post", post):
            answer = botmodel.complete(self.config, {"id": "glm", "provider": "zhipu", "model": "glm-5.3-flash", "params": {}},
                                       [{"role": "user", "content": "查"}], on_delta=lambda kind, text: seen.append((kind, text)))
        self.assertEqual(sent[0]["stream"], True)
        self.assertEqual(seen, [("think", "先找"), ("think", "聊天列表"), ("say", "好")])
        # The thinking is passed on and then left out: the message is the one it would have sent whole.
        self.assertEqual(answer, {"role": "assistant", "content": "好"})

    def test_a_streamed_answer_is_put_back_together_as_it_arrives(self):
        events = [
            b": keep-alive", b"",
            b'data: {"choices": [{"delta": {"role": "assistant", "reasoning_content": "The user"}}]}',
            b'data: {"choices": [{"delta": {"reasoning_content": " wants a list."}}]}',
            b"data: not json",
            b'data: {"choices": [{"delta": {"content": "{\\"a\\":"}}]}',
            b'data: {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "sls_", "arguments": "{\\"se"}}]}}]}',
            b'data: {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "logs", "arguments": "rvice\\":1}"}}]}}]}',
            b'data: {"choices": [{"delta": {"content": "1}"}}]}',
            b"data: [DONE]",
            b'data: {"choices": [{"delta": {"content": "after the end"}}]}',
        ]
        seen: list[tuple[str, str]] = []
        value = triage._streamed(iter(events), lambda kind, text: seen.append((kind, text)))
        self.assertEqual(seen, [("think", "The user"), ("think", " wants a list."), ("say", "{\"a\":"), ("say", "1}")])
        message = value["choices"][0]["message"]
        self.assertEqual((message["role"], message["content"]), ("assistant", '{"a":1}'))
        self.assertEqual(message["tool_calls"], [{"id": "c1", "type": "function", "function": {"name": "sls_logs", "arguments": '{"service":1}'}}])
        self.assertEqual(botmodel.arguments(message["tool_calls"][0]), {"service": 1})

    def test_only_an_event_stream_is_read_as_it_arrives(self):
        class Reply:
            def __init__(self, kind: str, lines: list[bytes]):
                self.headers = {"content-type": kind}
                self._lines = lines

            def __iter__(self) -> Any:
                return iter(self._lines)

            def read(self) -> bytes:
                return b'{"choices": [{"message": {"content": "whole"}}]}'

            def __enter__(self) -> "Reply":
                return self

            def __exit__(self, *exc: Any) -> None:
                return None

        seen: list[tuple[str, str]] = []
        watch = lambda kind, text: seen.append((kind, text))  # noqa: E731 - handed to the call twice
        pieces = Reply("text/event-stream;charset=UTF-8", [b'data: {"choices": [{"delta": {"content": "pi"}}]}', b"data: [DONE]"])
        with mock.patch.object(triage.urlrequest, "urlopen", lambda request, timeout: pieces):
            value = triage._post("https://example.test/v4/chat/completions", "k", {"stream": True}, 30, watch)
        self.assertEqual((value["choices"][0]["message"]["content"], seen), ("pi", [("say", "pi")]))
        # A gateway that answers whole, whatever was asked for, is read whole.
        seen.clear()
        whole = Reply("application/json", [])
        with mock.patch.object(triage.urlrequest, "urlopen", lambda request, timeout: whole):
            value = triage._post("https://example.test/v4/chat/completions", "k", {"stream": True}, 30, watch)
        self.assertEqual((value["choices"][0]["message"]["content"], seen), ("whole", []))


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

    def test_a_source_that_is_down_is_written_into_the_report_whatever_the_bot_says(self):
        (Path(self.config["repository_root"]) / "order").mkdir(parents=True)
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "qwen", number)
        box = self.box("qwen", "locator", item, chat["id"])
        # A query that ran and found nothing is an answer; one that could not run at all is a source that is down.
        with mock.patch.object(bottools, "run_script", lambda *args, **kwargs: {"ok": True, "text": "[]"}):
            self.assertTrue(box.call("dws_query", {"sql": "select 1"})["ok"])
        with mock.patch.object(bottools, "run_script", lambda *args, **kwargs: {"ok": False, "error": "数仓连接未配置：缺少环境变量 HLJ_DWS_HOST。"}):
            self.assertFalse(box.call("dws_query", {"sql": "select 1"})["ok"])
        # A search that was asked wrongly is the bot's own mistake, not a source that is down.
        self.assertFalse(box.call("code_search", {"query": "两个 词"})["ok"])
        result = box.call("submit_report", {
            "category": "证据不足", "root_cause": "查不到", "summary": "没查到这条客资",
            "missing": [{"kind": "工具不可用", "what": "数仓", "how": "配置 HLJ_DWS_HOST"}],
        })
        self.assertTrue(result["ok"])
        report = botstore.links(self.db, number=number, bot_id="qwen")[0]["report"]
        self.assertEqual(report["unavailable"], ["数仓：数仓连接未配置：缺少环境变量 HLJ_DWS_HOST。"])
        self.assertEqual(report["missing"][0]["kind"], "工具不可用")

    def test_each_turn_counts_its_warehouse_calls_in_a_file_of_its_own(self):
        config = make_config(self.tmp, HLJ_DWS_HOST="10.0.0.1", HLJ_DWS_USER="reader", HLJ_DWS_PASSWORD="pw")
        box = bottools.Toolbox(config, {"id": "qwen", "name": "Qwen"}, "chat", "locator", turn_id="turn-7")
        seen: dict[str, str] = {}

        def fake(script: Any, argv: Any, config: Any, timeout: int = bottools.SCRIPT_TIMEOUT, env: Any = None) -> dict[str, Any]:
            seen.update(env or {})
            return {"ok": True, "text": "[]"}

        with mock.patch.object(bottools, "run_script", fake):
            self.assertTrue(box.call("dws_query", {"sql": "select 1"})["ok"])
        self.assertEqual(seen, {"HLJ_DWS_USAGE_FILE": str(Path(config["data_dir"]) / "dws-usage" / "turn-7.json")})

    def test_the_warehouse_script_counts_its_calls_where_it_is_told_to(self):
        spec = importlib.util.spec_from_file_location("hlj_test_dws", ROOT / "plugins" / "hlj-team" / "skills" / "hlj-db-query" / "scripts" / "dws_query.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        usage = self.tmp / "usage" / "turn-7.json"
        with mock.patch.dict(os.environ, {"HLJ_DWS_USAGE_FILE": str(usage)}):
            self.assertEqual(module.usage_path(), usage)
            self.assertEqual(module.count_call(), 1)
            self.assertEqual(module.count_call(), 2)
        self.assertEqual(json.loads(usage.read_text(encoding="utf-8")), {"calls": 2})
        # Without a file named, it is still the working directory, as it always was.
        with mock.patch.dict(os.environ, {"HLJ_DWS_USAGE_FILE": ""}):
            self.assertEqual(module.usage_path(), Path.cwd() / ".dws-usage.json")

    def test_a_warehouse_whose_budget_is_spent_is_a_source_that_is_down(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "qwen", number)
        box = self.box("qwen", "locator", item, chat["id"])
        with mock.patch.object(bottools, "run_script", lambda *args, **kwargs: {"ok": False, "error": "本任务的查表次数已用完（每个任务最多 25 次），请用已有结果作答并写明。"}):
            self.assertFalse(box.call("dws_query", {"sql": "select 1"})["ok"])
        self.assertEqual(list(box.blocked), ["dws"])

    def test_a_report_with_nothing_down_names_no_source(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "qwen", number)
        box = self.box("qwen", "locator", item, chat["id"])
        with mock.patch.object(bottools, "run_script", lambda *args, **kwargs: {"ok": True, "text": "[]"}):
            self.assertTrue(box.call("dws_query", {"sql": "select 1"})["ok"])
        self.assertTrue(box.call("submit_report", {"category": "数据", "root_cause": "库里没有这条记录", "summary": "查过了，没有"})["ok"])
        self.assertEqual(botstore.links(self.db, number=number, bot_id="qwen")[0]["report"]["unavailable"], [])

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

    def test_a_ruling_whose_drafts_fail_the_check_is_handed_back_to_the_judge(self):
        number = start_item(self.config)
        item = botstore.item(self.db, number)
        chat = botstore.item_chat(self.db, "glm54", number)
        with mock.patch.object(botflow.bothost, "start", STARTED):
            result = self.box("glm54", "judge", item, chat["id"]).call("submit_verdict", {
                "decision": "采信", "summary": "结论", "feedback": "手机号 13800138000", "report": "order/Submit.java",
            })
        self.assertTrue(result["ok"])
        self.assertEqual((result["push"]["status"], result["push"]["reask"]), ("reask", 1))
        # Nothing was pushed and nobody was asked: the judge is at work again, with the reason in its chat.
        self.assertEqual((botstore.pushes(self.db, number), botstore.asks(self.db, item_number=number)), ([], []))
        self.assertEqual((botstore.item(self.db, number)["status"], botstore.links(self.db, number=number, bot_id="glm54")[0]["state"]), ("working", "running"))
        self.assertEqual([event["data"] for event in botstore.events(self.db, number, kinds=["reask"])],
                         [{"reason": "稿子没过校验：反馈群摘要里有完整的手机号或身份证号", "time": 1}])
        said = [row for row in botstore.journal(self.db, chat["id"]) if row["kind"] == "message"][-1]["body"]["text"]
        self.assertIn("没有通过运行校验：稿子没过校验：反馈群摘要里有完整的手机号或身份证号", said)

    def test_an_item_stopped_on_a_check_is_given_back_to_its_judge_without_anybody_pressing(self):
        number = start_item(self.config)
        chat = botstore.item_chat(self.db, "glm54", number)
        verdict = {"decision": "采信", "summary": "结论", "insufficient": False, "missing": [],
                   "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        botstore.set_link(self.db, number, "glm54", "judge", chat["id"], "done", verdict)
        botstore.set_item(self.db, number, context={"verdict": verdict, "drafts": verdict["drafts"],
                                                    "stop": {"code": "OUTLET_NO_REPO", "reason": "裁定没有写 repo，没有东西可以提合并请求。"}})
        botstore.set_status(self.db, number, "needs_you", {"kind": "flow"}, note="出口「GitLab MR」 没走通")
        with mock.patch.object(bothost, "start", STARTED):
            started = botflow.resume_stuck(self.config)
        # Nobody pressed anything: the judge is asked again, with what was wrong.
        self.assertEqual([(entry["bot"], entry["role"], entry["reask"]) for entry in started], [("glm54", "judge", 1)])
        self.assertEqual(botstore.item(self.db, number)["status"], "working")
        said = [row for row in botstore.journal(self.db, chat["id"]) if row["kind"] == "message"][-1]["body"]["text"]
        self.assertIn("没有通过运行校验：裁定没有写 repo", said)
        # Asked as often as it may be asked: the item stays with its owner, and is not asked again.
        for time in range(1, botflow.MAX_REASKS + 1):
            botstore.add_event(self.db, number, "reask", {"kind": "flow", "bot": "glm54"}, {"reason": "裁定没有写 repo", "time": time})
        botstore.set_item(self.db, number, context={"stop": {"code": "OUTLET_NO_REPO", "reason": "裁定没有写 repo"}})
        botstore.set_status(self.db, number, "needs_you", {"kind": "flow"}, note="出口「GitLab MR」 没走通")
        botstore.set_link(self.db, number, "glm54", "judge", chat["id"], "done", verdict)
        self.assertEqual(botflow.resume_stuck(self.config), [])
        self.assertIsNone((botstore.item(self.db, number)["context"] or {}).get("stop"))

    def test_an_item_stopped_before_the_reason_was_written_down_is_given_back_to_its_judge(self):
        # An item that stopped when the panel did not yet write down what it stopped on: the way out that failed says it.
        number = start_item(self.config)
        chat = botstore.item_chat(self.db, "glm54", number)
        verdict = {"decision": "采信", "summary": "结论", "insufficient": False, "missing": [],
                   "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        botstore.set_link(self.db, number, "glm54", "judge", chat["id"], "done", verdict)
        botstore.set_link(self.db, number, "outgitlab", "outlet", chat["id"], "failed",
                          {"note": "裁定没有写 repo，没有指到代码仓库，没有东西可以提合并请求。"}, error_code="OUTLET_NO_REPO")
        botstore.set_status(self.db, number, "needs_you", {"kind": "flow"}, note="出口「GitLab MR」 没走通")
        with mock.patch.object(bothost, "start", STARTED):
            started = botflow.resume_stuck(self.config)
        self.assertEqual([(entry["bot"], entry["reask"]) for entry in started], [("glm54", 1)])
        said = [row for row in botstore.journal(self.db, chat["id"]) if row["kind"] == "message"][-1]["body"]["text"]
        self.assertIn("没有通过运行校验", said)
        self.assertIn("裁定没有写 repo", said)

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
        # A flow with no way out under the judge: the two drafts are pushed to the two groups, as they always were.
        legacy(self.config)
        number = start_item(self.config)
        self.config["bot_push"] = "off"
        verdict = {"decision": "采信", "summary": "结论", "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        self.assertEqual(botflow.decide_push(self.config, number, verdict)["status"], "skipped")
        self.assertEqual(botstore.item(self.db, number)["status"], "done")
        self.assertEqual([push["status"] for push in botstore.pushes(self.db, number)], ["skipped", "skipped"])

    def test_at_auto_with_no_group_robot_nothing_goes_out_and_the_item_waits_with_its_owner(self):
        legacy(self.config)
        number = start_item(self.config)
        self.config["bot_push"] = "auto"
        verdict = {"decision": "采信", "summary": "结论", "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        self.assertEqual(botflow.decide_push(self.config, number, verdict)["status"], "failed")
        self.assertEqual(botstore.asks(self.db, item_number=number), [])
        self.assertEqual(botstore.item(self.db, number)["status"], "needs_you")
        # Neither draft could go out, and the group could not be told either: there is no robot to tell.
        self.assertEqual([(push["target"], push["status"]) for push in botstore.pushes(self.db, number)], [("feedback", "failed"), ("report", "failed"), ("webhook", "failed")])

    def test_at_auto_with_one_group_robot_the_draft_goes_to_that_group_and_the_item_is_done(self):
        legacy(self.config)
        number = start_item(self.config)
        self.config["bot_push"] = "auto"
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/one"}
        verdict = {"decision": "采信", "summary": "结论", "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        sent: list[tuple[str, str]] = []
        with mock.patch.object(botflow, "send_webhook", lambda url, content: (sent.append((url, content)), (True, "已发送"))[1]):
            self.assertEqual(botflow.decide_push(self.config, number, verdict)["status"], "sent")
        self.assertEqual(sent, [("https://example.invalid/one", "已定位")])
        self.assertEqual(botstore.item(self.db, number)["status"], "done")

    def test_a_draft_that_fails_a_check_is_never_sent(self):
        number = start_item(self.config)
        drafts = {"feedback": "手机号 13800138000", "report": "order/Submit.java"}
        verdict = {"decision": "采信", "summary": "结论", "drafts": {**drafts, "errors": bottools.check_drafts(drafts)}}
        # The judge is told what is wrong and rules again, for as long as it has not been asked five times on this item.
        for time in range(1, botflow.MAX_REASKS + 1):
            with mock.patch.object(botflow.bothost, "start", STARTED):
                out = botflow.decide_push(self.config, number, verdict)
            self.assertEqual((out["status"], out["reask"]), ("reask", time))
        self.assertEqual((botstore.pushes(self.db, number), botstore.item(self.db, number)["status"]), ([], "working"))
        # Asked once more it is not: neither draft goes out; what the group is told instead is that the item could not go on.
        with mock.patch.object(botflow.bothost, "start", STARTED), mock.patch.object(botflow, "send_webhook", lambda *args: self.fail("不该发送")):
            self.assertEqual(botflow.decide_push(self.config, number, verdict)["status"], "blocked")
        self.assertFalse(any(push["status"] == "sent" for push in botstore.pushes(self.db, number)))
        self.assertEqual([push["target"] for push in botstore.pushes(self.db, number)], ["webhook"])
        self.assertEqual(botstore.item(self.db, number)["status"], "needs_you")

    def test_a_long_draft_goes_in_pieces_under_the_robot_budget(self):
        text = "\n".join("行" * 100 for _ in range(60))
        pieces = botflow._chunks(text)
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(len(piece.encode("utf-8")) <= botflow.WEBHOOK_BYTES for piece in pieces))
        self.assertEqual("\n".join(pieces), text)


class DrawnFlowTests(Case):
    """A flow the owner drew on the page, rather than the one the team ships with."""

    def test_the_judge_is_told_what_its_kind_of_item_needs(self):
        self.draw(TEAM, SHIPPED)
        number = start_item(self.config, "怎么改价")
        botstore.set_item(self.db, number, task_type="consultation")
        self.dispatch(number)
        for bot_id in ("qwen", "ds", "glm"):
            self.handed(number, bot_id)
        self.assertIn("类型：使用咨询", self.shown("glm54", "judge", number))
        said = botstore.journal(self.db, botstore.item_chat_id("glm54", number))[0]["body"]["text"]
        self.assertIn("这是使用咨询类事项：给同事看的摘要就是答案，写清怎么用、注意什么；不用查根因。", said)
        self.assertTrue(said.endswith(botflow.JUDGE_TOOLS_LINE), said)
        self.assertNotIn("这是排障类事项", said)

    def test_a_locator_is_told_which_sources_it_can_read_before_it_starts(self):
        self.draw(TEAM, SHIPPED)
        number = start_item(self.config)
        self.dispatch(number)
        said = botstore.journal(self.db, botstore.item_chat_id("qwen", number))[0]["body"]["text"]
        # The warehouse is not configured in a test home, and a source that is down is named before the work starts.
        self.assertIn("数仓", said)
        self.assertIn("unavailable", said)

    def draw(self, nodes: list[str], edges: list[tuple[str, str]]) -> None:
        _kept, problems = botgraph.save(self.config, {"nodes": [{"id": bot_id} for bot_id in nodes], "edges": [{"from": start, "to": end} for start, end in edges]})
        self.assertEqual(problems, [])

    def add_judge(self, bot_id: str = "kimi9") -> None:
        botkeys.write_json(Path(self.config["bots_root"]) / bot_id / "bot.json", {"role": "judge", "model": "kimi-k2.9", "provider": "moonshot"})

    def dispatch(self, number: int, from_bot: str = "m4") -> list[dict[str, Any]]:
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            return botflow.dispatch(self.config, number, from_bot)

    def handed(self, number: int, bot_id: str, role: str = "locator", state: str = "done") -> dict[str, Any]:
        """One bot's link on an item is brought to a state, and the item is moved on as a turn's end would."""
        row = botstore.links(self.db, number=number, bot_id=bot_id)[0]
        report = (
            {"decision": "采信", "summary": "下单超时", "drafts": VERDICT["drafts"]} if role == "judge"
            else {"root_cause": "超时", "summary": "下单超时"}
        )
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            botstore.set_link(self.db, number, bot_id, role, row["chat_id"], state, report, error_code="MODEL_NO_QUOTA" if state == "failed" else None)
            return botflow.converge(self.config, number)

    def judges(self, number: int) -> list[dict[str, Any]]:
        return [row for row in botstore.links(self.db, number=number) if row["role"] == "judge"]

    def shown(self, bot_id: str, role: str, number: int) -> str:
        """What a bot's turn would start from on an item: its system message."""
        known = {bot["id"]: bot for bot in bothost.library(self.config)}
        return botrun.build_messages(self.config, known[bot_id], role, botstore.item_chat_id(bot_id, number), botstore.item(self.db, number), known)[0]["content"]

    def test_with_two_judges_at_the_bottom_the_last_one_to_rule_closes_the_item(self):
        self.add_judge()
        self.draw([*TEAM, "kimi9"], [*SHIPPED, ("qwen", "kimi9"), ("ds", "kimi9"), ("glm", "kimi9")])
        number = start_item(self.config)
        self.dispatch(number)
        for bot_id in ("qwen", "ds"):
            self.handed(number, bot_id)
        self.assertEqual(self.handed(number, "glm")["state"], "judging")
        # Both have every report above them, so both get their turn at once.
        self.assertEqual([(row["bot_id"], row["state"]) for row in self.judges(number)], [("glm54", "running"), ("kimi9", "running")])
        self.assertEqual(self.handed(number, "glm54", role="judge")["state"], "waiting")
        self.assertEqual(botflow.decide_push(self.config, number, VERDICT, judge="glm54")["status"], "waiting")
        self.assertEqual((botstore.asks(self.db, item_number=number), botstore.pushes(self.db, number)), ([], []))
        self.handed(number, "kimi9", role="judge")
        self.config["bot_push"] = "ask"
        self.assertEqual(botflow.decide_push(self.config, number, VERDICT, judge="kimi9")["status"], "ask")
        ask = botstore.asks(self.db, item_number=number)[0]
        self.assertEqual((ask["kind"], ask["bot_id"]), ("push_confirm", "kimi9"))
        self.assertEqual([push["status"] for push in botstore.pushes(self.db, number)], ["draft", "draft"])
        self.assertEqual(botstore.item(self.db, number)["status"], "needs_you")

    def test_a_judge_with_another_below_it_makes_a_step_and_the_lower_one_decides(self):
        self.add_judge()
        self.draw([*TEAM, "kimi9"], [*SHIPPED, ("glm54", "kimi9")])
        number = start_item(self.config)
        self.dispatch(number)
        for bot_id in ("qwen", "ds"):
            self.handed(number, bot_id)
        self.assertEqual(self.handed(number, "glm")["state"], "judging")
        self.assertEqual([row["bot_id"] for row in self.judges(number)], ["glm54"])
        # What the first judge ruled is handed down, not pushed.
        self.assertEqual(botflow.decide_push(self.config, number, VERDICT, judge="glm54")["status"], "step")
        self.assertEqual(self.handed(number, "glm54", role="judge")["state"], "judging")
        self.assertEqual([(row["bot_id"], row["state"]) for row in self.judges(number)], [("glm54", "done"), ("kimi9", "running")])
        journal = botstore.journal(self.db, botstore.item_chat_id("kimi9", number))
        self.assertEqual(
            (journal[0]["body"]["text"], journal[0]["body"].get("from")),
            ("上游的一份报告都交了。请对照他们的证据裁定，并写出两段稿子。这是排障类事项：给研发的报告写清根因、位置和证据；"
             "问题在代码里就填 repo（代码快照里的目录，如 limao/order），修复靠它找到要改的地方。" + botflow.JUDGE_TOOLS_LINE, None),
        )
        self.config["bot_push"] = "ask"
        self.assertEqual([event["data"] for event in botstore.events(self.db, number, kinds=["answer"])], [{"to": "glm54"}] * 3 + [{"to": "kimi9"}])
        # It reads the ruling above it, and not the three reports that went into it.
        self.assertIn("GLM 5.4 的裁定", self.shown("kimi9", "judge", number))
        self.assertNotIn("Qwen 的报告", self.shown("kimi9", "judge", number))
        self.assertEqual(botflow.decide_push(self.config, number, VERDICT, judge="kimi9")["status"], "ask")
        # The item page shows the judge at the bottom as the one that ruled.
        detail = botview.item_detail(
            botstore.item(self.db, number), botstore.events(self.db, number), botstore.links(self.db, number), botstore.asks(self.db, status=None), [], bothost.library(self.config),
        )
        self.assertEqual(detail["judge"]["bot"], "kimi9")

    def test_locators_one_below_another_go_in_turn_and_each_reads_the_one_above(self):
        self.draw(TEAM, [("m4", "qwen"), ("qwen", "ds"), ("ds", "glm54")])
        number = start_item(self.config)
        self.assertEqual([entry["bot"] for entry in self.dispatch(number)], ["qwen"])
        self.assertEqual(botflow.converge(self.config, number)["state"], "waiting")
        self.assertEqual(self.handed(number, "qwen")["state"], "waiting")
        row = botstore.links(self.db, number=number, bot_id="ds")[0]
        self.assertEqual(row["state"], "running")
        request = botstore.journal(self.db, row["chat_id"])[0]["body"]
        self.assertEqual(request["from"], "qwen")
        self.assertIn("上游交了一份报告", request["text"])
        self.assertIn("Qwen 的报告", self.shown("ds", "locator", number))
        self.assertNotIn("## 上游交来的", self.shown("qwen", "locator", number))
        self.assertEqual(self.handed(number, "ds")["state"], "judging")
        self.assertIn("DS 的报告", self.shown("glm54", "judge", number))
        self.assertNotIn("Qwen 的报告", self.shown("glm54", "judge", number))
        # The one in the middle that fails stops the item like the first one would.
        self.assertEqual(botstore.item(self.db, number)["status"], "working")

    def test_a_judge_waits_only_for_the_locators_wired_to_it(self):
        self.draw(TEAM, [("m4", "qwen"), ("m4", "ds"), ("m4", "glm"), ("qwen", "glm54"), ("ds", "glm54")])
        number = start_item(self.config)
        self.dispatch(number)
        self.handed(number, "qwen")
        # GLM is still at work, and nothing waits for it.
        self.assertEqual(self.handed(number, "ds")["state"], "judging")
        self.assertEqual(botstore.item(self.db, number)["context"]["flow"]["up"]["glm54"], ["qwen", "ds"])
        self.assertIn("上游的两份报告都交了", botstore.journal(self.db, botstore.item_chat_id("glm54", number))[0]["body"]["text"])

    def test_with_no_judge_the_item_is_done_when_the_last_one_hands_in(self):
        self.draw(["m4", "qwen", "glm54"], [("m4", "qwen")])
        number = start_item(self.config)
        self.dispatch(number)
        self.assertEqual(self.handed(number, "qwen")["state"], "done")
        item = botstore.item(self.db, number)
        self.assertEqual((item["status"], item["close_note"]), ("done", "流程走完了"))
        # A failure on the way still stops it with the owner.
        later = start_item(self.config)
        self.dispatch(later)
        self.assertEqual(self.handed(later, "qwen", state="failed")["state"], "needs_you")
        self.assertIn("Qwen 没能交报告（MODEL_NO_QUOTA）", botstore.item(self.db, later)["wait_event"])

    def test_an_item_on_its_way_keeps_the_flow_it_was_handed_out_under(self):
        number = start_item(self.config)
        self.dispatch(number)
        self.draw(["m4", "qwen"], [("m4", "qwen")])
        self.assertEqual([bot["id"] for bot in bothost.bots(self.config)], ["m4", "qwen"])
        for bot_id in ("qwen", "ds"):
            self.handed(number, bot_id)
        self.assertEqual(self.handed(number, "glm")["state"], "judging")
        self.assertEqual([(row["bot_id"], row["state"]) for row in self.judges(number)], [("glm54", "running")])
        self.assertEqual(botstore.item(self.db, number)["context"]["flow"]["v"], 0)
        # What is made from now on goes the new way.
        later = start_item(self.config)
        self.assertEqual([entry["bot"] for entry in self.dispatch(later)], ["qwen"])
        self.assertEqual(botstore.item(self.db, later)["context"]["flow"]["v"], 1)

    def test_a_bot_taken_off_the_flow_still_finishes_what_it_was_handed(self):
        number = start_item(self.config)
        self.dispatch(number)
        self.draw(["m4", "qwen", "glm54"], [("m4", "qwen"), ("qwen", "glm54")])
        turn = next(row for row in botstore.turns(self.db, statuses=("queued",)) if row["bot_id"] == "glm")
        claimed = botstore.claim_turn(self.db, turn["id"], 4242)
        model = FakeModel(tool_call("submit_report", root_cause="超时", summary="下单超时"), {"role": "assistant", "content": "报告交了。"})
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, claimed)
        self.assertEqual(botstore.links(self.db, number=number, bot_id="glm")[0]["state"], "done")
        self.assertEqual(botstore.item(self.db, number)["status"], "working")

    def test_with_nothing_below_the_maker_the_item_stays_with_its_owner(self):
        self.draw(["m4"], [])
        number = start_item(self.config)
        self.assertEqual(self.dispatch(number), [])
        item = botstore.item(self.db, number)
        self.assertEqual((item["status"], botstore.links(self.db, number=number)), ("needs_you", []))
        self.assertIn("的下面没有接别的 bot，这件事派不出去", item["wait_event"])

    def test_a_bot_that_is_gone_stops_the_item_with_its_owner(self):
        botkeys.write_json(
            Path(self.config["data_dir"]) / botgraph.FILE,
            {"version": 1, "nodes": [{"id": "m4"}, {"id": "ghost"}], "edges": [{"from": "m4", "to": "ghost"}]},
        )
        number = start_item(self.config)
        started = self.dispatch(number)
        self.assertEqual([(entry["ok"], entry.get("error")) for entry in started], [(False, "流程里的 ghost 不在了")])
        self.assertIn("流程里的 ghost 不在了", botstore.item(self.db, number)["wait_event"])
        self.assertEqual(botflow.converge(self.config, number)["state"], "waiting")
        self.assertEqual(botstore.item(self.db, number)["status"], "needs_you")

    def test_the_readiness_counts_the_bots_on_the_flow(self):
        self.assertEqual(bothost.readiness(self.config)["problems"], ["六个 bot 都没有配置模型密钥"])
        self.draw(["m4", "qwen", "glm54"], [("m4", "qwen"), ("qwen", "glm54")])
        self.assertEqual(bothost.readiness(self.config)["problems"], ["三个 bot 都没有配置模型密钥"])


class TurnTests(Case):
    def setUp(self) -> None:
        super().setUp()
        self.env = {"HLJ_BOTS_DB": str(self.db), "HLJ_REPO_ROOT": str(self.tmp / "repos")}

    def dispatch(self, number: int) -> None:
        with mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            botflow.dispatch(self.config, number)

    def queued(self, bot_id: str) -> dict[str, Any]:
        return next(row for row in botstore.turns(self.db, statuses=("queued",)) if row["bot_id"] == bot_id)

    def test_a_judge_that_was_refused_and_stopped_is_asked_again_with_the_reason(self):
        number = start_item(self.config)
        chat = botstore.item_chat(self.db, "glm54", number)
        botstore.set_link(self.db, number, "glm54", "judge", chat["id"], "running")
        turn = botstore.create_turn(self.db, chat["id"], "glm54", "judge", origin="flow", item_number=number)
        claimed = botstore.claim_turn(self.db, turn["id"], 4242)
        model = FakeModel(
            tool_call("submit_verdict", decision="", summary="判了"),
            {"role": "assistant", "content": "我先交到这里。"},
        )
        with mock.patch.object(botmodel, "complete", model), mock.patch.object(bothost, "start", STARTED):
            botrun.run_turn(self.config, claimed)
        # The work was refused by a check and the turn ended there: the judge is asked again, with the reason.
        self.assertEqual(botstore.links(self.db, number=number, bot_id="glm54")[0]["state"], "running")
        self.assertEqual([event["data"]["reason"] for event in botstore.events(self.db, number, kinds=["reask"])],
                         ["裁定至少要写结论和一句话说明。"])
        said = [row for row in botstore.journal(self.db, chat["id"]) if row["kind"] == "message"][-1]["body"]["text"]
        self.assertIn("没有通过运行校验：裁定至少要写结论和一句话说明。", said)
        self.assertEqual(botstore.item(self.db, number)["status"], "working")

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
        # Under this judge stand the ways out, so its ruling is carried on by them; a flow with none pushes the two drafts.
        legacy(self.config)
        self.config["bot_push"] = "ask"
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
        legacy(self.config)
        self.config["bot_push"] = "ask"
        number = start_item(self.config)
        verdict = {"decision": "采信", "summary": "结论", "drafts": {"feedback": "已定位", "report": "order/Submit.java", "errors": []}}
        ask_id = botflow.decide_push(self.config, number, verdict)["ask"]
        with mock.patch.object(botflow, "send_webhook", lambda *args: self.fail("不该发送")):
            answered = botflow.answer_push(self.config, ask_id, 1)
        self.assertEqual(answered["status"], "skipped")
        self.assertEqual(botstore.item(self.db, number)["status"], "done")
        self.assertEqual([push["status"] for push in botstore.pushes(self.db, number)], ["skipped", "skipped"])


class TypeTests(Case):
    """What kind of item a thing is decides where it comes out; it is said when the item is made, and the judge is told what to hand in."""

    def test_an_item_is_a_bug_unless_it_is_made_as_something_else(self):
        with mock.patch.object(botflow.bothost, "start", STARTED):
            box = self.box("m4", "intake", None, botstore.home_chat_id("m4"))
            bug = box.call("make_item", {"title": "下不了单", "description": "点提交没反应"})
            question = box.call("make_item", {"title": "怎么改价", "description": "想改报价", "task_type": "consultation"})
            wish = box.call("make_item", {"title": "想要导出", "description": "导出报表", "task_type": "requirement"})
            odd = box.call("make_item", {"title": "别的", "description": "x", "task_type": "wishes"})
        self.assertEqual([botstore.item(self.db, made["item"])["task_type"] for made in (bug, question, wish, odd)], ["debug", "consultation", "requirement", "debug"])
        # The tools say which kinds there are, and what a wish and a bug must bring the judge.
        said = {name: spec["function"]["parameters"]["properties"] for name, spec in bottools.TOOL_SPECS.items()}
        self.assertEqual(said["make_item"]["task_type"]["enum"], list(catalog.TASK_TYPES))
        self.assertEqual({said["submit_verdict"]["spec"]["type"], said["submit_verdict"]["repo"]["type"]}, {"string"})

    def test_a_wish_is_not_ruled_on_without_a_specification(self):
        number = start_item(self.config)
        botstore.set_item(self.db, number, task_type="requirement")
        chat = botstore.item_chat(self.db, "glm54", number)
        box = self.box("glm54", "judge", botstore.item(self.db, number), chat["id"])
        refused = box.call("submit_verdict", {"decision": "可做", "summary": "做"})
        self.assertEqual((refused["ok"], refused["error"]), (False, "这是需求类事项：要把规格说明写进 spec（背景、要做成什么、验收标准）。"))
        self.assertFalse(box.finished)
        done = box.call("submit_verdict", {"decision": "可做", "summary": "做", "spec": "# 导出报表\n\n## 背景\n财务每天要。\n", "repo": "\\limao\\order\\"})
        self.assertTrue(done["ok"], done)
        verdict = botstore.item(self.db, number)["context"]["verdict"]
        self.assertEqual((verdict["spec"], verdict["repo"]), ("# 导出报表\n\n## 背景\n财务每天要。", "limao/order"))


class RuledCase(Case):
    """An item on the shipped flow, already ruled on by the judge: below the ruling stand the fixer and the three ways out."""

    def begin(self, title: str = "门店下不了单", task_type: str | None = None) -> int:
        with mock.patch.object(botflow.bothost, "start", STARTED):
            self.number = start_item(self.config, title)
            if task_type:
                botstore.set_item(self.db, self.number, task_type=task_type)
            botflow.dispatch(self.config, self.number)
            for bot_id in catalog.LOCATORS:
                self.handed(bot_id)
        return self.number

    def setUp(self) -> None:
        super().setUp()
        # These tests are about how an item walks the flow and who is asked; sending at once is tried on its own, below.
        self.config["bot_push"] = "ask"
        self.begin()

    def handed(self, bot_id: str, report: dict[str, Any] | None = None) -> dict[str, Any]:
        row = botstore.links(self.db, number=self.number, bot_id=bot_id)[0]
        with mock.patch.object(botflow.bothost, "start", STARTED):
            botstore.set_link(self.db, self.number, bot_id, "locator", row["chat_id"], "done", report or {"root_cause": "超时", "summary": "下单超时"})
            return botflow.converge(self.config, self.number)

    def rule(self, **extra: Any) -> dict[str, Any]:
        """The judge rules as submit_verdict would end its turn: the link, the drafts on the item, and the flow carrying it on."""
        verdict = {"decision": "采信", "summary": "下单接口超时未重试", "reasoning": "日志里有超时", "insufficient": False, "missing": [],
                   "drafts": {"feedback": "已经定位到原因，正在处理。", "report": "order/Submit.java 超时后没有重试", "errors": []}, **extra}
        row = botstore.links(self.db, number=self.number, bot_id=catalog.JUDGE)[0]
        with mock.patch.object(botflow.bothost, "start", STARTED):
            botstore.add_event(self.db, self.number, "verdict", {"kind": "bot", "bot": catalog.JUDGE}, verdict)
            botstore.set_link(self.db, self.number, catalog.JUDGE, "judge", row["chat_id"], "done", verdict)
            botstore.set_item(self.db, self.number, context={"drafts": verdict["drafts"], "verdict": verdict})
            decided = botflow.decide_push(self.config, self.number, verdict, judge=catalog.JUDGE)
            return {"decided": decided, "state": botflow.converge(self.config, self.number)}

    def states(self) -> dict[str, str]:
        return {row["bot_id"]: row["state"] for row in botstore.links(self.db, number=self.number)}

    def below(self) -> dict[str, str]:
        return {name: state for name, state in self.states().items() if name in ("fixer", "outwebhook", "outspec", "outgitlab")}

    def pushes(self) -> list[tuple[str, str]]:
        return [(push["target"], push["status"]) for push in botstore.pushes(self.db, self.number)]

    def asked(self) -> dict[str, Any]:
        asks = botstore.asks(self.db, item_number=self.number)
        self.assertEqual(len(asks), 1, asks)
        return asks[0]

    def item(self) -> dict[str, Any]:
        return botstore.item(self.db, self.number)

    def detail(self) -> dict[str, Any]:
        return botview.item_detail(self.item(), botstore.events(self.db, self.number), botstore.links(self.db, self.number), botstore.asks(self.db, status=None), [], bothost.library(self.config))

    def sent_by(self, answer: Any) -> list[tuple[str, str]]:
        """What send_webhook was asked to send while `answer` runs, and to which address."""
        sent: list[tuple[str, str]] = []
        with mock.patch.object(botflow, "send_webhook", lambda url, content: (sent.append((url, content)), (True, "已发送"))[1]):
            answer()
        return sent


class OutletFlowTests(RuledCase):
    def test_the_shipped_flow_gives_an_item_its_fixer_and_its_ways_out(self):
        flow = self.item()["context"]["flow"]
        self.assertEqual(flow["nodes"], ["qwen", "ds", "glm", "glm54", "fixer", "outwebhook", "outspec", "outgitlab"])
        self.assertEqual((flow["up"]["fixer"], flow["up"]["outgitlab"], flow["types"]["outgitlab"]), (["glm54"], ["glm54", "fixer"], ["debug"]))
        # Nothing below the locators was started before they all handed in.
        self.assertEqual(self.states(), {"qwen": "done", "ds": "done", "glm": "done", "glm54": "running"})

    def test_a_question_goes_out_as_a_message_to_the_group_once_the_owner_says_so(self):
        self.begin("咨询怎么改价", task_type="consultation")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback", "HLJ_DEEP_WEBHOOK_URL": "https://example.invalid/deep"}
        out = self.rule()
        # The ruling is carried on by the flow: what takes no questions stands aside, and the message waits for the owner.
        self.assertEqual((out["decided"]["status"], out["decided"]["below"], out["state"]["state"]), ("flow", ["fixer", "outwebhook", "outspec", "outgitlab"], "needs_you"))
        self.assertEqual(self.below(), {"fixer": "skipped", "outwebhook": "running", "outspec": "skipped", "outgitlab": "skipped"})
        self.assertIn("这里不接", botstore.links(self.db, number=self.number, bot_id="fixer")[0]["report"]["note"])
        ask = self.asked()
        self.assertEqual((ask["kind"], ask["bot_id"], ask["question"], ask["options"]), ("push_confirm", "glm54", "把给同事的回复推送到群吗？", ["推送", "不推送"]))
        self.assertEqual(self.pushes(), [("webhook", "draft")])
        self.assertIn("把给同事的回复推送到群吗？", self.item()["wait_event"])
        # The card is in the judge's chat, where the ruling was.
        card = [row for row in botstore.journal(self.db, botstore.item_chat_id("glm54", self.number)) if row["kind"] == "card"][-1]
        self.assertEqual(card["body"], {"card": "ask", "ask": ask["id"]})
        sent = self.sent_by(lambda: setattr(self, "answered", botflow.answer_push(self.config, ask["id"], 0)))
        self.assertEqual(sent, [("https://example.invalid/feedback", "已经定位到原因，正在处理。")])
        self.assertEqual((self.answered["ok"], self.answered["status"], self.item()["status"]), (True, "done", "done"))
        self.assertEqual(self.pushes(), [("webhook", "sent")])
        self.assertEqual(self.below()["outwebhook"], "done")
        self.assertEqual(self.item()["close_note"], "群消息：已发送")
        # How it ended is on the item's timeline; a way out that took no part leaves no line there, only on its own row.
        self.assertEqual([event["data"] for event in botstore.events(self.db, self.number, kinds=["outlet"])], [{"outlet": "outwebhook", "way": "webhook", "did": "sent", "note": "已发送", "status": "done"}])
        # The page is told what came out.
        self.assertEqual([(o["id"], o["state"], o["label"]) for o in self.detail()["outlets"]], [("outwebhook", "done", "已完成"), ("outspec", "skipped", "未参与"), ("outgitlab", "skipped", "未参与")])
        self.assertEqual([line["line"] for line in self.detail()["timeline"] if line["kind"] == "outlet"], ["群消息：已发送"])

    def test_a_shortfall_of_our_own_stops_at_the_ways_out_and_asks_nobody(self):
        self.begin("客资查不到", task_type="consultation")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback"}
        sent = self.sent_by(lambda: self.rule(
            insufficient=True, tool_blocked=True,
            missing=[{"kind": "工具不可用", "what": "数仓", "how": "配置 HLJ_DWS_HOST、HLJ_DWS_USER、HLJ_DWS_PASSWORD"}],
        ))
        # Nothing is sent, nobody is asked, and the item waits with its owner until the source is fixed.
        self.assertEqual(sent, [])
        self.assertEqual(self.below(), {"fixer": "skipped", "outwebhook": "skipped", "outspec": "skipped", "outgitlab": "skipped"})
        self.assertEqual((botstore.asks(self.db, item_number=self.number), self.pushes()), ([], []))
        self.assertEqual(self.item()["status"], "needs_you")
        self.assertIn("数仓", self.item()["wait_event"])

    def test_a_shortfall_of_our_own_is_never_pushed_as_a_question_to_the_group(self):
        # An item made before flows were written down: under the judge there is nothing, and the two drafts used to be pushed.
        botstore.set_item(self.db, self.number, context={"flow": None})
        row = botstore.links(self.db, number=self.number, bot_id="glm54")[0]
        verdict = {**VERDICT, "insufficient": True, "tool_blocked": True, "missing": [{"kind": "工具不可用", "what": "数仓", "how": "配置连接"}]}
        botstore.set_link(self.db, self.number, "glm54", "judge", row["chat_id"], "done", verdict)
        botstore.set_item(self.db, self.number, context={"drafts": verdict["drafts"], "verdict": verdict})
        sent = self.sent_by(lambda: botflow.decide_push(self.config, self.number, verdict, judge="glm54"))
        self.assertEqual(sent, [])
        self.assertEqual((self.pushes(), self.item()["status"]), ([], "needs_you"))
        self.assertIn("数仓", self.item()["wait_event"])

    def test_a_ruling_without_a_repo_is_handed_back_to_the_judge(self):
        out = self.rule()
        self.assertEqual((out["decided"]["status"], out["state"]["state"]), ("flow", "judging"))
        # What the ruling set going below the judge is forgotten, and the judge has the reason in its chat.
        self.assertEqual(self.below(), {})
        self.assertEqual(self.states()[catalog.JUDGE], "running")
        self.assertEqual((botstore.asks(self.db, item_number=self.number), self.pushes()), ([], []))
        self.assertEqual([event["data"]["time"] for event in botstore.events(self.db, self.number, kinds=["reask"])], [1])
        said = [row for row in botstore.journal(self.db, botstore.item_chat_id(catalog.JUDGE, self.number)) if row["kind"] == "message"][-1]["body"]["text"]
        self.assertIn("裁定没有写 repo", said)
        # A ruling that names the repository walks the flow again, and this time nothing is handed back.
        again = self.rule(repo="limao/order")
        self.assertEqual(len(botstore.events(self.db, self.number, kinds=["reask"])), 1)
        self.assertEqual(self.below()["outgitlab"], "failed")
        self.assertIn("GITLAB_TOKEN", self.item()["wait_event"])
        self.assertEqual(again["state"]["state"], "needs_you")

    def test_a_judge_is_asked_five_times_and_then_the_item_stops_with_its_owner(self):
        for _ in range(botflow.MAX_REASKS):
            self.assertEqual(self.rule()["state"]["state"], "judging")
        self.assertEqual(len(botstore.events(self.db, self.number, kinds=["reask"])), botflow.MAX_REASKS)
        out = self.rule()
        self.assertEqual(out["state"]["state"], "needs_you")
        self.assertEqual(self.below()["outgitlab"], "failed")
        self.assertIn("裁定没有写 repo", self.item()["wait_event"])

    def test_a_way_out_waiting_for_the_owner_is_not_swept_as_a_crashed_turn(self):
        self.begin("咨询怎么改价", task_type="consultation")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback", "HLJ_DEEP_WEBHOOK_URL": "https://example.invalid/deep"}
        self.rule()
        ask = self.asked()
        with sqlite3.connect(self.db) as raw:
            raw.execute("UPDATE item_links SET dispatch_at = ? WHERE item_number = ? AND bot_id = 'outwebhook'", ((datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat(), self.number))
        # Long after the grace period it still waits: it has no turn, and the owner may answer when they like.
        bothost._close_links_without_turn(self.config, self.db)
        self.assertEqual((self.below()["outwebhook"], self.item()["status"]), ("running", "needs_you"))
        self.assertEqual(self.detail()["outlets"][0]["label"], "待确认")
        # One left at work with no question open has lost its delivery: it is swept like any other link.
        with sqlite3.connect(self.db) as raw:
            raw.execute("UPDATE asks SET status = 'answered' WHERE id = ?", (ask["id"],))
        bothost._close_links_without_turn(self.config, self.db)
        self.assertEqual((self.below()["outwebhook"], botstore.links(self.db, number=self.number, bot_id="outwebhook")[0]["error_code"]), ("failed", "BOT_CRASHED"))

    def test_two_ways_out_of_one_kind_ask_one_after_another_and_each_sends_to_its_own_robot(self):
        drawn = botgraph.save(self.config, {
            "nodes": botgraph.load(self.config)["nodes"] + [{"id": "webhook-2", "outlet": "webhook", "types": ["consultation"], "settings": {"env": "HLJ_DEEP_WEBHOOK_URL"}}],
            "edges": botgraph.load(self.config)["edges"] + [{"from": catalog.JUDGE, "to": "webhook-2"}],
        })
        self.assertEqual(drawn[1], [])
        self.begin("咨询怎么改价", task_type="consultation")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback", "HLJ_DEEP_WEBHOOK_URL": "https://example.invalid/deep"}
        out = self.rule()
        # Both group ways out take this item, and each holds its own question for the owner.
        self.assertEqual(out["state"]["state"], "needs_you")
        asks = botstore.asks(self.db, item_number=self.number, status="open")
        self.assertEqual(len(asks), 2)
        self.assertEqual((self.states()["outwebhook"], self.states()["webhook-2"]), ("running", "running"))
        first, second = asks[0], asks[1]
        self.assertEqual(self.sent_by(lambda: botflow.answer_push(self.config, first["id"], 0)), [("https://example.invalid/feedback", "已经定位到原因，正在处理。")])
        # One answered, the other still holds the item with its owner.
        self.assertEqual((self.states()["outwebhook"], self.states()["webhook-2"], self.item()["status"]), ("done", "running", "needs_you"))
        self.assertEqual(self.sent_by(lambda: botflow.answer_push(self.config, second["id"], 0)), [("https://example.invalid/deep", "已经定位到原因，正在处理。")])
        self.assertEqual((self.states()["webhook-2"], self.item()["status"]), ("done", "done"))
        self.assertEqual(self.item()["close_note"], "群消息：已发送、群消息：已发送")
        self.assertEqual([(o["id"], o["state"]) for o in self.detail()["outlets"]], [("outwebhook", "done"), ("outspec", "skipped"), ("webhook-2", "done"), ("outgitlab", "skipped")])

    def test_declining_leaves_the_message_unsent_and_ends_the_item(self):
        self.begin("咨询怎么改价", task_type="consultation")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback"}
        self.rule()
        ask = self.asked()
        with mock.patch.object(botflow, "send_webhook", lambda *args: self.fail("不该发送")):
            answered = botflow.answer_push(self.config, ask["id"], 1)
        self.assertEqual((answered["ok"], answered["status"]), (True, "done"))
        self.assertEqual(self.below()["outwebhook"], "skipped")
        self.assertEqual(self.item()["close_note"], "主人选择不推送")
        # The delivery that was asked about is recorded as dropped, with why; a card is answered once.
        push = botstore.pushes(self.db, self.number)[0]
        self.assertEqual((push["status"], push["result"]), ("skipped", {"reason": "主人选择不推送"}))
        self.assertFalse(botflow.answer_push(self.config, ask["id"], 0)["ok"])

    def test_with_the_setting_at_off_nothing_is_asked_and_at_auto_it_leaves_at_once(self):
        self.begin("咨询怎么改价", task_type="consultation")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback"}
        self.config["bot_push"] = "off"
        with mock.patch.object(botflow, "send_webhook", lambda *args: self.fail("不该发送")):
            out = self.rule()
        self.assertEqual((out["state"]["state"], botstore.asks(self.db, item_number=self.number), self.pushes()), ("done", [], [("webhook", "skipped")]))
        self.assertEqual((self.below()["outwebhook"], self.item()["close_note"]), ("skipped", "推送设置是 off，按设置没有做"))
        # At auto the message leaves as soon as the judge has ruled, and nobody is asked.
        self.begin("咨询怎么改价", task_type="consultation")
        self.config["bot_push"] = "auto"
        sent = self.sent_by(self.rule)
        self.assertEqual([content for _url, content in sent], ["已经定位到原因，正在处理。"])
        self.assertEqual((botstore.asks(self.db, item_number=self.number), self.item()["status"]), ([], "done"))

    def test_a_group_robot_that_is_not_configured_stops_the_item_with_its_owner_and_says_which_variable(self):
        self.begin("咨询怎么改价", task_type="consultation")
        out = self.rule()
        self.assertEqual(out["state"]["state"], "needs_you")
        self.assertEqual((self.item()["status"], self.item()["wait_event"]), ("needs_you", "出口「群消息」 没走通：没有配置群机器人地址（HLJ_FEEDBACK_WEBHOOK_URL）。"))
        row = botstore.links(self.db, number=self.number, bot_id="outwebhook")[0]
        self.assertEqual((row["state"], row["error_code"], row["report"]["note"]), ("failed", "OUTLET_NOT_CONFIGURED", "没有配置群机器人地址（HLJ_FEEDBACK_WEBHOOK_URL）。"))
        self.assertEqual((botstore.asks(self.db, item_number=self.number), self.pushes()[0]), ([], ("webhook", "failed")))
        self.assertEqual(botstore.pushes(self.db, self.number)[0]["result"], {"result": "没有配置群机器人地址（HLJ_FEEDBACK_WEBHOOK_URL）。"})
        # Once the address is there, a retry delivers it.
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback"}
        self.config["bot_push"] = "auto"
        self.assertEqual([content for _url, content in self.sent_by(lambda: botflow.retry(self.config, self.number))], ["已经定位到原因，正在处理。"])
        self.assertEqual((self.below()["outwebhook"], self.item()["status"]), ("done", "done"))

    def test_the_way_out_may_be_told_to_use_the_other_groups_robot(self):
        flow = botgraph.load(self.config)
        flow["nodes"] = [{**node, **({"settings": {"env": "HLJ_DEEP_WEBHOOK_URL"}} if node["id"] == "outwebhook" else {})} for node in flow["nodes"]]
        self.assertEqual(botgraph.save(self.config, flow)[1], [])
        self.begin("咨询怎么改价", task_type="consultation")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback", "HLJ_DEEP_WEBHOOK_URL": "https://example.invalid/deep"}
        self.config["bot_push"] = "auto"
        self.assertEqual([url for url, _content in self.sent_by(self.rule)], ["https://example.invalid/deep"])

    def test_a_wish_is_written_down_as_a_specification_without_anyone_being_asked(self):
        self.begin("想要导出报表", task_type="requirement")
        spec = "# 导出报表\n\n## 背景\n财务每天要手工拼。\n\n## 要做成什么\n一键导出。\n\n## 验收标准\n导出的行数和对得上。"
        self.assertEqual(self.rule(spec=spec)["state"]["state"], "done")
        path = botflow._spec_path(self.config, self.number)
        # With the item's own files, closed to all but the owner.
        self.assertEqual((path, path.read_text(encoding="utf-8"), path.stat().st_mode & 0o777), (Path(self.config["items_root"]) / str(self.number) / "spec.md", spec, 0o600))
        self.assertEqual(self.below(), {"fixer": "skipped", "outwebhook": "skipped", "outspec": "done", "outgitlab": "skipped"})
        self.assertEqual((botstore.asks(self.db, item_number=self.number), self.item()["close_note"]), ([], "spec.md：已写入 spec.md"))
        # What the page is given: the kind of item, the way out, done, and the specification itself.
        detail = self.detail()
        self.assertEqual((detail["task_type"], detail["task_label"], detail["delivered"], detail["verdict"]["spec"]), ("requirement", "需求", True, spec))
        self.assertEqual([(o["id"], o["way"], o["state"]) for o in detail["outlets"]], [("outwebhook", "webhook", "skipped"), ("outspec", "spec", "done"), ("outgitlab", "gitlab", "skipped")])
        # The page is told where the file is.
        self.assertEqual([o["result"]["path"] for o in detail["outlets"] if o["way"] == "spec"], [str(path)])
        self.assertEqual([(line["line"], line["data"]["status"]) for line in detail["timeline"] if line["kind"] == "outlet"], [("spec.md：已写入 spec.md", "done")])

    def test_a_ruling_with_no_specification_for_a_wish_writes_nothing_and_leaves_the_item_with_its_owner(self):
        self.begin("想要导出报表", task_type="requirement")
        # The judge has already been asked five times on this item, so this ruling is not handed back any more.
        for time in range(1, botflow.MAX_REASKS + 1):
            botstore.add_event(self.db, self.number, "reask", {"kind": "flow", "bot": catalog.JUDGE}, {"reason": "裁定里没有 spec", "time": time})
        self.rule(spec="")
        self.assertEqual((self.item()["status"], self.item()["wait_event"], self.below()["outspec"]), ("needs_you", "出口「spec.md」 没走通：裁定里没有 spec，没有可写的需求说明。", "failed"))
        self.assertFalse(botflow._spec_path(self.config, self.number).exists())

    def test_a_ruling_with_nothing_settled_goes_nowhere_that_changes_anything(self):
        snapshot(self.tmp)
        self.config["values"] = {**self.config["values"], "GITLAB_TOKEN": "glpat-not-a-real-token-0000"}
        out = self.rule(repo="limao/order", insufficient=True, missing=[{"kind": "标识符对不上", "what": "客资 ID", "how": "请提问人提供"}])
        self.assertEqual(out["state"]["state"], "needs_you")
        self.assertEqual(self.below(), {"fixer": "skipped", "outwebhook": "skipped", "outspec": "skipped", "outgitlab": "skipped"})
        self.assertEqual(self.item()["wait_event"], "裁定是资料不足：缺 客资 ID，这件事没有往下走，也没有送出去。补上资料后让裁判重新裁定。")
        self.assertNotIn("work", self.item()["context"])
        self.assertFalse(botfix.work_dir(self.config, self.number).exists())
        # For a question, the reply to the colleague still goes out when the owner says so: it is how what is missing gets asked for.
        self.begin("客资查不到", task_type="consultation")
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback"}
        self.rule(insufficient=True, missing=[{"kind": "标识符对不上", "what": "客资 ID", "how": "请提问人提供"}])
        self.assertEqual(self.below(), {"fixer": "skipped", "outwebhook": "running", "outspec": "skipped", "outgitlab": "skipped"})
        self.assertEqual(self.asked()["question"], "把给同事的回复推送到群吗？")

    def test_with_no_repository_in_the_ruling_nothing_is_fixed_and_nothing_is_merged(self):
        # The judge has already been asked five times on this item, so this ruling is not handed back any more.
        for time in range(1, botflow.MAX_REASKS + 1):
            botstore.add_event(self.db, self.number, "reask", {"kind": "flow", "bot": catalog.JUDGE}, {"reason": "裁定没有写 repo", "time": time})
        self.rule()
        self.assertEqual(self.below(), {"fixer": "skipped", "outwebhook": "skipped", "outspec": "skipped", "outgitlab": "failed"})
        self.assertEqual(self.item()["wait_event"], "出口「GitLab MR」 没走通：裁定没有写 repo，没有指到代码仓库，没有东西可以提合并请求。")
        self.assertEqual([event["data"] for event in botstore.events(self.db, self.number, kinds=["work"])], [{"status": "skipped", "note": "裁定里没有写 repo，没有做修复"}])
        # What it stopped on is written on the item, so that the ruling can be given back without anybody pressing anything.
        self.assertEqual((self.item()["context"] or {}).get("stop"),
                         {"code": "OUTLET_NO_REPO", "reason": "出口「GitLab MR」 没走通：裁定没有写 repo，没有指到代码仓库，没有东西可以提合并请求。"})

    def test_an_item_made_before_flows_were_written_down_still_goes_the_old_way(self):
        botstore.set_item(self.db, self.number, context={"flow": None})
        row = botstore.links(self.db, number=self.number, bot_id="glm54")[0]
        botstore.set_link(self.db, self.number, "glm54", "judge", row["chat_id"], "done", VERDICT)
        # Under the judge there is nothing: the two drafts wait for the owner as they always did, and no fixer or way out is visited.
        self.assertEqual(botflow.decide_push(self.config, self.number, VERDICT, judge="glm54")["status"], "ask")
        self.assertEqual(sorted(self.states()), ["ds", "glm", "glm54", "qwen"])
        with mock.patch.object(botflow, "send_webhook", lambda *args: self.fail("不该发送")):
            self.assertEqual(botflow.answer_push(self.config, self.asked()["id"], 1)["status"], "skipped")

    def test_a_bot_said_to_take_one_kind_only_stands_aside_for_the_others(self):
        botgraph.save(self.config, {"nodes": [{"id": "m4"}, {"id": "qwen"}, {"id": "glm", "types": ["debug"]}, {"id": "glm54"}],
                                     "edges": [{"from": a, "to": b} for a, b in (("m4", "qwen"), ("m4", "glm"), ("qwen", "glm54"), ("glm", "glm54"))]})
        with mock.patch.object(botflow.bothost, "start", STARTED):
            later = start_item(self.config, "怎么改价")
            botstore.set_item(self.db, later, task_type="consultation")
            self.assertEqual([entry.get("skipped") for entry in botflow.dispatch(self.config, later)], [None, True])
        row = botstore.links(self.db, number=later, bot_id="glm")[0]
        self.assertEqual((row["state"], row["report"]), ("skipped", {"note": "这件事是使用咨询类事项，这里不接"}))
        self.assertEqual(botstore.journal(self.db, row["chat_id"])[0]["body"]["text"], "这件事是使用咨询类事项，这里不接，没有参与。")
        # The judge waits for nobody that stood aside, and is told whose report is missing.
        link = botstore.links(self.db, number=later, bot_id="qwen")[0]
        with mock.patch.object(botflow.bothost, "start", STARTED):
            botstore.set_link(self.db, later, "qwen", "locator", link["chat_id"], "done", {"root_cause": "-", "summary": "改价在设置里"})
            self.assertEqual(botflow.converge(self.config, later)["state"], "judging")
        said = botstore.journal(self.db, botstore.item_chat_id("glm54", later))[0]["body"]["text"]
        self.assertTrue(said.startswith("上游的 GLM 不接这类事项，没有参与，他们的报告不在下面。上游的一份报告都交了。"), said)

    def test_when_no_way_out_takes_the_items_kind_the_owner_is_told(self):
        botgraph.save(self.config, {"nodes": [{"id": "m4"}, {"id": "qwen"}, {"id": "glm54"}, {"id": "outgitlab", "types": ["debug"]}],
                                     "edges": [{"from": a, "to": b} for a, b in (("m4", "qwen"), ("qwen", "glm54"), ("glm54", "outgitlab"))]})
        with mock.patch.object(botflow.bothost, "start", STARTED):
            later = start_item(self.config, "怎么改价")
            botstore.set_item(self.db, later, task_type="consultation")
            botflow.dispatch(self.config, later)
            link = botstore.links(self.db, number=later, bot_id="qwen")[0]
            botstore.set_link(self.db, later, "qwen", "locator", link["chat_id"], "done", {"root_cause": "-", "summary": "改价在设置里"})
            botflow.converge(self.config, later)
            judge = botstore.links(self.db, number=later, bot_id="glm54")[0]
            botstore.set_link(self.db, later, "glm54", "judge", judge["chat_id"], "done", VERDICT)
            self.assertEqual(botflow.decide_push(self.config, later, VERDICT, judge="glm54")["status"], "flow")
            self.assertEqual(botflow.converge(self.config, later)["state"], "needs_you")
        self.assertEqual(botstore.item(self.db, later)["wait_event"], "流程里的出口都不接使用咨询类事项，这件事没有送出去。给出口加上这类事项，或者改这件事的类型。")
        self.assertEqual(botstore.asks(self.db, item_number=later), [])
        # Nothing was delivered, so the group is told the item could not go on.
        self.assertEqual([(push["target"], push["status"], push["result"]["reason"]) for push in botstore.pushes(self.db, later)], [("webhook", "failed", "no_outlet")])


class AlwaysOutTests(RuledCase):
    """With the setting as it now stands nothing waits for the owner: ways out send at once, and whatever cannot go on
    is said in the group, once for each reason on an item."""

    def setUp(self) -> None:
        super().setUp()
        self.config["bot_push"] = "auto"
        self.config["values"] = {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/feedback"}
        self.sent: list[tuple[str, str]] = []
        patcher = mock.patch.object(botflow, "send_webhook", lambda url, content: (self.sent.append((url, content)), (True, "已发送"))[1])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_question_goes_out_to_the_group_without_anyone_being_asked(self):
        self.begin("咨询怎么改价", task_type="consultation")
        self.rule()
        self.assertEqual(self.sent, [("https://example.invalid/feedback", "已经定位到原因，正在处理。")])
        self.assertEqual((botstore.asks(self.db, item_number=self.number), self.item()["status"]), ([], "done"))

    def test_when_the_evidence_fell_short_the_group_is_asked_for_what_is_missing(self):
        self.rule(insufficient=True, missing=[{"kind": "标识符对不上", "what": "客资 ID", "how": "请提问人提供"}])
        self.assertEqual([url for url, _content in self.sent], ["https://example.invalid/feedback"])
        self.assertIn("客资 ID", self.sent[0][1])
        self.assertIn("请提问人提供", self.sent[0][1])
        self.assertEqual(self.item()["status"], "needs_you")

    def test_a_step_that_failed_is_said_in_the_group_once_and_without_how_the_team_works(self):
        row = botstore.links(self.db, number=self.number, bot_id="qwen")[0]
        with mock.patch.object(botflow.bothost, "start", STARTED):
            botstore.set_link(self.db, self.number, "qwen", "locator", row["chat_id"], "failed", error_code="MODEL_NO_QUOTA")
            botflow.converge(self.config, self.number)
            botflow.converge(self.config, self.number)
        self.assertEqual(len(self.sent), 1)
        content = self.sent[0][1]
        self.assertIn("门店下不了单", content)
        for word in ("qwen", "Qwen", "MODEL_NO_QUOTA", "HLJ_", "bot"):
            self.assertNotIn(word, content)
        self.assertEqual(self.item()["status"], "needs_you")

    def test_a_way_out_that_could_not_deliver_is_said_in_the_group(self):
        self.begin("咨询怎么改价", task_type="consultation")
        self.config["values"] = {"HLJ_DEEP_WEBHOOK_URL": "https://example.invalid/deep"}
        self.rule()
        # The way out uses the address its own settings name, which is not there; the group is told through the one that is.
        self.assertEqual([url for url, _content in self.sent], ["https://example.invalid/deep"])
        self.assertIn("咨询怎么改价", self.sent[0][1])
        self.assertEqual(self.item()["status"], "needs_you")


class FixFlowTests(RuledCase):
    """A bug goes down through the fixer, in a copy of its repository, and comes out as a merge request."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = snapshot(self.tmp)
        self.config["values"] = {**self.config["values"], "GITLAB_TOKEN": "glpat-not-a-real-token-0000"}
        self.rule(repo="limao/order")

    def work(self) -> str:
        return str(self.item()["context"]["work"]["work"])

    def fix_turn(self, *calls: Any, words: str = "修复交了。") -> FakeModel:
        """The fixer's turn, with the model answering what the test wrote."""
        turn = next(row for row in botstore.turns(self.db, statuses=("queued",)) if row["bot_id"] == "fixer" and row["item_number"] == self.number)
        model = FakeModel(*calls, {"role": "assistant", "content": words})
        with mock.patch.object(botmodel, "complete", model):
            botrun.run_turn(self.config, botstore.claim_turn(self.db, turn["id"], 4242))
        return model

    def fixed(self) -> FakeModel:
        return self.fix_turn(
            tool_call("fix_read", path="src/Submit.java"),
            tool_call("fix_edit", path="src/Submit.java", old="int timeout = 3;", new="int timeout = 30;"),
            tool_call("fix_write", path="src/Retry.java", content="public class Retry {\n}\n"),
            tool_call("submit_fix", summary="把超时从 3 秒改成 30 秒，并在提交前重试一次。", tests="没有跑"),
        )

    def opened(self) -> list[dict[str, Any]]:
        """The owner says yes to the merge request; what comes back is what was then asked of GitLab."""
        calls: list[dict[str, Any]] = []

        def fake(config: Any, project: str, target: str, source: str, title: str, description: str, actions: list[dict]) -> dict[str, Any]:
            calls.append({"project": project, "target": target, "source": source, "title": title, "description": description, "actions": actions})
            return {"url": f"https://git.example.test/{project}/merge_requests/{len(calls) + 6}", "iid": len(calls) + 6, "branch": source, "project": project}

        with mock.patch.object(botflow.botgitlab, "open_merge", fake):
            self.assertTrue(botflow.answer_push(self.config, self.asked()["id"], 0)["ok"])
        self.opened_ask = calls[-1]
        return calls

    def test_the_fix_goes_to_gitlab_as_one_commit_on_its_own_branch_and_a_merge_request(self):
        model = self.fixed()
        self.assertEqual(model.calls[0]["tools"], ["fix_read", "fix_edit", "fix_write", "fix_diff", "submit_fix", "ask_owner"])
        number, work = self.number, self.item()["context"]["work"]
        fix = self.item()["context"]["fix"]
        # Tracked files that changed come before new ones, as git lists them.
        self.assertEqual(fix, {"summary": "把超时从 3 秒改成 30 秒，并在提交前重试一次。", "tests": "没有跑",
                               "files": [{"path": "src/Submit.java", "status": "modified"}, {"path": "src/Retry.java", "status": "added"}]})
        self.assertEqual([event["data"] for event in botstore.events(self.db, number, kinds=["fix"])], [fix])
        # With the fix handed in, the merge request is the next thing, and it waits for the owner.
        self.assertEqual(self.below(), {"fixer": "done", "outwebhook": "skipped", "outspec": "skipped", "outgitlab": "running"})
        ask = self.asked()
        self.assertEqual((ask["question"], ask["options"]), ("在 GitLab 上建合并请求吗？limao/order，2 个文件，目标分支 master", ["创建 MR", "不创建"]))
        self.assertEqual(self.pushes(), [("gitlab", "draft")])
        self.assertEqual(len(self.opened()), 1)
        asked = self.opened_ask
        self.assertEqual((asked["project"], asked["target"], asked["source"], asked["title"]), ("limao/order", "master", f"hlj/fix-{number}", f"#{number} 门店下不了单"))
        self.assertEqual(asked["actions"], [
            {"action": "update", "file_path": "src/Submit.java", "content": "public class Submit {\n    int timeout = 30;\n}\n"},
            {"action": "create", "file_path": "src/Retry.java", "content": "public class Retry {\n}\n"},
        ])
        self.assertEqual(
            asked["description"],
            "把超时从 3 秒改成 30 秒，并在提交前重试一次。\n\n## 裁定\n下单接口超时未重试\n\n日志里有超时\n\n## 验证\n没有跑\n\n由 HLJ 小队提交，没有跑测试。",
        )
        # The item ends with the merge request's address on it, and the copy has done its work.
        self.assertEqual((self.item()["status"], self.item()["close_note"]), ("done", "GitLab MR：合并请求已创建"))
        row = botstore.links(self.db, number=number, bot_id="outgitlab")[0]
        self.assertEqual((row["state"], row["report"]), ("done", {"did": "opened", "url": "https://git.example.test/limao/order/merge_requests/7", "iid": 7, "branch": f"hlj/fix-{number}", "project": "limao/order", "note": "合并请求已创建"}))
        self.assertEqual(self.pushes(), [("gitlab", "sent")])
        self.assertFalse(Path(str(work["work"])).exists())
        self.assertNotIn(f"fix-{number}", git_at(self.repo, "worktree", "list", "--porcelain"))
        self.assertEqual((git_at(self.repo, "status", "--porcelain"), (self.repo / "src" / "Submit.java").read_text(encoding="utf-8")), ("", "public class Submit {\n    int timeout = 3;\n}\n"))
        # The page is given the fix, the copy and the merge request, and no path of this machine.
        detail = self.detail()
        self.assertEqual((detail["fixer"]["state"], detail["fixer"]["bot"], detail["fix"]["files"], detail["work"]), ("done", "fixer", fix["files"], {key: work[key] for key in ("repo", "branch", "commit")}))
        self.assertEqual([(o["way"], o["state"], o["result"].get("url")) for o in detail["outlets"] if o["state"] == "done"], [("gitlab", "done", "https://git.example.test/limao/order/merge_requests/7")])
        self.assertEqual((detail["delivered"], detail["task_label"]), (True, "排障"))
        self.assertNotIn(str(self.tmp), json.dumps(detail, ensure_ascii=False))

    def test_a_merge_request_gitlab_will_not_open_leaves_the_item_with_its_owner_the_copy_and_no_token(self):
        self.fixed()
        number, ask = self.number, self.asked()
        refusal = botflow.botgitlab.GitlabError("GITLAB_UNAUTHORIZED", "GitLab 不接受这个令牌，或者令牌没有权限。")
        with mock.patch.object(botflow.botgitlab, "open_merge", mock.Mock(side_effect=refusal)):
            self.assertFalse(botflow.answer_push(self.config, ask["id"], 0)["ok"])
        item = self.item()
        self.assertEqual((item["status"], item["wait_event"]), ("needs_you", "出口「GitLab MR」 没走通：GitLab 不接受这个令牌，或者令牌没有权限。"))
        # What went to GitLab is on its own row; the group was told as well, through a robot this home has not configured.
        self.assertEqual([(target, status) for target, status in self.pushes() if target == "gitlab"], [("gitlab", "failed")])
        self.assertIn(("webhook", "failed"), self.pushes())
        # The copy stays until the merge request is open: another try needs it.
        self.assertTrue(Path(self.work()).exists())
        # Nothing kept about the item holds the token.
        kept = json.dumps(
            [item, botstore.events(self.db, number), botstore.links(self.db, number=number), botstore.pushes(self.db, number), botstore.asks(self.db, item_number=number, status=None)]
            + [botstore.journal(self.db, row["chat_id"]) for row in botstore.links(self.db, number=number)], ensure_ascii=False, default=str,
        )
        self.assertNotIn("glpat-not-a-real-token-0000", kept)
        self.assertIn("GITLAB_UNAUTHORIZED", kept)
        # A retry asks again, and this time it goes through.
        with mock.patch.object(botflow.bothost, "start", STARTED):
            self.assertEqual([entry["role"] for entry in botflow.retry(self.config, number)["started"]], ["outlet"])
        self.assertEqual(self.asked()["question"], "在 GitLab 上建合并请求吗？limao/order，2 个文件，目标分支 master")
        self.assertEqual(len(self.opened()), 1)
        self.assertEqual((self.item()["status"], [(target, status) for target, status in self.pushes() if target == "gitlab"]), ("done", [("gitlab", "failed"), ("gitlab", "sent")]))

    def test_without_a_token_the_owner_is_not_asked_for_a_merge_request_and_nothing_is_sent(self):
        self.config["values"] = {name: value for name, value in self.config["values"].items() if name != "GITLAB_TOKEN"}
        with mock.patch.object(botflow.botgitlab, "_send", mock.Mock(side_effect=AssertionError("不该发请求"))):
            self.fixed()
        # The owner is not asked to say yes to something that cannot be done; they are told what is missing instead.
        self.assertEqual((botstore.asks(self.db, item_number=self.number), self.pushes()[0]), ([], ("gitlab", "failed")))
        self.assertEqual(self.item()["wait_event"], "出口「GitLab MR」 没走通：没有配置 GITLAB_TOKEN，无法提交到 GitLab。")
        self.assertEqual(botstore.links(self.db, number=self.number, bot_id="outgitlab")[0]["error_code"], "GITLAB_NO_TOKEN")

    def test_a_merge_request_straight_from_the_ruling_carries_the_report_and_no_fix(self):
        flow = botgraph.load(self.config)
        flow["nodes"] = [node for node in flow["nodes"] if node["id"] != "fixer"]
        flow["edges"] = [edge for edge in flow["edges"] if "fixer" not in (edge["from"], edge["to"])]
        self.assertEqual(botgraph.save(self.config, flow)[1], [])
        self.begin()
        self.rule(repo="limao/order")
        self.assertEqual(self.below(), {"outwebhook": "skipped", "outspec": "skipped", "outgitlab": "running"})
        self.assertNotIn("work", self.item()["context"])
        self.assertEqual(len(self.opened()), 1)
        asked = self.opened_ask
        self.assertEqual(asked["actions"], [{"action": "create", "file_path": f"hlj-reports/{self.number}.md", "content": "order/Submit.java 超时后没有重试"}])
        self.assertEqual((asked["description"], asked["source"]), ("这次只带了定位报告，没有修复。\n\norder/Submit.java 超时后没有重试", f"hlj/fix-{self.number}"))

    def test_the_way_out_may_be_told_which_branch_to_merge_into(self):
        flow = botgraph.load(self.config)
        flow["nodes"] = [{**node, **({"settings": {"branch": "release/2.0"}} if node["id"] == "outgitlab" else {})} for node in flow["nodes"]]
        self.assertEqual(botgraph.save(self.config, flow)[1], [])
        self.begin()
        self.rule(repo="limao/order")
        self.fixed()
        self.assertIn("目标分支 release/2.0", self.asked()["question"])
        self.assertEqual(len(self.opened()), 1)
        self.assertEqual(self.opened_ask["target"], "release/2.0")

    def test_a_fixer_that_hands_in_no_fix_fails_its_link_and_a_retry_gives_it_a_fresh_copy(self):
        self.fix_turn(tool_call("fix_read", path="src/Submit.java"))
        row = botstore.links(self.db, number=self.number, bot_id="fixer")[0]
        self.assertEqual((row["state"], row["error_code"]), ("failed", "BOT_NO_FIX"))
        self.assertEqual(self.item()["wait_event"], "Fixer 没能交修复（BOT_NO_FIX）")
        self.assertNotIn("outgitlab", self.states())
        with mock.patch.object(botflow.bothost, "start", STARTED):
            self.assertTrue(botflow.retry(self.config, self.number)["ok"])
        self.assertEqual(self.states()["fixer"], "running")
        self.assertEqual([event["data"]["status"] for event in botstore.events(self.db, self.number, kinds=["work"])], ["ready", "ready"])
        self.assertEqual(git_at(Path(self.work()), "status", "--porcelain"), "")

    def test_a_fix_that_touches_a_file_that_is_not_text_is_refused_before_it_leaves(self):
        (Path(self.work()) / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
        model = self.fix_turn(tool_call("submit_fix", summary="换了图标"))
        self.assertIn("这些文件不是文本，或者太大了，带不进合并请求：logo.png", json.dumps(model.calls[-1], ensure_ascii=False))
        self.assertEqual((self.states()["fixer"], "fix" in self.item()["context"]), ("failed", False))

    def test_a_repository_that_is_not_in_the_snapshot_gives_the_fixer_nothing_to_work_in(self):
        self.begin()
        self.rule(repo="nope/missing")
        self.assertEqual(self.below()["fixer"], "skipped")
        self.assertIn("没有做成工作副本：代码快照里没有这个仓库：nope/missing", botstore.links(self.db, number=self.number, bot_id="fixer")[0]["report"]["note"])


class FixToolTests(Case):
    """The fixer's tools, on a working copy of their own: read, change and hand in, and nothing outside the copy."""

    def setUp(self) -> None:
        super().setUp()
        snapshot(self.tmp)
        self.number = start_item(self.config)
        self.work = botfix.prepare(self.config, self.number, "limao/order")["work"]
        self.item = botstore.set_item(self.db, self.number, context={"work": {"repo": "limao/order", "work": self.work}})
        self.box = bottools.Toolbox(self.config, team(self.config)["fixer"], "chat", "fixer", item=self.item)

    def file(self, name: str) -> Path:
        return Path(self.work) / name

    def test_a_file_is_read_with_its_line_numbers_and_changed_only_where_said(self):
        page = self.box.call("fix_read", {"path": "src/Submit.java"})
        self.assertEqual((page["ok"], page["text"], page["total"]), (True, "1: public class Submit {\n2:     int timeout = 3;\n3: }", 3))
        self.assertEqual(self.box.call("fix_edit", {"path": "src/Submit.java", "old": "int timeout = 3;", "new": "int timeout = 30;"}), {"ok": True, "path": "src/Submit.java", "bytes": len("public class Submit {\n    int timeout = 30;\n}\n".encode("utf-8")), "replaced": 1})
        self.assertEqual(self.file("src/Submit.java").read_text(encoding="utf-8"), "public class Submit {\n    int timeout = 30;\n}\n")
        # An edit that would land in two places, or in none, is refused rather than guessed at.
        self.assertTrue(self.box.call("fix_write", {"path": "src/Twice.java", "content": "a\na\n"})["ok"])
        self.assertIn("出现了 2 次", self.box.call("fix_edit", {"path": "src/Twice.java", "old": "a", "new": "x"})["error"])
        self.assertIn("没找到", self.box.call("fix_edit", {"path": "src/Submit.java", "old": "没有这一行", "new": "x"})["error"])
        self.assertFalse(self.box.finished)
        # What differs from the repository is shown as git shows it.
        diff = self.box.call("fix_diff", {})
        self.assertEqual(diff["files"], [{"path": "src/Submit.java", "status": "modified"}, {"path": "src/Twice.java", "status": "added"}])
        self.assertIn("-    int timeout = 3;\n+    int timeout = 30;", diff["diff"])

    def test_a_file_with_windows_line_ends_keeps_them_outside_the_edited_lines(self):
        self.file("src/Win.java").write_bytes("a\r\nb\r\nc\r\n".encode("utf-8"))
        # fix_read shows lines without their ends, so the model writes the old lines with plain newlines.
        self.assertEqual(self.box.call("fix_read", {"path": "src/Win.java"})["text"], "1: a\n2: b\n3: c")
        self.assertTrue(self.box.call("fix_edit", {"path": "src/Win.java", "old": "a\nb", "new": "x\ny"})["ok"])
        self.assertEqual(self.file("src/Win.java").read_bytes(), b"x\r\ny\r\nc\r\n")
        self.assertEqual(self.box.call("fix_diff", {})["files"], [{"path": "src/Win.java", "status": "added"}])

    def test_nothing_outside_the_copy_is_read_or_written(self):
        for path in (".git/config", "../README.md", "/etc/passwd", str(self.tmp / "repos" / "limao" / "order" / "README.md"), "", "src/../../README.md"):
            with self.subTest(path=path):
                self.assertFalse(self.box.call("fix_read", {"path": path})["ok"], path)
                self.assertFalse(self.box.call("fix_write", {"path": path, "content": "x"})["ok"], path)
        self.assertEqual((self.tmp / "repos" / "limao" / "order" / "README.md").read_text(encoding="utf-8"), "# order\n")
        self.assertEqual(git_at(self.tmp / "repos" / "limao" / "order", "status", "--porcelain"), "")

    def test_a_fix_is_handed_in_with_what_changed_and_ends_the_turn(self):
        refused = self.box.call("submit_fix", {"summary": "什么都没改"})
        self.assertEqual((refused["ok"], refused["error"]), (False, "工作副本里还没有改动。用 fix_edit 或 fix_write 改了再交。"))
        self.assertTrue(self.box.call("fix_write", {"path": "src/New.java", "content": "class New {\n}\n"})["ok"])
        (self.file("README.md")).unlink()
        done = self.box.call("submit_fix", {"summary": "加了一个类。"})
        self.assertEqual(done["fix"], {"summary": "加了一个类。", "tests": "没有跑测试", "files": [{"path": "README.md", "status": "deleted"}, {"path": "src/New.java", "status": "added"}]})
        self.assertTrue((self.box.finished, done["ok"])[1])
        row = botstore.links(self.db, number=self.number, bot_id="fixer")[0]
        self.assertEqual((row["state"], row["report"]), ("done", done["fix"]))

    def test_without_a_working_copy_the_tools_say_so(self):
        box = bottools.Toolbox(self.config, team(self.config)["fixer"], "chat", "fixer", item=botstore.item(self.db, self.number) | {"context": {}})
        for name in ("fix_read", "fix_edit", "fix_write", "fix_diff", "submit_fix"):
            with self.subTest(tool=name):
                self.assertEqual(box.call(name, {"path": "src/Submit.java", "summary": "x"}), {"ok": False, "error": "这件事没有工作副本。"})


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


class IntakeRuleTests(Case):
    """The collector is told it can look at the screen itself, and what it must not do there."""

    def test_the_collector_is_told_it_can_look_at_the_screen_itself(self):
        rule = botrun.RULES["intake"]
        self.assertNotIn("读不到无影云窗口", rule)
        for word in ("capture_screen", "run_command", "无影云", "企业微信", "主人贴给你的群消息", "make_item", "待核"):
            self.assertIn(word, rule)
        self.assertIn("只在需要看屏幕或点窗口时用 capture_screen，其余用 run_command", rule)
        self.assertIn("不得点开会话", rule)
        self.assertIn("不得输入", rule)
        self.assertIn("不得发送任何消息", rule)
        self.assertIn("除非主人在这一轮明确要求", rule)

    def test_the_collector_is_offered_the_two_new_tools_and_its_own(self):
        chat_id = botstore.home_chat_id("m4")
        box = self.box("m4", "intake", None, chat_id)
        self.assertEqual([spec["function"]["name"] for spec in box.specs()], ["capture_screen", "run_command", "make_item", "ask_owner"])
        messages = botrun.build_messages(self.config, team(self.config)["m4"], "intake", chat_id, None, team(self.config))
        self.assertIn("capture_screen", messages[0]["content"])
        self.assertIn("run_command", messages[0]["content"])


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

    def test_a_picture_the_collector_took_reaches_the_item_and_the_locator(self):
        chat_id = self.say_with_picture()
        looked_at = b"\x89PNG\r\n\x1a\n" + b"1" * 32

        def fake_tui(task, workdir, timeout=420, mcode_bin=""):
            Path(workdir).mkdir(parents=True, exist_ok=True)
            (Path(workdir) / "screen.png").write_bytes(looked_at)
            return {"ok": True, "state": "done", "seconds": 12.0, "result": {"summary": "企业微信左侧有 3 个未读会话", "screenshots": []}}

        # A machine with mcode: the picture is one its interface took.
        with mock.patch.object(bottools.botcli, "has_mcode", lambda mcode_bin="": True), \
                mock.patch.object(bottools.botcli, "run_tui", fake_tui), \
                mock.patch.object(botflow.bothost, "start", lambda config, turn_id: {"ok": True, "turn_id": turn_id}):
            box = self.box("m4", "intake", chat_id=chat_id)
            looked = box.call("capture_screen", {"task": "看企业微信左侧会话列表并截图"})
            made = box.call("make_item", {"title": "门店下不了单", "description": "企业微信里看到 3 个未读会话"})
        self.assertTrue(looked["ok"], looked)
        context = botstore.item(self.db, made["item"])["context"]
        self.assertEqual(len(context["screenshot_paths"]), 2)
        self.assertEqual(context["screenshot_paths"][0], str(self.picture))
        taken = Path(context["screenshot_paths"][1])
        self.assertEqual(taken.read_bytes(), looked_at)
        self.assertTrue(taken.resolve().is_relative_to((Path(self.config["data_dir"]) / "attachments").resolve()))
        self.assertEqual(context["screenshots"][0], "/api/files/uploads/abcdef123456/shot.png")
        self.assertEqual(context["screenshots"][1], looked["screenshots"][0])
        kinds = [part["type"] for part in self.pictures_in("locator", botstore.item(self.db, made["item"]))]
        self.assertEqual(kinds, ["text", "image_url", "image_url"])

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
