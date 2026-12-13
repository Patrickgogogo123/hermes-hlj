#!/usr/bin/env python3
"""The evidence gate: what a run is allowed to reason from, checked before any model runs."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def load(relative: str) -> types.ModuleType:
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_evidence_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec_loader(spec)
    spec.loader.exec_module(module)
    return module


def spec_loader(spec: Any) -> bool:
    return spec.loader is not None


class EvidenceGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        # Not created: a deployment without a code snapshot.
        self.code = self.root / "repos"
        self.worker = load("plugins/hlj-team/bin/worker.py")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _task(self, task_type: str = "debug", **fields: Any) -> dict[str, Any]:
        request = {
            "task_type": task_type, "environment": "prod", "service": "order",
            "minutes": 60, "limit": 20, "trace_id": "", "keyword": "",
            "question": "订单 C33012184nODXv2 付款失败",
        }
        request.update(fields)
        return {"operation": "dispatch", "request": request}

    def _write(self, name: str, value: Any) -> None:
        (self.work / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def test_logs_make_the_evidence_sufficient(self) -> None:
        self._write("sls-query-result.json", {"ok": True, "logs": [{"line": "a"}, {"line": "b"}]})
        assessment = self.worker._evidence_gate(self._task(), self.work, self.code)
        self.assertEqual(assessment["level"], "sufficient")
        self.assertEqual(assessment["sls"]["entries"], 2)
        # Logs are enough to run; the missing code snapshot is still stated.
        self.assertEqual(assessment["missing"], ["代码：没有挂载代码快照，无法检索实现"])

    def test_a_counter_counts_as_logs(self) -> None:
        self._write("sls-query-result.json", {"ok": True, "total": 5})
        assessment = self.worker._evidence_gate(self._task(), self.work, self.code)
        self.assertEqual(assessment["level"], "sufficient")

    def test_a_debug_task_with_nothing_to_reason_from_is_refused(self) -> None:
        with self.assertRaises(self.worker.WorkerError) as caught:
            self.worker._evidence_gate(self._task(), self.work, self.code)
        self.assertEqual(caught.exception.code, "EVIDENCE_INSUFFICIENT")
        self.assertIn("未查询日志", str(caught.exception))
        self.assertIn("代码快照", str(caught.exception))

    def test_an_empty_log_result_is_still_refused_without_code(self) -> None:
        self._write("sls-query-result.json", {"ok": True, "logs": []})
        with self.assertRaises(self.worker.WorkerError) as caught:
            self.worker._evidence_gate(self._task(), self.work, self.code)
        self.assertEqual(caught.exception.code, "EVIDENCE_INSUFFICIENT")
        self.assertIn("没有查到任何日志", str(caught.exception))

    def test_a_failed_query_is_reported_as_missing_logs(self) -> None:
        self._write("sls-query-error.json", {"attempts": 3})
        with self.assertRaises(self.worker.WorkerError) as caught:
            self.worker._evidence_gate(self._task(), self.work, self.code)
        self.assertIn("SLS 查询失败", str(caught.exception))

    def test_an_unreadable_response_shape_is_never_read_as_empty(self) -> None:
        # A wrong "no logs" would stop a task that actually had evidence.
        self._write("sls-query-result.json", {"ok": True, "unexpected": {"shape": 1}})
        assessment = self.worker._evidence_gate(self._task(), self.work, self.code)
        self.assertEqual(assessment["sls"]["status"], "unknown")
        self.assertEqual(assessment["level"], "unknown")

    def test_a_code_snapshot_alone_is_partial_and_still_runs(self) -> None:
        self.code.mkdir()
        assessment = self.worker._evidence_gate(self._task(), self.work, self.code)
        self.assertEqual(assessment["level"], "partial")
        self.assertTrue(any(item.startswith("日志：") for item in assessment["missing"]))

    def test_customer_data_alone_is_partial_and_still_runs(self) -> None:
        self._write("hplus-query-result.json", {"ok": True, "result": "客户资料"})
        assessment = self.worker._evidence_gate(self._task(), self.work, self.code)
        self.assertEqual(assessment["level"], "partial")

    def test_a_consultation_task_is_never_refused(self) -> None:
        assessment = self.worker._evidence_gate(self._task("consultation"), self.work, self.code)
        self.assertEqual(assessment["level"], "missing")

    def test_a_consultation_task_is_not_told_it_lacks_logs(self) -> None:
        # It never queries logs, so "no logs" is not a gap in its evidence.
        assessment = self.worker._evidence_assessment(self._task("consultation"), self.work, self.code)
        self.assertEqual(assessment["missing"], ["代码：没有挂载代码快照，无法检索实现"])
        self.assertEqual(assessment["sls"]["detail"], "该任务类型不查日志")

    def test_the_assessment_is_written_to_the_work_directory(self) -> None:
        self._write("sls-query-result.json", {"ok": True, "logs": [{"line": "a"}]})
        self.worker._evidence_gate(self._task(), self.work, self.code)
        stored = json.loads((self.work / "evidence-assessment.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["level"], "sufficient")
        self.assertEqual(stored["sls"]["status"], "ok")

    def test_a_broken_result_file_is_unknown_not_empty(self) -> None:
        (self.work / "sls-query-result.json").write_text("not json at all", encoding="utf-8")
        assessment = self.worker._evidence_assessment(self._task(), self.work, self.code)
        self.assertEqual(assessment["sls"]["status"], "unknown")


class EvidenceBoundaryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.code = self.root / "repos"
        self.code.mkdir()
        self.worker = load("plugins/hlj-team/bin/worker.py")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _task(self, level: str = "partial", missing: list[str] | None = None) -> dict[str, Any]:
        return {
            "operation": "dispatch",
            "request": {
                "task_type": "debug", "environment": "prod", "service": "order",
                "minutes": 60, "limit": 20, "trace_id": "", "keyword": "",
                "question": "订单 C33012184nODXv2 付款失败",
            },
            "evidence": {
                "level": level,
                "missing": ["日志：没有订单号、traceId 或关键词，未查询日志"] if missing is None else missing,
            },
        }

    def test_the_boundary_reaches_the_analysis_prompt(self) -> None:
        prompt = self.worker._prompt(self._task(), self.code)
        self.assertIn("证据边界", prompt)
        self.assertIn("未查询日志", prompt)
        self.assertIn("不得编造订单号", prompt)

    def test_a_run_without_gaps_gets_no_boundary(self) -> None:
        self.assertNotIn("证据边界", self.worker._prompt(self._task("sufficient", []), self.code))

    def test_a_gap_is_stated_even_when_the_logs_are_there(self) -> None:
        prompt = self.worker._prompt(
            self._task("sufficient", ["代码：没有挂载代码快照，无法检索实现"]), self.code,
        )
        self.assertIn("证据边界", prompt)
        self.assertIn("代码快照", prompt)

    def test_the_reviewer_sees_the_same_boundary(self) -> None:
        prompt = self.worker._review_prompt(self._task(), self.work, "反馈摘要", "研发报告", "lenient")
        self.assertIn("证据边界", prompt)
        self.assertIn("不得编造订单号", prompt)

    def test_the_second_pass_carries_the_boundary_too(self) -> None:
        prompt = self.worker._escalation_prompt(self._task(), self.code, {"confidence": 0.4})
        self.assertIn("证据边界", prompt)

    def test_the_asker_is_told_what_to_supply(self) -> None:
        clues = load("plugins/hlj-team/clues.py")
        message = clues.failure_feedback("debug", "EVIDENCE_INSUFFICIENT")
        self.assertIn("订单号", message)
        self.assertIn("手机号", message)
        self.assertNotIn("错误码", message)


if __name__ == "__main__":
    unittest.main()
