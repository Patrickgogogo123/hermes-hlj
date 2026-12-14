#!/usr/bin/env python3
"""The three-model localization, the WeCom window text and the pushed summary.

None of these may cost a task its result, so most of these tests are about
what happens when the extra signal fails.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from urllib import error as urlerror

ROOT = Path(__file__).resolve().parents[1]

REQUEST = {
    "task_type": "debug",
    "environment": "prod",
    "service": "order",
    "question": "订单 C33012184nODXv2 付款失败",
}
SUMMARY = "已判断为 bugfix，已经帮你联系研发处理。"
REPORT = (
    "线索：订单 C33012184nODXv2，11:51 付款失败。\n\n分类：bugfix\n\n"
    "当天故障时间线：11:40 支付服务重启，11:51 起回调没有到达。\n\n"
    "反证清单：查过支付服务当天时间线，没有其它发版。\n\n"
    "根因：支付回调没有到达。\n\n"
    "证据：日志显示订单 C33012184nODXv2 在 11:51 发起支付后没有回调。\n\n"
    "影响：仅该订单。\n\n建议：研发核实回调链路。\n\n置信度：0.8"
)
VALID_DEBUG_OUTPUT = f"===FEEDBACK===\n{SUMMARY}\n===REPORT===\n{REPORT}"

# Three fake platforms, so a test can tell which gateway a model was sent to.
PROVIDERS = {
    "dashscope": {"base_url": "https://dashscope.example/v1", "auth_env": "HLJ_TEST_DASHSCOPE_KEY"},
    "zhipu": {"base_url": "https://zhipu.example/v1", "auth_env": "HLJ_TEST_ZHIPU_KEY"},
    "minimax": {"base_url": "https://minimax.example/v1", "auth_env": "HLJ_TEST_MINIMAX_KEY"},
}
KEY_ENV = tuple(entry["auth_env"] for entry in PROVIDERS.values())


def load(relative: str) -> types.ModuleType:
    """Import a script from this repository under a throwaway module name."""
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_triage_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def answer(*places: tuple[str, str]) -> str:
    return json.dumps(
        {
            "candidates": [
                {"file": file, "symbol": symbol, "lines": "10-20", "confidence": 0.8, "reason": "日志里出现该方法"}
                for file, symbol in places
            ]
        },
        ensure_ascii=False,
    )


def judge(decision: str, insufficient: bool = False) -> str:
    return json.dumps(
        {"decision": decision, "confidence": 0.7, "insufficient": insufficient, "reason": "材料支持这个位置"},
        ensure_ascii=False,
    )


class LocalizationTest(unittest.TestCase):
    """Three vendors answer in parallel; a judge only speaks when they differ."""

    def setUp(self) -> None:
        self.triage = load("plugins/hlj-team/triage.py")
        self.calls: list[str] = []
        self.routes: list[tuple[str, str, str]] = []
        self.answers: dict[str, Any] = {}
        self.real_chat = self.triage.chat
        self.triage.chat = self._chat

    def tearDown(self) -> None:
        self.triage.chat = self.real_chat

    def _chat(self, base_url: str, api_key: str, model: str, messages: list[dict[str, str]],
              params: dict[str, Any] | None = None, timeout: int = 120) -> str:
        self.calls.append(model)
        self.routes.append((model, base_url, api_key))
        value = self.answers.get(model, answer(("order/PayCallback.java", "onCallback")))
        if isinstance(value, Exception):
            raise value
        return value

    def _run(self, **fields: Any) -> dict[str, Any]:
        return self.triage.run(
            {"request": dict(REQUEST)}, "证据：订单 C33012184nODXv2 没有回调",
            "https://dashscope.aliyuncs.com/compatible-mode/v1", "sk-testkey0123456789abcdef",
            **fields,
        )

    def test_three_models_naming_one_place_are_accepted_without_a_judge(self) -> None:
        record = self._run()
        self.assertEqual(record["status"], "agreed")
        self.assertEqual(record["top"]["count"], 3)
        self.assertEqual(record["judge"]["status"], "not_run")
        self.assertEqual(len(self.calls), 3)

    def test_two_of_three_naming_one_place_are_accepted_without_a_judge(self) -> None:
        self.answers["glm-5.3-flash"] = answer(("order/PayRetry.java", "retry"))
        record = self._run()
        self.assertEqual(record["status"], "majority")
        self.assertEqual(record["top"]["file"], "order/PayCallback.java")
        self.assertEqual(record["top"]["count"], 2)
        self.assertEqual(record["judge"]["status"], "not_run")
        self.assertNotIn("glm-5.4", self.calls)

    def test_a_three_way_split_goes_to_the_judge_once(self) -> None:
        self.answers["qwen3.8-flash"] = answer(("order/PayRetry.java", "retry"))
        self.answers["glm-5.3-flash"] = answer(("order/PayQuery.java", "query"))
        self.answers["glm-5.4"] = judge("A")
        record = self._run()
        self.assertEqual(record["status"], "judged")
        self.assertEqual(self.calls.count("glm-5.4"), 1)

    def test_a_majority_that_fails_the_checks_still_goes_to_the_judge(self) -> None:
        self.answers["glm-5.3-flash"] = answer(("order/PayRetry.java", "retry"))
        self.answers["glm-5.4"] = judge("A")
        with tempfile.TemporaryDirectory() as raw:
            record = self._run(repository_root=Path(raw))
        self.assertEqual(record["status"], "judged")
        self.assertEqual(self.calls.count("glm-5.4"), 1)

    def test_the_judge_may_say_there_is_not_enough_evidence(self) -> None:
        self.answers["qwen3.8-flash"] = answer(("order/PayRetry.java", "retry"))
        self.answers["glm-5.3-flash"] = answer(("order/PayQuery.java", "query"))
        self.answers["glm-5.4"] = judge("NONE", insufficient=True)
        record = self._run()
        self.assertEqual(record["status"], "insufficient")
        self.assertIsNone(record["top"])
        self.assertTrue(record["judge"]["insufficient"])

    def test_one_answer_is_not_an_independent_signal(self) -> None:
        self.answers["qwen3.8-flash"] = self.triage.TriageError("HTTP_429")
        self.answers["glm-5.3-flash"] = self.triage.TriageError("TRIAGE_TIMEOUT")
        record = self._run()
        self.assertEqual(record["status"], "insufficient")
        self.assertEqual(record["answered"], 1)
        self.assertNotIn("glm-5.4", self.calls)

    def test_a_failing_model_does_not_lose_the_others(self) -> None:
        self.answers["qwen3.8-flash"] = self.triage.TriageError("HTTP_500")
        record = self._run()
        self.assertEqual(record["status"], "agreed")
        self.assertEqual(record["top"]["count"], 2)
        failed = [entry for entry in record["workers"] if entry["status"] == "error"]
        self.assertEqual([entry["error_code"] for entry in failed], ["HTTP_500"])

    def test_a_broken_verdict_is_a_conflict_not_a_guess(self) -> None:
        self.answers["qwen3.8-flash"] = answer(("order/PayRetry.java", "retry"))
        self.answers["glm-5.3-flash"] = answer(("order/PayQuery.java", "query"))
        self.answers["glm-5.4"] = "我觉得是 A"
        record = self._run()
        self.assertEqual(record["status"], "conflict")
        self.assertIsNone(record["top"])
        self.assertEqual(record["judge"]["error_code"], "TRIAGE_BAD_VERDICT")

    def test_a_model_without_quota_is_named_with_the_reason(self) -> None:
        self.answers["qwen3.8-flash"] = self.triage.TriageError("MODEL_NO_QUOTA")
        record = self._run()
        # The two that answered name one place, so the signal still stands.
        self.assertEqual(record["status"], "agreed")
        self.assertEqual(record["answered"], 2)
        failed = [entry for entry in record["workers"] if entry["status"] == "error"]
        self.assertEqual([(entry["model"], entry["error_code"]) for entry in failed], [("qwen3.8-flash", "MODEL_NO_QUOTA")])

    def test_each_model_can_answer_on_its_own_gateway(self) -> None:
        record = self._run(resolve=lambda spec: (
            "https://" + spec["provider"] + ".example/v1", "key-for-" + spec["provider"],
        ))
        routes = {model: (url, key) for model, url, key in self.routes}
        self.assertEqual(routes["deepseek-v4.1-flash-1017"], ("https://dashscope.example/v1", "key-for-dashscope"))
        self.assertEqual(routes["glm-5.3-flash"], ("https://zhipu.example/v1", "key-for-zhipu"))
        self.assertEqual(record["status"], "agreed")
        self.assertNotIn("key-for-", json.dumps(record, ensure_ascii=False))

    def test_the_record_never_carries_the_credential(self) -> None:
        record = self._run()
        self.assertNotIn("sk-testkey0123456789abcdef", json.dumps(record, ensure_ascii=False))

    def test_the_same_method_written_two_ways_is_one_candidate(self) -> None:
        clusters = self.triage.cluster({
            "a": [{"file": "order/PayCallback.java", "symbol": "PayCallback.onCallback", "lines": "10-20", "reason": "日志里出现该方法"}],
            "b": [{"file": "order/PayCallback.java", "symbol": "onCallback", "lines": "12-18", "reason": "回调没有到达"}],
            "c": [{"file": "order/PayCallback.java", "symbol": "onCallback()", "lines": "", "reason": "回调没有到达"}],
        })
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["count"], 3)
        self.assertEqual(clusters[0]["symbol"], "PayCallback.onCallback")

    def test_different_files_stay_different_candidates(self) -> None:
        clusters = self.triage.cluster({
            "a": [{"file": "order/PayCallback.java", "symbol": "onCallback", "lines": "", "reason": "回调没有到达"}],
            "b": [{"file": "order/PayRetry.java", "symbol": "onCallback", "lines": "", "reason": "重试了三次"}],
        })
        self.assertEqual(len(clusters), 2)

    def test_two_models_spelling_one_place_differently_still_agree(self) -> None:
        self.answers["deepseek-v4.1-flash-1017"] = answer(("order/PayCallback.java", "PayCallback.onCallback"))
        self.answers["qwen3.8-flash"] = answer(("order/PayCallback.java", "onCallback"))
        self.answers["glm-5.3-flash"] = answer(("order/PayRetry.java", "retry"))
        record = self._run()
        self.assertEqual(record["status"], "majority")
        self.assertEqual(record["top"]["count"], 2)
        self.assertEqual(record["judge"]["status"], "not_run")

    def test_the_answer_budget_leaves_room_for_a_thinking_model(self) -> None:
        # Measured on the real endpoints: at 900 tokens a thinking worker and the
        # judge both returned an empty answer, and the whole signal was lost.
        self.assertGreaterEqual(self.triage.ANSWER_TOKENS, 3000)

    def test_a_candidate_must_exist_in_the_snapshot_and_cite_real_identifiers(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "order").mkdir()
            (root / "order" / "PayCallback.java").write_text("class PayCallback {}", encoding="utf-8")
            clusters = self.triage.verify(
                self.triage.cluster({
                    "a": [{"file": "order/PayCallback.java", "symbol": "onCallback", "lines": "", "reason": "订单 C33012184nODXv2"}],
                    "b": [{"file": "order/Missing.java", "symbol": "x", "lines": "", "reason": "订单 C9999abcdefgh"}],
                    "c": [{"file": "../../etc/passwd", "symbol": "x", "lines": "", "reason": "订单 C33012184nODXv2"}],
                }),
                root,
                lambda text: ["UNSUPPORTED_IDENTIFIER"] if "C9999abcdefgh" in text else [],
            )
        by_file = {item["file"]: item for item in clusters}
        self.assertTrue(by_file["order/PayCallback.java"]["verified"])
        self.assertEqual(by_file["order/Missing.java"]["notes"], ["FILE_NOT_FOUND", "UNSUPPORTED_IDENTIFIER"])
        self.assertEqual(by_file["../../etc/passwd"]["notes"], ["FILE_NOT_FOUND"])
        self.assertTrue(by_file["order/PayCallback.java"]["file_found"])

    def test_only_https_or_a_local_host_is_accepted(self) -> None:
        self.assertEqual(
            self.triage._endpoint("https://dashscope.aliyuncs.com/compatible-mode/v1/"),
            "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        )
        self.assertEqual(self.triage._endpoint("http://127.0.0.1:8000/v1"), "http://127.0.0.1:8000/v1/chat/completions")
        for bad in ("http://example.com/v1", "dashscope.aliyuncs.com/v1", ""):
            with self.assertRaises(self.triage.TriageError):
                self.triage._endpoint(bad)

    def test_answers_wrapped_in_prose_are_still_read(self) -> None:
        text = "好的，结果如下：\n" + answer(("a/B.java", "c")) + "\n以上。"
        self.assertEqual(self.triage.parse_candidates(text)[0]["file"], "a/B.java")
        self.assertEqual(self.triage.parse_candidates("没有 JSON"), [])
        self.assertEqual(self.triage.parse_verdict("前缀 " + judge("B"), ["A", "B"])["decision"], "B")
        self.assertIsNone(self.triage.parse_verdict(judge("Z"), ["A", "B"])["decision"])


class ErrorCodeTest(unittest.TestCase):
    """One code per cause, whatever the provider happens to call it."""

    def setUp(self) -> None:
        self.triage = load("plugins/hlj-team/triage.py")
        self.real_urlopen = self.triage.urlrequest.urlopen
        self.calls = 0

    def tearDown(self) -> None:
        self.triage.urlrequest.urlopen = self.real_urlopen

    def _refuse(self, status: int, body: str) -> None:
        def fake_urlopen(request: Any, timeout: Any = None) -> Any:
            self.calls += 1
            raise urlerror.HTTPError(
                "https://x.example/v1/chat/completions", status, "refused", {},
                io.BytesIO(body.encode("utf-8")),
            )

        self.triage.urlrequest.urlopen = fake_urlopen

    def test_no_money_means_the_same_on_every_platform(self) -> None:
        cases = [
            (402, '{"error":{"message":"insufficient balance (1008)"}}', "MODEL_NO_QUOTA"),
            (400, '{"error":{"code":"1113","message":"余额不足"}}', "MODEL_NO_QUOTA"),
            (429, '{"error":{"message":"quota exceeded"}}', "MODEL_NO_QUOTA"),
            (402, "", "MODEL_NO_QUOTA"),
            (400, '{"error":{"message":"The product is not activated"}}', "MODEL_NOT_ACTIVATED"),
            (401, '{"error":{"code":"1002","message":"身份验证失败"}}', "MODEL_AUTH_FAILED"),
            (401, '{"error":{"message":"invalid api key (2049)"}}', "MODEL_AUTH_FAILED"),
            (403, "", "MODEL_AUTH_FAILED"),
            (429, '{"error":{"code":"1302","message":"并发超限"}}', "MODEL_RATE_LIMITED"),
            (404, '{"error":{"message":"model does not exist"}}', "MODEL_NOT_FOUND"),
            (503, "", "MODEL_UPSTREAM_ERROR"),
            (400, '{"error":{"message":"invalid parameter: enable_thinking"}}', "HTTP_400"),
        ]
        for status, body, expected in cases:
            with self.subTest(status=status, body=body):
                self.assertEqual(self.triage.classify(status, body), expected)

    def test_a_gateway_error_page_is_not_read_for_meaning(self) -> None:
        page = "<html><body>502 Bad Gateway - see our billing and quota pages</body></html>"
        self.assertEqual(self.triage.classify(502, page), "MODEL_UPSTREAM_ERROR")
        self.assertEqual(self.triage.classify(400, page), "HTTP_400")
        # A bare number in an echoed message is not a rate-limit code.
        self.assertEqual(self.triage.classify(400, '{"error":{"message":"订单 1302 处理失败"}}'), "HTTP_400")

    def test_a_refusal_keeps_only_the_code_and_is_not_retried(self) -> None:
        self._refuse(402, '{"error":{"message":"insufficient balance for sk-testkey0123456789abcdef"}}')
        with self.assertRaises(self.triage.TriageError) as caught:
            self.triage.chat(
                "https://x.example/v1", "sk-testkey0123456789abcdef", "m",
                [{"role": "user", "content": "hi"}], {"enable_thinking": True}, 30,
            )
        self.assertEqual(caught.exception.code, "MODEL_NO_QUOTA")
        self.assertNotIn("balance", str(caught.exception))
        self.assertNotIn("sk-testkey", str(caught.exception))
        # No money is not a parameter problem: retrying cannot help.
        self.assertEqual(self.calls, 1)

    def test_an_unexplained_400_is_still_retried_without_the_thinking_parameters(self) -> None:
        self._refuse(400, '{"error":{"message":"invalid parameter: enable_thinking"}}')
        with self.assertRaises(self.triage.TriageError):
            self.triage.chat(
                "https://x.example/v1", "sk-testkey0123456789abcdef", "m",
                [{"role": "user", "content": "hi"}], {"enable_thinking": True}, 30,
            )
        self.assertEqual(self.calls, 2)


class WorkerSignalTest(unittest.TestCase):
    """How the Worker uses the extra signals without ever losing its result."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        self.args = argparse.Namespace(
            db=str(self.root / "tasks.sqlite3"), task_id="T1", operation_id="op",
            hermes_home="", supervisor_max_rounds=0, supervisor_strictness="lenient",
            triage_mode="auto", triage_base_url="", triage_auth_env="",
            triage_workers="", triage_judge_model="", triage_timeout=60,
            triage_providers=json.dumps(PROVIDERS, ensure_ascii=False),
            screen_mode="off", screen_app="", screen_model="", screen_fallback_models="",
            publish_mode="off", publish_model="",
        )
        (self.work / "request.json").write_text(json.dumps(REQUEST, ensure_ascii=False), encoding="utf-8")
        self.task = {"request": dict(REQUEST)}
        self.real = {
            "run": self.worker.triage.run,
            "chat": self.worker.triage.chat,
            "capture": self.worker.screen.capture,
            "read_text": self.worker.screen.read_text,
            "triage": self.worker._triage,
        }

    def tearDown(self) -> None:
        self.worker.triage.run = self.real["run"]
        self.worker.triage.chat = self.real["chat"]
        self.worker.screen.capture = self.real["capture"]
        self.worker.screen.read_text = self.real["read_text"]
        self.worker._triage = self.real["triage"]
        for name in KEY_ENV:
            os.environ.pop(name, None)
        self.tmp.cleanup()

    def _keys(self, *aliases: str) -> None:
        for alias in aliases:
            os.environ[PROVIDERS[alias]["auth_env"]] = "sk-testkey0123456789abcdef"

    def _corpus(self) -> str:
        return self.worker._evidence_corpus(self.work)

    # --- localization -----------------------------------------------------

    def test_the_mode_switches_the_signal_off(self) -> None:
        self.args.triage_mode = "off"
        self._keys("dashscope", "zhipu", "minimax")
        self.assertIsNone(self.worker._triage(self.task, self.work, self.args, self.root, self._corpus()))
        self.assertFalse((self.work / "triage-result.json").exists())

    def test_auto_needs_at_least_one_model_with_an_endpoint_and_a_credential(self) -> None:
        self.assertIsNone(self.worker._triage(self.task, self.work, self.args, self.root, self._corpus()))
        self.assertFalse((self.work / "triage-result.json").exists())
        self._keys("dashscope")
        self.assertIsNotNone(self.worker._triage(self.task, self.work, self.args, self.root, self._corpus()))

    def test_on_reports_a_missing_configuration_instead_of_failing(self) -> None:
        self.args.triage_mode = "on"
        record = self.worker._triage(self.task, self.work, self.args, self.root, self._corpus())
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_code"], "TRIAGE_NOT_CONFIGURED")

    def test_a_model_is_never_sent_to_another_gateway(self) -> None:
        self._keys("dashscope")
        self.assertEqual(
            self.worker._endpoint_for(self.args, {"model": "m", "provider": "dashscope"}),
            ("https://dashscope.example/v1", "sk-testkey0123456789abcdef"),
        )
        # No credential for that platform: it must not borrow another one.
        url, key = self.worker._endpoint_for(self.args, {"model": "m", "provider": "zhipu"})
        self.assertEqual(key, "")
        self.assertNotIn("dashscope", url)
        # An alias nobody configured has no endpoint at all.
        self.assertEqual(self.worker._endpoint_for(self.args, {"model": "m", "provider": "nope"}), ("", ""))
        # A bad variable name is never read at all.
        self.args.triage_providers = json.dumps({"zhipu": {"base_url": "https://zhipu.example/v1", "auth_env": "not a name"}})
        self.assertEqual(self.worker._endpoint_for(self.args, {"model": "m", "provider": "zhipu"}), ("https://zhipu.example/v1", ""))

    def test_each_model_is_resolved_to_its_own_provider(self) -> None:
        captured: dict[str, Any] = {}

        def fake_run(*_: Any, **kwargs: Any) -> dict[str, Any]:
            captured.update(kwargs)
            return {"status": "agreed", "answered": 3, "workers": [], "clusters": [], "top": None, "judge": {"status": "not_run"}}

        self.worker.triage.run = fake_run
        self._keys("dashscope", "zhipu")
        self.assertIsNotNone(self.worker._triage(self.task, self.work, self.args, self.root, self._corpus()))
        resolve = captured["resolve"]
        self.assertEqual([spec["provider"] for spec in captured["workers"]], ["dashscope", "dashscope", "zhipu"])
        self.assertEqual(resolve(captured["workers"][0])[0], "https://dashscope.example/v1")
        self.assertEqual(resolve(captured["workers"][2])[0], "https://zhipu.example/v1")
        self.assertEqual(resolve(captured["judge"])[0], "https://zhipu.example/v1")

    def test_the_models_answer_once_per_task_and_the_record_is_masked(self) -> None:
        calls: list[str] = []

        def fake_run(*_: Any, **__: Any) -> dict[str, Any]:
            calls.append("run")
            return {
                "status": "agreed", "answered": 3, "workers": [], "judge": {"status": "not_run"},
                "clusters": [{"file": "a.java", "symbol": "b", "lines": "", "models": ["m1"], "count": 1,
                              "reasons": ["密钥 sk-testkey0123456789abcdef 出现在日志里"], "verified": True, "notes": []}],
                "top": None,
            }

        self.worker.triage.run = fake_run
        self._keys("dashscope", "zhipu")
        first = self.worker._triage(self.task, self.work, self.args, self.root, self._corpus())
        second = self.worker._triage(self.task, self.work, self.args, self.root, self._corpus())
        self.assertEqual(len(calls), 1)
        self.assertEqual(first, second)
        stored = (self.work / "triage-result.json").read_text(encoding="utf-8")
        self.assertNotIn("sk-testkey0123456789abcdef", stored)
        self.assertIn("<api-key>", stored)

    def test_a_broken_localization_never_raises(self) -> None:
        def boom(*_: Any, **__: Any) -> dict[str, Any]:
            raise RuntimeError("gateway exploded")

        self.worker.triage.run = boom
        self._keys("dashscope", "zhipu")
        record = self.worker._triage(self.task, self.work, self.args, self.root, self._corpus())
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_code"], "TRIAGE_ERROR")

    def test_the_section_reads_as_secondary(self) -> None:
        self.assertEqual(self.worker._triage_section(None), "")
        self.assertEqual(self.worker._triage_section({"status": "disabled"}), "")
        section = self.worker._triage_section({
            "status": "judged", "answered": 3,
            "clusters": [{"file": "order/PayCallback.java", "symbol": "onCallback", "lines": "10-20",
                          "models": ["a", "b"], "reasons": ["日志里出现该方法"], "verified": False,
                          "notes": ["FILE_NOT_FOUND"]}],
            "judge": {"status": "ok", "decision": "A", "insufficient": False, "reason": "材料支持这个位置"},
        })
        self.assertIn("附加信号", section)
        self.assertIn("状态：已裁定", section)
        self.assertIn("order/PayCallback.java", section)
        self.assertIn("未通过（FILE_NOT_FOUND）", section)
        self.assertIn("裁定：候选 A", section)

    def test_the_configured_models_are_parsed_and_the_defaults_hold(self) -> None:
        self.assertEqual(
            self.worker._model_settings("qwen3.8-flash|enable_thinking=true,reasoning_effort=low"),
            {"model": "qwen3.8-flash", "params": {"enable_thinking": True, "reasoning_effort": "low"}},
        )
        self.assertEqual(
            self.worker._model_settings("glm-5.3-flash@zhipu|enable_thinking=true"),
            {"model": "glm-5.3-flash", "params": {"enable_thinking": True}, "provider": "zhipu"},
        )
        self.assertEqual(self.worker._model_settings("m|enable_thinking=no,reasoning_effort=wild"),
                         {"model": "m", "params": {"enable_thinking": False}})
        self.assertEqual([spec["provider"] for spec in self.worker._worker_specs(self.args)], ["dashscope", "dashscope", "zhipu"])
        self.args.triage_workers = "a;b@zhipu|enable_thinking=true"
        self.assertEqual([spec["model"] for spec in self.worker._worker_specs(self.args)], ["a", "b"])
        self.assertEqual(self.worker._worker_specs(self.args)[1]["provider"], "zhipu")
        self.args.triage_workers = "[]"
        self.assertEqual(len(self.worker._worker_specs(self.args)), 3)
        self.assertEqual(self.worker._judge_spec(self.args), {
            "model": "glm-5.4", "provider": "zhipu",
            "params": {"enable_thinking": True, "reasoning_effort": "high"},
        })
        self.args.triage_judge_model = "glm-5.4@zhipu|reasoning_effort=high"
        self.assertEqual(self.worker._judge_spec(self.args)["params"], {"reasoning_effort": "high"})

    # --- the pushed summary ----------------------------------------------

    def test_the_summary_is_untouched_when_publishing_is_off(self) -> None:
        self.assertEqual(self.worker._publish_summary(self.task, self.work, self.args, SUMMARY, REPORT, self._corpus()), SUMMARY)
        self.assertFalse((self.work / "publish-result.json").exists())

    def test_a_safe_rewrite_is_pushed(self) -> None:
        self.args.publish_mode = "on"
        self._keys("zhipu")
        self.worker.triage.chat = lambda *a, **k: "这边已经按 bugfix 帮你联系研发处理了。"
        pushed = self.worker._publish_summary(self.task, self.work, self.args, SUMMARY, REPORT, self._corpus())
        self.assertEqual(pushed, "这边已经按 bugfix 帮你联系研发处理了。")
        self.assertEqual(json.loads((self.work / "publish-result.json").read_text(encoding="utf-8"))["status"], "ok")

    def test_a_rewrite_that_leaks_or_invents_is_dropped(self) -> None:
        self.args.publish_mode = "on"
        self._keys("zhipu")
        for bad in (
            "已经按 bugfix 处理，trace 里看到回调丢失。",
            "已经按 bugfix 处理，订单 C9999abcdefgh 也受影响。",
            "已经按 bugfix 处理。" + "补充说明。" * 200,
            SUMMARY,
            "",
        ):
            self.worker.triage.chat = lambda *a, **k: bad
            pushed = self.worker._publish_summary(self.task, self.work, self.args, SUMMARY, REPORT, self._corpus())
            self.assertEqual(pushed, SUMMARY, bad)

    def test_a_failing_rewrite_keeps_the_original(self) -> None:
        self.args.publish_mode = "on"
        self._keys("zhipu")

        def boom(*_: Any, **__: Any) -> str:
            raise self.worker.triage.TriageError("HTTP_503")

        self.worker.triage.chat = boom
        self.assertEqual(self.worker._publish_summary(self.task, self.work, self.args, SUMMARY, REPORT, self._corpus()), SUMMARY)
        self.assertEqual(json.loads((self.work / "publish-result.json").read_text(encoding="utf-8"))["error_code"], "HTTP_503")

    def test_publishing_without_a_credential_keeps_the_original(self) -> None:
        self.args.publish_mode = "on"
        self.assertEqual(self.worker._publish_summary(self.task, self.work, self.args, SUMMARY, REPORT, self._corpus()), SUMMARY)

    # --- the WeCom window -------------------------------------------------

    def test_the_window_is_not_read_when_the_mode_is_off(self) -> None:
        self.assertIsNone(self.worker._capture_wecom_text(self.task, self.work, self.args))
        self.assertFalse((self.work / "wecom-window-text.md").exists())

    def test_a_missing_configuration_is_recorded_and_never_raises(self) -> None:
        self.args.screen_mode = "on"
        self.assertIsNone(self.worker._capture_wecom_text(self.task, self.work, self.args))
        self.assertFalse((self.work / "wecom-window-text.md").exists())
        self.assertEqual(json.loads((self.work / "screen-result.json").read_text(encoding="utf-8"))["error_code"], "SCREEN_NOT_CONFIGURED")

    def test_only_the_text_of_the_window_is_kept(self) -> None:
        self.args.screen_mode = "on"
        self._keys("minimax", "zhipu")
        self.worker.screen.capture = lambda app: b"\x89PNG fake picture"
        self.worker.screen.read_text = lambda image, base_url, key, model, timeout: "客户说订单 C33012184nODXv2 付不了款，手机号 13800138000"
        path = self.worker._capture_wecom_text(self.task, self.work, self.args)
        self.assertIsNotNone(path)
        text = path.read_text(encoding="utf-8")
        self.assertIn("C33012184nODXv2", text)
        self.assertNotIn("13800138000", text)
        self.assertEqual(list(self.work.rglob("*.png")), [])
        result = json.loads((self.work / "screen-result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["model"], "MiniMax-M4")
        self.assertEqual(result["failed_models"], [])

    def test_the_window_falls_back_to_the_next_model(self) -> None:
        self.args.screen_mode = "on"
        self._keys("minimax", "zhipu")
        tried: list[str] = []

        def read_text(image: bytes, base_url: str, key: str, model: str, timeout: int) -> str:
            tried.append(model)
            if model == "MiniMax-M4":
                raise self.worker.screen.ScreenError("HTTP_402")
            return "客户说订单 C33012184nODXv2 付不了款"

        self.worker.screen.capture = lambda app: b"\x89PNG fake picture"
        self.worker.screen.read_text = read_text
        path = self.worker._capture_wecom_text(self.task, self.work, self.args)
        self.assertEqual(tried, ["MiniMax-M4", "glm-5.3-flash"])
        self.assertIn("读取模型：glm-5.3-flash", path.read_text(encoding="utf-8"))
        result = json.loads((self.work / "screen-result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["model"], "glm-5.3-flash")
        self.assertEqual(result["failed_models"], [{"model": "MiniMax-M4", "error_code": "HTTP_402"}])

    def test_a_model_without_a_credential_is_skipped(self) -> None:
        self.args.screen_mode = "on"
        self._keys("zhipu")
        tried: list[str] = []

        def read_text(image: bytes, base_url: str, key: str, model: str, timeout: int) -> str:
            tried.append(model)
            return "客户说订单 C33012184nODXv2 付不了款"

        self.worker.screen.capture = lambda app: b"\x89PNG fake picture"
        self.worker.screen.read_text = read_text
        self.assertIsNotNone(self.worker._capture_wecom_text(self.task, self.work, self.args))
        self.assertEqual(tried, ["glm-5.3-flash"])

    def test_the_fallback_can_be_switched_off(self) -> None:
        self.args.screen_mode = "on"
        self.args.screen_fallback_models = "none"
        self._keys("minimax", "zhipu")

        def boom(image: bytes, base_url: str, key: str, model: str, timeout: int) -> str:
            raise self.worker.screen.ScreenError("HTTP_402")

        self.worker.screen.capture = lambda app: b"\x89PNG fake picture"
        self.worker.screen.read_text = boom
        self.assertIsNone(self.worker._capture_wecom_text(self.task, self.work, self.args))
        result = json.loads((self.work / "screen-result.json").read_text(encoding="utf-8"))
        self.assertEqual([item["model"] for item in result["failed_models"]], ["MiniMax-M4"])

    def test_every_model_failing_is_still_only_a_missing_evidence(self) -> None:
        self.args.screen_mode = "on"
        self._keys("minimax", "zhipu")

        def boom(image: bytes, base_url: str, key: str, model: str, timeout: int) -> str:
            raise self.worker.screen.ScreenError("HTTP_500")

        self.worker.screen.capture = lambda app: b"\x89PNG fake picture"
        self.worker.screen.read_text = boom
        self.assertIsNone(self.worker._capture_wecom_text(self.task, self.work, self.args))
        self.assertFalse((self.work / "wecom-window-text.md").exists())
        result = json.loads((self.work / "screen-result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "failed")
        self.assertEqual([item["model"] for item in result["failed_models"]], ["MiniMax-M4", "glm-5.3-flash"])

    def test_a_failed_capture_costs_the_task_nothing(self) -> None:
        self.args.screen_mode = "on"
        self._keys("minimax", "zhipu")

        def boom(app: str) -> bytes:
            raise self.worker.screen.ScreenError("SCREEN_WINDOW_NOT_FOUND")

        self.worker.screen.capture = boom
        self.assertIsNone(self.worker._capture_wecom_text(self.task, self.work, self.args))
        self.assertFalse((self.work / "wecom-window-text.md").exists())
        self.assertEqual(json.loads((self.work / "screen-result.json").read_text(encoding="utf-8"))["error_code"], "SCREEN_WINDOW_NOT_FOUND")

    # --- the gate ---------------------------------------------------------

    def test_the_signal_reaches_the_verdict_without_changing_the_result(self) -> None:
        self.worker._triage = lambda *a, **k: {"status": "agreed", "answered": 3, "top": {"file": "a.java"}}
        summary, report, _session, verdict = self.worker._validate_and_repair(
            self.task, self.work, self.args, self.root, self.root, self.root, (VALID_DEBUG_OUTPUT, "session-1"),
        )
        self.assertEqual(summary, SUMMARY)
        self.assertEqual(report, REPORT)
        self.assertEqual(verdict["triage"]["status"], "agreed")
        attempts = json.loads((self.work / "verification-attempts.json").read_text(encoding="utf-8"))["attempts"]
        self.assertEqual(attempts[0]["triage"], "agreed")


    # --- whatever went wrong is always said -------------------------------

    def _signals(self) -> list[dict[str, Any]]:
        path = self.work / "signal-errors.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []

    def test_nothing_is_reported_when_every_signal_worked(self) -> None:
        self.assertEqual(self.worker._signal_report(self.work), "")
        self.assertEqual(self._signals(), [])

    def test_a_model_without_quota_is_named_with_the_reason(self) -> None:
        self._keys("dashscope", "zhipu")

        def fake_run(*_: Any, **__: Any) -> dict[str, Any]:
            return {
                "status": "majority", "answered": 2, "clusters": [], "top": None,
                "judge": {"status": "not_run"},
                "workers": [
                    {"model": "deepseek-v4.1-flash-1017", "status": "ok", "candidates": [{"file": "a.java"}]},
                    {"model": "qwen3.8-flash", "status": "ok", "candidates": [{"file": "a.java"}]},
                    {"model": "glm-5.3-flash", "status": "error", "error_code": "MODEL_NO_QUOTA", "candidates": []},
                ],
            }

        self.worker.triage.run = fake_run
        record = self.worker._triage(self.task, self.work, self.args, self.root, self._corpus())
        self.assertEqual(record["status"], "majority")
        self.assertEqual(
            [(entry["stage"], entry["model"], entry["code"], entry["message"]) for entry in self._signals()],
            [("定位", "glm-5.3-flash", "MODEL_NO_QUOTA", "额度不足")],
        )
        report = self.worker._signal_report(self.work)
        self.assertIn("## 附加信号异常", report)
        self.assertIn("glm-5.3-flash", report)
        self.assertIn("额度不足", report)

    def test_a_model_that_names_nowhere_and_an_unusable_signal_are_both_reported(self) -> None:
        self._keys("dashscope", "zhipu")

        def fake_run(*_: Any, **__: Any) -> dict[str, Any]:
            return {
                "status": "insufficient", "answered": 1, "clusters": [], "top": None,
                "judge": {"status": "not_run"},
                "workers": [
                    {"model": "deepseek-v4.1-flash-1017", "status": "ok", "candidates": [{"file": "a.java"}]},
                    {"model": "qwen3.8-flash", "status": "ok", "candidates": []},
                    {"model": "glm-5.3-flash", "status": "error", "error_code": "MODEL_AUTH_FAILED", "candidates": []},
                ],
            }

        self.worker.triage.run = fake_run
        self.worker._triage(self.task, self.work, self.args, self.root, self._corpus())
        self.assertEqual(
            [(entry["model"], entry["code"]) for entry in self._signals()],
            [
                ("qwen3.8-flash", "TRIAGE_NO_CANDIDATE"),
                ("glm-5.3-flash", "MODEL_AUTH_FAILED"),
                ("三模型定位", "TRIAGE_INSUFFICIENT"),
            ],
        )

    def test_a_judge_that_cannot_answer_is_reported(self) -> None:
        self._keys("dashscope", "zhipu")

        def fake_run(*_: Any, **__: Any) -> dict[str, Any]:
            return {
                "status": "conflict", "answered": 3, "clusters": [], "top": None,
                "workers": [],
                "judge": {"status": "error", "model": "glm-5.4", "error_code": "MODEL_RATE_LIMITED"},
            }

        self.worker.triage.run = fake_run
        self.worker._triage(self.task, self.work, self.args, self.root, self._corpus())
        self.assertEqual(
            [(entry["stage"], entry["model"], entry["code"]) for entry in self._signals()],
            [("裁定", "glm-5.4", "MODEL_RATE_LIMITED"), ("定位", "三模型定位", "TRIAGE_CONFLICT")],
        )

    def test_a_window_read_that_degraded_says_which_model_it_left(self) -> None:
        self.args.screen_mode = "on"
        self._keys("minimax", "zhipu")

        def read_text(image: bytes, base_url: str, key: str, model: str, timeout: int) -> str:
            if model == "MiniMax-M4":
                raise self.worker.screen.ScreenError("MODEL_NO_QUOTA")
            return "客户说订单 C33012184nODXv2 付不了款"

        self.worker.screen.capture = lambda app: b"\x89PNG fake picture"
        self.worker.screen.read_text = read_text
        path = self.worker._capture_wecom_text(self.task, self.work, self.args)
        self.assertIsNotNone(path)
        self.assertEqual(
            [(entry["stage"], entry["model"], entry["code"], entry["note"]) for entry in self._signals()],
            [("截屏", "MiniMax-M4", "MODEL_NO_QUOTA", "已降级到下一个模型")],
        )
        self.assertIn("已降级到下一个模型", self.worker._signal_report(self.work))

    def test_a_window_nobody_could_read_says_so(self) -> None:
        self.args.screen_mode = "on"
        self._keys("minimax", "zhipu")

        def boom(image: bytes, base_url: str, key: str, model: str, timeout: int) -> str:
            raise self.worker.screen.ScreenError("MODEL_RATE_LIMITED")

        self.worker.screen.capture = lambda app: b"\x89PNG fake picture"
        self.worker.screen.read_text = boom
        self.assertIsNone(self.worker._capture_wecom_text(self.task, self.work, self.args))
        self.assertEqual(
            [(entry["model"], entry["note"]) for entry in self._signals()],
            [("MiniMax-M4", "已降级到下一个模型"), ("glm-5.3-flash", "没有可用的模型，本次不读窗口")],
        )

    def test_a_publish_model_without_quota_is_named_and_the_original_is_kept(self) -> None:
        self.args.publish_mode = "on"
        self._keys("zhipu")

        def boom(*_: Any, **__: Any) -> str:
            raise self.worker.triage.TriageError("MODEL_NO_QUOTA")

        self.worker.triage.chat = boom
        pushed = self.worker._publish_summary(self.task, self.work, self.args, SUMMARY, REPORT, self._corpus())
        self.assertEqual(pushed, SUMMARY)
        self.assertEqual(
            [(entry["stage"], entry["model"], entry["code"]) for entry in self._signals()],
            [("推送文案", "glm-5.4", "MODEL_NO_QUOTA")],
        )

    def test_a_rejected_rewrite_is_reported_and_the_original_is_pushed(self) -> None:
        self.args.publish_mode = "on"
        self._keys("zhipu")
        self.worker.triage.chat = lambda *a, **k: "已经按 bugfix 处理，trace 里看到回调丢失。"
        pushed = self.worker._publish_summary(self.task, self.work, self.args, SUMMARY, REPORT, self._corpus())
        self.assertEqual(pushed, SUMMARY)
        self.assertEqual([entry["code"] for entry in self._signals()], ["PUBLISH_REJECTED"])
        self.assertIn("已推原文案", self.worker._signal_report(self.work))

    def test_the_record_and_the_report_never_carry_a_credential(self) -> None:
        secret = "sk-testkey0123456789abcdef"
        self.worker._signal_error(self.work, self.args, "triage", f"m {secret}", "MODEL_NO_QUOTA", note=f"key {secret}")
        blob = json.dumps(self._signals(), ensure_ascii=False) + self.worker._signal_report(self.work)
        self.assertNotIn(secret, blob)
        self.assertIn("<api-key>", blob)

    def test_a_corrupted_record_neither_crashes_nor_hides_a_new_failure(self) -> None:
        (self.work / "signal-errors.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.worker._signal_report(self.work), "")
        self.worker._signal_error(self.work, self.args, "screen", "m", "SCREEN_EMPTY_READ")
        self.assertEqual([entry["code"] for entry in self._signals()], ["SCREEN_EMPTY_READ"])

    def test_a_route_that_ran_out_of_quota_and_degraded_is_reported(self) -> None:
        real_run = self.worker._run_codex
        tried: list[str] = []

        def fake_run(*_: Any, route: dict[str, Any] | None = None, **__: Any) -> tuple[str, str]:
            name = str((route or {}).get("name") or "primary")
            tried.append(name)
            if name == "primary":
                raise self.worker.WorkerError("PROVIDER_PAYMENT_REQUIRED", "余额不足")
            return ("output", "session-1")

        self.worker._run_codex = fake_run
        try:
            output, session_id, used = self.worker._run_codex_with_retries(
                self.task, self.work, self.args, self.root, self.root, self.root,
                routes=[{"name": "primary", "model": "glm-5.3"}, {"name": "backup", "model": "deepseek-chat"}],
            )
        finally:
            self.worker._run_codex = real_run
        self.assertEqual((output, session_id, used["name"]), ("output", "session-1", "backup"))
        self.assertEqual(tried, ["primary", "backup"])
        self.assertEqual(
            [(entry["stage"], entry["model"], entry["code"], entry["note"]) for entry in self._signals()],
            [("主线路", "glm-5.3", "PROVIDER_PAYMENT_REQUIRED", "已自动切换到备用线路 backup")],
        )
        self.assertTrue((self.work / "provider-fallback.json").is_file())
        self.assertIn("额度不足或未付费", self.worker._signal_report(self.work))

    def test_a_route_that_retries_says_every_attempt_it_lost(self) -> None:
        real_run, real_sleep = self.worker._run_codex, self.worker.time.sleep
        attempts: list[int] = []

        def fake_run(*_: Any, **__: Any) -> tuple[str, str]:
            attempts.append(len(attempts) + 1)
            if len(attempts) < 3:
                raise self.worker.WorkerError("CODEX_TIMEOUT", "上游超时")
            return ("output", "session-1")

        self.worker._run_codex = fake_run
        self.worker.time.sleep = lambda *_: None
        try:
            self.worker._run_codex_with_retries(
                self.task, self.work, self.args, self.root, self.root, self.root,
                routes=[{"name": "primary", "model": "glm-5.3"}],
            )
        finally:
            self.worker._run_codex = real_run
            self.worker.time.sleep = real_sleep
        self.assertEqual(len(attempts), 3)
        self.assertEqual(
            [(entry["code"], entry["note"]) for entry in self._signals()],
            [
                ("CODEX_TIMEOUT", "第 1 次失败，正在自动重试"),
                ("CODEX_TIMEOUT", "第 2 次失败，正在自动重试"),
            ],
        )

    def test_a_route_that_never_comes_back_is_still_recorded(self) -> None:
        real_run = self.worker._run_codex

        def fake_run(*_: Any, **__: Any) -> tuple[str, str]:
            raise self.worker.WorkerError("PROVIDER_PAYMENT_REQUIRED", "余额不足")

        self.worker._run_codex = fake_run
        try:
            with self.assertRaises(self.worker.WorkerError):
                self.worker._run_codex_with_retries(
                    self.task, self.work, self.args, self.root, self.root, self.root,
                    routes=[{"name": "primary", "model": "glm-5.3"}],
                )
        finally:
            self.worker._run_codex = real_run
        self.assertEqual(
            [(entry["code"], entry["note"]) for entry in self._signals()],
            [("PROVIDER_PAYMENT_REQUIRED", "没有可用的线路，本次任务因此失败")],
        )


if __name__ == "__main__":
    unittest.main()