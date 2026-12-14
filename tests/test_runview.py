#!/usr/bin/env python3
"""What the panel says about a task is read off its record: who is at work, how it ended."""

from __future__ import annotations

import ast
import importlib.util
import json
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def load(relative: str) -> types.ModuleType:
    """Import a script from this repository under a throwaway module name."""
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_test_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


runview = load("plugins/hlj-team/runview.py")

T0 = datetime(2026, 12, 14, 7, 40, 0, tzinfo=timezone.utc)
NOW = T0 + timedelta(minutes=30)


def line(stage: str, message: str, seconds: float) -> dict[str, Any]:
    return {"stage": stage, "message": message, "time": (T0 + timedelta(seconds=seconds)).isoformat(), "operation_id": "op-1"}


def task(status: str = "running", stage: str = "", message: str = "", history: Any = (), **extra: Any) -> dict[str, Any]:
    """A task row the way the store writes it: the latest line on the row, the ones before it in the history."""
    return {
        "id": "HLJ-T1", "status": status, "operation": "dispatch", "operation_id": "op-1", "platform": "panel", "chat_id": "panel", "chat_type": "dm",
        "created_at": T0.isoformat(), "updated_at": NOW.isoformat(), "progress_stage": stage, "progress_message": message,
        "progress_updated_at": NOW.isoformat(), "progress_history": list(history), "worker_pid": None, "worker_restart_count": 0,
        "request": {"question": "订单 C33012184nODXv2 付款失败", "task_type": "debug", "environment": "prod", "service": "order", "minutes": 60},
        **extra,
    }


EVIDENCE = [line("preparing", "准备技能和代码仓库上下文", 0), line("sls_query", "正在查询 AgentScope SLS 日志", 12),
            line("sls_ready", "SLS 日志已取得，准备交给 ZCode", 48), line("provider_route", "主线路 primary，备用线路 deepseek", 49)]
ANALYSIS = [line("zcode_started", "ZCode Worker 已启动", 50), line("zcode_tool", "ZCode 正在执行工具：sls-log-query", 95),
            line("zcode_result", "ZCode 已生成结果，进入后台校验", 262)]
RULES = line("validating", "正在校验 Worker 的结论、证据和发布格式", 263)
TRIAGE = [line("validating", "三个模型正在独立定位问题代码", 266), line("validating", "三个模型指向同一处：pay-callback/handler.go", 330)]
VALIDATED = line("validated", "Worker 输出已通过逻辑校验", 338)
REVIEW = [line("review_started", "独立复核已启动", 335), line("reviewing", "输出已通过运行时校验，正在进行独立复核", 370)]


def states(view: dict[str, Any]) -> dict[str, str]:
    return {step["key"]: step["state"] for step in view["steps"]}


def step(view: dict[str, Any], key: str) -> dict[str, Any]:
    return next(item for item in view["steps"] if item["key"] == key)


class TimeTest(unittest.TestCase):
    def test_every_stage_the_worker_reports_by_name_belongs_to_a_step(self) -> None:
        # A stage the view does not know would be narrated under a bare "进度"; a new one must be placed here.
        tree = ast.parse((ROOT / "plugins" / "hlj-team" / "bin" / "worker.py").read_text(encoding="utf-8"))
        stages = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"_progress", "update_progress"} and len(node.args) >= 3:
                argument = node.args[-2] if node.func.id == "update_progress" else node.args[1]
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    stages.add(argument.value)
        self.assertTrue(stages)
        self.assertEqual(sorted(stages - set(runview.STAGE_STEP)), [])
    def test_a_time_without_a_zone_is_read_as_utc_and_shown_in_beijing(self) -> None:
        parsed = runview.parse_time("2026-12-14T07:40:00")
        self.assertEqual(parsed, T0)
        self.assertEqual(runview.beijing("2026-12-14T07:40:00Z"), "12-14 15:40:00")

    def test_what_cannot_be_read_is_unknown_rather_than_a_crash(self) -> None:
        self.assertIsNone(runview.parse_time(""))
        self.assertIsNone(runview.parse_time("昨天下午"))
        self.assertEqual(runview.beijing(None), "--")

    def test_durations_read_the_way_people_say_them(self) -> None:
        self.assertEqual(runview.elapsed(45), "45 秒")
        self.assertEqual(runview.elapsed(125), "2 分 5 秒")
        self.assertEqual(runview.elapsed(3725), "1 小时 2 分")
        self.assertEqual(runview.elapsed(None), "--")


