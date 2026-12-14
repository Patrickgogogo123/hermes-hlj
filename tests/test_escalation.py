#!/usr/bin/env python3
"""The MCode escalation: a low-confidence review gets an independent second analysis."""

from __future__ import annotations

import argparse
import importlib.util
import json
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

VALID_DEBUG_OUTPUT = (
    "===FEEDBACK===\n已判断为 bugfix，已经帮你联系研发处理。\n===REPORT===\n"
    "线索：订单 C33012184nODXv2，11:51 付款失败。\n\n分类：bugfix\n\n"
    "当天故障时间线：11:40 支付服务重启，11:51 起回调没有到达。\n\n"
    "反证清单：查过支付服务当天时间线，没有其它发版。\n\n"
    "根因：支付回调没有到达。\n\n证据：日志显示订单 C33012184nODXv2 在 11:51 发起支付后没有回调。\n\n"
    "影响：仅该订单。\n\n建议：研发核实回调链路。\n\n置信度：0.8"
)
MCODE_OUTPUT = (
    "===FEEDBACK===\n已判断为 bugfix，已经帮你联系研发处理。\n===REPORT===\n"
    "线索：订单 C33012184nODXv2，11:51 付款失败。\n\n分类：bugfix\n\n"
    "当天故障时间线：11:40 支付服务重启，11:51 起回调开始排队。\n\n"
    "反证清单：查过支付服务当天时间线，没有其它发版。\n\n"
    "根因：回调网关重试队列积压。\n\n证据：日志显示订单 C33012184nODXv2 的回调请求排队 40 分钟。\n\n"
    "影响：该订单及同批次订单。\n\n建议：研发核实回调队列。\n\n置信度：0.8"
)
REQUEST = {
    "task_type": "debug",
    "environment": "prod",
    "service": "order",
    "minutes": 60,
    "limit": 100,
    "question": "订单 C33012184nODXv2 付款失败",
}


def load(relative: str) -> types.ModuleType:
    """Import a script from this repository under a throwaway module name."""
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_escalation_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def verdict(**fields: Any) -> str:
    return json.dumps({"passed": True, "issues": [], "required_fixes": [], **fields}, ensure_ascii=False)


class EscalationDecisionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        # _resolve_bin only accepts a path that exists or a command on PATH.
        self.bin = self.root / "mcode"
        self.bin.write_text("", encoding="utf-8")
        self.worker = load("plugins/hlj-team/bin/worker.py")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _args(self, **fields: Any) -> argparse.Namespace:
        values = {"mcode_bin": str(self.bin), "mcode_escalation": "auto", "escalation_threshold": 0.7}
        values.update(fields)
        return argparse.Namespace(**values)

    def test_only_a_passed_verdict_below_the_threshold_is_escalated(self) -> None:
        self.assertEqual(self.worker._escalation_needed({"status": "passed", "confidence": 0.4}, self._args()), (True, "low_confidence"))
        self.assertEqual(self.worker._escalation_needed({"status": "passed", "confidence": 0.9}, self._args()), (False, "confident"))
        self.assertEqual(self.worker._escalation_needed({"status": "rejected", "confidence": 0.1}, self._args()), (False, "not_passed"))
        self.assertEqual(self.worker._escalation_needed({"status": "passed"}, self._args()), (False, "no_confidence"))
        self.assertEqual(self.worker._escalation_needed({"status": "passed", "confidence": True}, self._args()), (False, "no_confidence"))

    def test_the_mode_and_the_threshold_switch_it_off(self) -> None:
        low = {"status": "passed", "confidence": 0.4}
        self.assertEqual(self.worker._escalation_needed(low, self._args(mcode_escalation="off")), (False, "disabled"))
        self.assertEqual(self.worker._escalation_needed(low, self._args(escalation_threshold=0)), (False, "threshold_off"))
        self.assertEqual(self.worker._escalation_needed(low, self._args(escalation_threshold=0.3)), (False, "confident"))

    def test_auto_mode_needs_a_cli_on_the_machine(self) -> None:
        low = {"status": "passed", "confidence": 0.4}
        self.assertEqual(self.worker._escalation_needed(low, self._args(mcode_bin="")), (False, "mcode_not_found"))
        self.assertEqual(self.worker._escalation_needed(low, self._args(mcode_bin="", mcode_escalation="on")), (True, "low_confidence"))

    def test_a_mcode_result_is_read_from_the_exec_json(self) -> None:
        payload = json.dumps({"schemaVersion": 1, "type": "exec.result", "status": "succeeded", "output": MCODE_OUTPUT}, ensure_ascii=False)
        self.assertEqual(self.worker._parse_mcode_result(payload), ("succeeded", MCODE_OUTPUT))
        self.assertEqual(self.worker._parse_mcode_result("diagnostics on stderr\n" + payload), ("succeeded", MCODE_OUTPUT))
        with self.assertRaises(self.worker.WorkerError):
            self.worker._parse_mcode_result("not json at all")

    def test_the_second_pass_never_sees_the_first_result(self) -> None:
        task = {"operation": "dispatch", "request": dict(REQUEST)}
        prompt = self.worker._escalation_prompt(task, ROOT, {"confidence": 0.4})
        self.assertIn("独立重分析", prompt)
        self.assertIn("订单 C33012184nODXv2", prompt)
        self.assertNotIn("支付回调没有到达", prompt)