class DeriveTest(unittest.TestCase):
    def test_a_queued_task_is_waiting_and_nothing_is_at_work(self) -> None:
        view = runview.derive(task(status="queued", stage="starting", message="已建任务"), now=NOW)
        self.assertEqual(states(view), {"intake": "done", **{key: "pending" for key in ("evidence", "analysis", "check", "triage", "review", "escalation", "closing")}})
        self.assertEqual(step(view, "intake")["note"], "已入队，等待启动")
        self.assertIsNone(view["current"])
        self.assertEqual((view["status"], view["status_label"]), ("queued", "排队中"))

    def test_a_queued_task_ignores_what_an_earlier_run_left_behind(self) -> None:
        # A follow-up puts a finished task back in the queue; its history still tells the first run.
        view = runview.derive(task(status="queued", stage="worker_retry", message="Worker 已启动", history=EVIDENCE + ANALYSIS), now=NOW)
        self.assertEqual(states(view)["analysis"], "pending")
        self.assertIsNone(view["current"])

    def test_the_step_at_work_is_the_latest_line_and_the_ones_before_it_are_done(self) -> None:
        latest = line("zcode_tool", "ZCode 正在执行工具：sls-log-query", 95)
        view = runview.derive(task(stage="zcode_tool", message=latest["message"], history=EVIDENCE + [line("zcode_started", "ZCode Worker 已启动", 50)]), now=NOW)
        self.assertEqual(states(view), {"intake": "done", "evidence": "done", "analysis": "running", "check": "pending", "triage": "pending", "review": "pending", "escalation": "pending", "closing": "pending"})
        self.assertEqual((view["current"]["key"], view["current"]["note"]), ("analysis", "ZCode 正在执行工具：sls-log-query"))
        self.assertEqual(step(view, "analysis")["state_label"], "进行中")
        self.assertEqual(view["repairs"], 0)

    def test_handing_over_to_the_check_closes_the_analysis(self) -> None:
        view = runview.derive(task(stage=RULES["stage"], message=RULES["message"], history=EVIDENCE + ANALYSIS), now=NOW)
        self.assertEqual(states(view), {"intake": "done", "evidence": "done", "analysis": "done", "check": "running", "triage": "pending", "review": "pending", "escalation": "pending", "closing": "pending"})
        self.assertEqual(view["current"]["key"], "check")

    def test_the_three_models_are_a_step_of_their_own_inside_the_validating_stage(self) -> None:
        view = runview.derive(task(stage="validating", message=TRIAGE[0]["message"], history=EVIDENCE + ANALYSIS + [RULES]), now=NOW)
        self.assertEqual(states(view)["check"], "done")
        self.assertEqual((states(view)["triage"], view["current"]["key"]), ("running", "triage"))

    def test_a_repair_goes_back_to_the_analysis_and_is_counted(self) -> None:
        view = runview.derive(task(
            stage="zcode_started", message="ZCode Worker 已启动",
            history=EVIDENCE + ANALYSIS + [RULES, line("repairing", "输出未通过后台校验，正在同一会话修复（第 1 轮）", 264)]), now=NOW)
        self.assertEqual(states(view), {"intake": "done", "evidence": "done", "analysis": "running", "check": "pending", "triage": "pending", "review": "pending", "escalation": "pending", "closing": "pending"})
        self.assertEqual(view["repairs"], 1)

    def test_the_lines_of_one_analysis_are_not_mistaken_for_new_runs(self) -> None:
        view = runview.derive(task(stage="zcode_response", message="ZCode 正在整理可交付结果", history=EVIDENCE + [line("zcode_started", "ZCode Worker 已启动", 50), line("zcode_model", "ZCode 正在请求 GLM 模型", 51), line("zcode_tool", "ZCode 正在执行工具：grep", 168)]), now=NOW)
        self.assertEqual(view["repairs"], 0)

    def test_the_model_route_is_named_under_the_analysis(self) -> None:
        view = runview.derive(task(stage="zcode_started", message="ZCode Worker 已启动", history=EVIDENCE), {"provider_route": {"model": "glm-5.3", "route": "primary"}}, NOW)
        self.assertEqual(step(view, "analysis")["sub"], "glm-5.3 · primary")

    def test_mcode_that_is_adopted_puts_the_review_back_to_work(self) -> None:
        adopted = line("escalated", "MCode 独立重分析已通过校验和独立复核，采用其结果", 500)
        history = EVIDENCE + ANALYSIS + [RULES] + TRIAGE + REVIEW + [line("mcode_started", "复核置信度偏低，正在交给 MCode 独立重分析", 395), line("escalation_review", "MCode 的重分析已通过校验，正在独立复核", 470)]
        view = runview.derive(task(stage=adopted["stage"], message=adopted["message"], history=history), now=NOW)
        self.assertEqual((states(view)["check"], states(view)["triage"], states(view)["review"], states(view)["escalation"]), ("done", "done", "running", "done"))
        self.assertEqual(view["current"]["note"], "复核 MCode 的重分析")
        self.assertEqual(step(view, "escalation")["note"], adopted["message"])
        # And once the task ends, with no file to settle it.
        done = task(status="succeeded", stage="completed", message="完成", history=history + [adopted, VALIDATED, line("completed", "完成", 505)])
        self.assertEqual(states(runview.derive(done, {}, NOW))["escalation"], "done")

    def test_a_task_whose_process_is_gone_is_shown_as_interrupted_not_at_work(self) -> None:
        view = runview.derive(task(stage="sls_query", message="正在查询 AgentScope SLS 日志", history=EVIDENCE[:1], worker_stale=True), now=NOW)
        self.assertEqual(states(view)["evidence"], "stalled")
        self.assertEqual([key for key, state in states(view).items() if state == "running"], [])
        self.assertEqual((view["current"]["key"], view["current"]["stalled"]), ("evidence", True))
        self.assertEqual(step(view, "evidence")["state_label"], "中断")

    def test_mcode_that_is_turned_down_leaves_the_original_result_in_place(self) -> None:
        history = EVIDENCE + ANALYSIS + [RULES] + TRIAGE + REVIEW + [line("mcode_started", "复核置信度偏低，正在交给 MCode 独立重分析", 390),
                                                                   line("escalation_rejected", "MCode 的重分析没有通过独立复核，保留原结果", 450)]
        view = runview.derive(task(stage=VALIDATED["stage"], message=VALIDATED["message"], history=history), now=NOW)
        self.assertEqual(states(view)["escalation"], "kept")
        self.assertEqual(step(view, "escalation")["note"], "MCode 的重分析没有通过独立复核，保留原结果")
        self.assertEqual(step(view, "escalation")["state_label"], "未采纳")
        self.assertEqual(view["current"]["key"], "closing")
        # While the original result is being written down, that is the step at work.
        turned_down = runview.derive(task(stage="escalation_rejected", message="MCode 的重分析没有通过独立复核，保留原结果", history=history[:-1]), now=NOW)
        self.assertEqual((states(turned_down)["escalation"], turned_down["current"]["key"], turned_down["current"]["note"]), ("kept", "closing", "保留原结果，准备结案"))

    def test_a_running_task_always_has_a_step_at_work(self) -> None:
        # A record that says running after its last line closed a step: the next one in order is at work.
        view = runview.derive(task(status="running", stage="completed", message="完成"), now=NOW)
        self.assertEqual((view["current"]["key"], view["current"]["note"]), ("closing", "正在处理"))

    def test_a_review_that_still_doubts_is_shown_and_the_task_is_closed_unverified(self) -> None:
        doubt = "复核仍有疑点：结果不作为结论发布，已附复核意见转研发确认"
        view = runview.derive(task(stage="review_failed", message=doubt, history=EVIDENCE + ANALYSIS + [RULES] + TRIAGE + REVIEW), now=NOW)
        self.assertEqual((states(view)["review"], step(view, "review")["state_label"]), ("doubt", "有疑点"))
        self.assertEqual(step(view, "review")["note"], doubt)
        self.assertEqual(view["current"]["note"], "复核仍有疑点，按未验证发布")

    def test_a_failure_fails_the_step_at_work_and_the_rest_never_ran(self) -> None:
        # A failure is written to the row alone; the history has no line of its own.
        view = runview.derive(task(status="failed", stage="failed", message="模型中转站返回 HTTP 502", history=EVIDENCE[:3] + [line("zcode_model", "ZCode 正在请求 GLM 模型", 43)]), now=NOW)
        self.assertEqual(states(view), {"intake": "done", "evidence": "done", "analysis": "failed", "check": "skipped", "triage": "skipped", "review": "skipped", "escalation": "skipped", "closing": "done"})
        self.assertEqual(step(view, "closing")["note"], "以失败结案")
        self.assertIsNone(view["current"])
        self.assertEqual([key for key, state in states(view).items() if state == "skipped" and step(view, key)["note"] != "未开启"], [])

    def test_a_task_that_never_got_to_the_logs_fails_there(self) -> None:
        view = runview.derive(task(status="failed", stage="failed", message="日志查询密钥无效", history=[line("sls_query", "正在查询 AgentScope SLS 日志", 10)]), now=NOW)
        self.assertEqual([key for key, state in states(view).items() if state == "failed"], ["evidence"])

    def test_a_finished_task_reads_what_never_ran_as_switched_off(self) -> None:
        view = runview.derive(task(status="succeeded", stage="completed", message="完成", history=EVIDENCE + ANALYSIS + [RULES] + TRIAGE + [VALIDATED]), now=NOW)
        self.assertEqual(states(view), {"intake": "done", "evidence": "done", "analysis": "done", "check": "done", "triage": "done", "review": "skipped", "escalation": "skipped", "closing": "done"})
        self.assertEqual((step(view, "review")["note"], step(view, "escalation")["note"]), ("未开启", "未开启"))
        self.assertEqual(step(view, "triage")["state_label"], "完成")

    def test_the_files_settle_what_the_progress_lines_leave_open(self) -> None:
        history = EVIDENCE + ANALYSIS + [RULES] + TRIAGE + [VALIDATED]
        adopted = {"final_result": {"valid": True, "supervisor": {"status": "passed", "confidence": 0.9, "triage": {"status": "conflict"}, "escalation": {"status": "replaced"}}}}
        view = runview.derive(task(status="succeeded", stage="completed", message="完成", history=history), adopted, NOW)
        self.assertEqual((states(view)["triage"], states(view)["escalation"]), ("done", "done"))
        self.assertEqual(step(view, "escalation")["note"], "已采纳 MCode 的重分析")
        turned_down = {"final_result": {"valid": True, "supervisor": {"status": "passed", "triage": {"status": "agreed"}, "escalation": {"status": "review_rejected"}}}}
        view = runview.derive(task(status="succeeded", stage="completed", message="完成", history=history), turned_down, NOW)
        self.assertEqual(states(view)["escalation"], "kept")
        self.assertEqual(step(view, "escalation")["note"], "review_rejected")

    def test_a_claimed_task_that_has_said_nothing_sits_at_the_first_step(self) -> None:
        view = runview.derive(task(status="running"), now=NOW)
        self.assertEqual((view["current"]["key"], view["current"]["note"]), ("evidence", "等待 Worker 报告进度"))

    def test_a_task_with_no_record_at_all_reads_as_ended_how_the_row_says(self) -> None:
        view = runview.derive(task(status="succeeded"), now=NOW)
        self.assertEqual(states(view), {"intake": "done", **{key: "skipped" for key in ("evidence", "analysis", "check", "triage", "review", "escalation")}, "closing": "done"})

    def test_the_view_travels_as_json(self) -> None:
        # The page reads the view as text; a moment leaves as a string, never as a datetime.
        for row in (task(stage="zcode_tool", message="ZCode 正在执行工具：sls-log-query", history=EVIDENCE), task(status="failed", stage="failed", message="模型中转站返回 HTTP 502", history=EVIDENCE)):
            view = json.loads(json.dumps(runview.derive(row, {"provider_route": {"model": "glm-5.3"}}, NOW), ensure_ascii=False))
            self.assertEqual(step(view, "analysis")["since"], (T0 + timedelta(seconds=48)).isoformat())
            self.assertIsNone(step(view, "check")["since"])