class EscalationGateTest(unittest.TestCase):
    """What a low-confidence review does to the result that gets published."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        self.args = argparse.Namespace(
            supervisor_max_rounds=1, supervisor_strictness="lenient",
            db=str(self.root / "tasks.sqlite3"), task_id="T1", operation_id="op", timeout=600,
            triage_mode="off",  # the extra signals are covered in test_triage.py
            mcode_bin="/usr/local/bin/mcode", mcode_data_dir="", mcode_permission="smart",
            mcode_timeout=600, mcode_escalation="on", escalation_threshold=0.7,
        )
        (self.work / "request.json").write_text(json.dumps(REQUEST), encoding="utf-8")
        self.reviews: list[str] = []
        self.mcode_prompts: list[str] = []
        self.mcode_answer: Any = MCODE_OUTPUT
        self.worker._run_zcode = self._fake_review
        self.worker._run_codex = self._fake_repair
        self.worker._run_mcode = self._fake_mcode

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _fake_review(self, *_: Any, **__: Any) -> tuple[str, str]:
        return (self.reviews.pop(0) if self.reviews else verdict(confidence=0.9)), "review-session"

    def _fake_repair(self, *_: Any, **__: Any) -> tuple[str, str]:
        return VALID_DEBUG_OUTPUT, "session-1"

    def _fake_mcode(self, _task: Any, _workdir: Any, _args: Any, _root: Any, prompt_override: str = "", **__: Any) -> str:
        self.mcode_prompts.append(prompt_override)
        if isinstance(self.mcode_answer, Exception):
            raise self.mcode_answer
        return self.mcode_answer

    def _run(self, initial: str = VALID_DEBUG_OUTPUT) -> tuple[Any, ...]:
        task = {"id": "T1", "operation": "dispatch", "request": dict(REQUEST)}
        return self.worker._validate_and_repair(task, self.work, self.args, self.root, self.root, self.root, (initial, "session-1"))

    def _final(self) -> dict:
        return json.loads((self.work / "final-result.json").read_text(encoding="utf-8"))

    def test_a_confident_review_publishes_the_first_result(self) -> None:
        self.reviews.append(verdict(confidence=0.9))
        summary, report, _session, verdict_value = self._run()
        self.assertEqual(summary, "已判断为 bugfix，已经帮你联系研发处理。")
        self.assertIn("支付回调没有到达", report)
        self.assertNotIn("escalation", verdict_value)
        self.assertEqual(self.mcode_prompts, [])

    def test_a_low_confidence_review_is_replaced_by_the_mcode_analysis(self) -> None:
        self.reviews.append(verdict(confidence=0.4))
        _summary, report, _session, verdict_value = self._run()
        self.assertIn("回调网关重试队列积压", report)
        self.assertNotIn("支付回调没有到达", report)
        self.assertEqual(verdict_value["escalation"]["status"], "replaced")
        self.assertEqual(verdict_value["escalation"]["original_analysis"]["root_cause"], "支付回调没有到达")
        self.assertEqual(verdict_value["escalation"]["reanalysis"]["root_cause"], "回调网关重试队列积压")
        self.assertFalse(verdict_value["escalation"]["root_cause_agrees"])
        self.assertEqual(self._final()["supervisor"]["escalation"]["status"], "replaced")
        self.assertIn("独立重分析", self.mcode_prompts[0])
        attempts = json.loads((self.work / "verification-attempts.json").read_text(encoding="utf-8"))["attempts"]
        self.assertEqual(attempts[0]["escalation"], "replaced")

    def test_matching_root_causes_are_marked_as_agreeing(self) -> None:
        self.reviews.append(verdict(confidence=0.4))
        self.mcode_answer = MCODE_OUTPUT.replace("回调网关重试队列积压", "支付回调没有到达")
        _summary, report, _session, verdict_value = self._run()
        self.assertEqual(verdict_value["escalation"]["status"], "replaced")
        self.assertEqual(verdict_value["escalation"]["root_cause_agrees"], True)
        self.assertEqual(verdict_value["escalation"]["original_analysis"]["category"], "bugfix")

    def test_an_invalid_mcode_answer_keeps_the_first_result(self) -> None:
        self.reviews.append(verdict(confidence=0.4))
        self.mcode_answer = MCODE_OUTPUT.replace("证据：", "说明：")
        _summary, report, _session, verdict_value = self._run()
        self.assertIn("支付回调没有到达", report)
        self.assertEqual(verdict_value["escalation"]["status"], "rejected_output")
        self.assertTrue(verdict_value["escalation"]["reason"][0].startswith("DEBUG_EVIDENCE_SECTION"), verdict_value["escalation"])

    def test_an_unusable_mcode_run_keeps_the_first_result(self) -> None:
        self.reviews.append(verdict(confidence=0.4))
        self.mcode_answer = self.worker.WorkerError("MCODE_TIMEOUT", "MCode Worker 超时；已保留原结果。")
        _summary, report, _session, verdict_value = self._run()
        self.assertIn("支付回调没有到达", report)
        self.assertEqual(verdict_value["escalation"], {"status": "failed", "confidence": 0.4, "threshold": 0.7, "reason": "MCODE_TIMEOUT"})

    def test_nothing_is_escalated_when_the_review_is_switched_off(self) -> None:
        self.args.supervisor_max_rounds = 0
        _summary, report, _session, verdict_value = self._run()
        self.assertIn("支付回调没有到达", report)
        self.assertEqual(verdict_value["status"], "disabled")
        self.assertEqual(self.mcode_prompts, [])