class ConversationTest(unittest.TestCase):
    def test_the_conversation_groups_what_each_agent_said_in_turn(self) -> None:
        history = EVIDENCE + ANALYSIS
        blocks = runview.conversation(task(stage="validating", message="正在校验 Worker 的结论、证据和发布格式", history=history))
        self.assertEqual([block["kind"] for block in blocks], ["question", "agent", "agent", "agent"])
        self.assertEqual(blocks[0]["text"], "订单 C33012184nODXv2 付款失败")
        self.assertEqual(blocks[0]["params"], {"task_type": "debug", "environment": "prod", "service": "order", "minutes": 60})
        # The analysis is at work from the hand-over line on, not from its own latest line.
        self.assertEqual([(block["step"], len(block["entries"])) for block in blocks[1:]], [("evidence", 3), ("analysis", 4), ("check", 1)])
        self.assertEqual(blocks[1]["entries"][1]["text"], "正在查询 AgentScope SLS 日志")
        view = runview.derive(task(stage="validating", message="正在校验 Worker 的结论、证据和发布格式", history=history), now=NOW)
        self.assertEqual(step(view, "analysis")["since"], (T0 + timedelta(seconds=48)).isoformat())

    def test_the_latest_line_on_the_row_is_part_of_the_conversation(self) -> None:
        # Between two progress lines, the row alone knows what the agent is doing right now.
        blocks = runview.conversation(task(stage="sls_query", message="正在查询 AgentScope SLS 日志", history=EVIDENCE[:1]))
        self.assertEqual(blocks[-1]["entries"][-1]["text"], "正在查询 AgentScope SLS 日志")

    def test_a_new_run_of_the_same_task_starts_a_group_of_its_own(self) -> None:
        history = EVIDENCE + [line("zcode_started", "ZCode Worker 已启动", 50), {**line("preparing", "准备技能和代码仓库上下文", 600), "operation_id": "op-2"}]
        blocks = runview.conversation(task(stage="preparing", message="准备技能和代码仓库上下文", history=history, operation="followup", operation_id="op-2", followup_prompt="这个订单后来补单成功了吗"))
        self.assertEqual([block["kind"] for block in blocks], ["question", "followup", "agent", "agent", "agent"])
        self.assertEqual([(block["step"], block["operation"]) for block in blocks[2:]], [("evidence", "op-1"), ("analysis", "op-1"), ("evidence", "op-2")])

    def test_a_finished_task_ends_with_its_result(self) -> None:
        row = task(status="succeeded", stage="completed", message="完成", history=EVIDENCE, result_text="===FEEDBACK===\n给顾问看的话\n===REPORT===\n线索：订单 C33012184nODXv2", result_summary="给顾问看的话")
        blocks = runview.conversation(row, {"final_result": {"supervisor": {"status": "passed", "confidence": 0.8, "triage": {"status": "agreed"}}}})
        self.assertEqual(blocks[-1]["kind"], "result")
        self.assertEqual((blocks[-1]["summary"], blocks[-1]["report"]), ("给顾问看的话", "线索：订单 C33012184nODXv2"))
        self.assertEqual((blocks[-1]["confidence"], blocks[-1]["review"], blocks[-1]["triage"]), (0.8, "passed", "agreed"))
        # How it ended is the result's to say: the closing line is not repeated as narration.
        self.assertEqual([block["kind"] for block in blocks], ["question", "agent", "agent", "result"])

    def test_a_failed_task_ends_with_why(self) -> None:
        row = task(status="failed", stage="failed", message="模型中转站返回 HTTP 502", history=EVIDENCE, failure_code="PROVIDER_UPSTREAM_UNAVAILABLE", failure_message="模型中转站返回 HTTP 502")
        blocks = runview.conversation(row, {"validation_error": {"errors": ["结论缺少证据"]}})
        self.assertEqual((blocks[-1]["kind"], blocks[-1]["status"]), ("result", "failed"))
        self.assertEqual((blocks[-1]["failure_code"], blocks[-1]["failure_message"], blocks[-1]["errors"]), ("PROVIDER_UPSTREAM_UNAVAILABLE", "模型中转站返回 HTTP 502", ["结论缺少证据"]))

    def test_the_report_of_a_result_without_markers_is_the_whole_text(self) -> None:
        self.assertEqual(runview.split_result("只有报告"), ("", "只有报告"))
        self.assertEqual(runview.split_result("===FEEDBACK===\n短话\n===REPORT===\n长报告"), ("短话", "长报告"))


class DemoTest(unittest.TestCase):
    """The scripted tasks go through the same derivation as real ones, so every state they show is one it can produce."""

    def moment(self, seconds: float) -> datetime:
        return T0 + timedelta(seconds=seconds)

    def check(self, now: datetime) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        entries = runview.demo_tasks(now)
        for row, artifacts in entries:
            view = runview.derive(row, artifacts, now)
            at_work = [key for key, state in states(view).items() if state == "running"]
            if view["status"] == "running" and not row["worker_stale"]:
                self.assertEqual(at_work, [view["current"]["key"]], row["id"])
            else:
                self.assertEqual(at_work, [], row["id"])
            if view["status"] in {"succeeded", "failed"}:
                self.assertFalse({state for state in states(view).values()} & {"pending", "running"}, row["id"])
            if view["status"] == "failed":
                self.assertEqual([key for key, state in states(view).items() if state == "failed"], ["analysis"], row["id"])
            if view["status"] == "queued":
                self.assertIsNone(view["current"], row["id"])
            self.assertEqual(len(view["steps"]), len(runview.PIPELINE))
            json.dumps([view, runview.conversation(row, artifacts)])
        return entries

    def test_every_moment_of_the_cycle_is_a_consistent_picture(self) -> None:
        seen = set()
        for seconds in range(0, 721, 5):
            for row, artifacts in self.check(self.moment(seconds)):
                seen.add((row["id"], row["status"]))
        self.assertEqual(len({task_id for task_id, _ in seen}), 9)
        self.assertIn(("DEMO-08", "queued"), seen)

    def test_the_demo_shows_every_ending(self) -> None:
        endings = set()
        for seconds in range(0, 721, 5):
            for row, artifacts in self.check(self.moment(seconds)):
                view = runview.derive(row, artifacts, self.moment(seconds))
                if view["status"] == "succeeded":
                    endings.add((view["triage"], view["review"], view["escalation"], view["repairs"] > 0))
                elif view["status"] == "failed":
                    endings.add(("failed", step(view, "analysis")["state"], view["repairs"] > 0))
        self.assertIn(("done", "skipped", "skipped", False), endings)  # the three models agreed, no review needed
        self.assertIn(("done", "done", "done", False), endings)  # MCode was adopted
        self.assertIn(("done", "done", "kept", False), endings)  # MCode was turned down
        self.assertIn(("done", "doubt", "skipped", True), endings)  # the review still doubts after a repair
        self.assertIn(("skipped", "skipped", "skipped", True), endings)  # a consultation repaired by the fixed rules
        self.assertIn(("failed", "failed", False), endings)

    def test_a_task_whose_process_is_gone_is_the_one_state_to_act_on(self) -> None:
        row = next(row for row, _ in runview.demo_tasks(self.moment(0)) if row["id"] == "DEMO-09")
        self.assertTrue(row["worker_stale"])
        self.assertEqual(row["status"], "running")

    def test_the_demo_never_claims_a_real_recipient(self) -> None:
        for row, _ in runview.demo_tasks(self.moment(0)):
            self.assertEqual((row["platform"], row["chat_id"], row["chat_type"]), ("demo", "demo", "dm"))
            self.assertTrue(row["request"]["question"])


if __name__ == "__main__":
    unittest.main()
