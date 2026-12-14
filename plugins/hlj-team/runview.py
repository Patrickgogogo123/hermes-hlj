#!/usr/bin/env python3
"""Read a task record the way an operator does: which agent is at work, what it last said, how it ended.

Pure functions over the task row and the files in its task directory. The panel and
the demo replay both come through here, so what the demo shows is what a real run shows.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

# One task passes through these in order. A step may be skipped (switched off, or not
# needed) and the analysis may run again after a repair; both are read off the record.
PIPELINE: tuple[tuple[str, str, str], ...] = (
    ("intake", "建任务", "面板"),
    ("evidence", "取证", "SLS 日志 · 数仓"),
    ("analysis", "主分析", "Worker"),
    ("check", "校验", "固定规则"),
    ("triage", "三模型定位", "deepseek · qwen · glm"),
    ("review", "独立复核", "新会话"),
    ("escalation", "MCode 重分析", "MiniMax"),
    ("closing", "结案", "写入任务记录"),
)
INDEX = {key: index for index, (key, _, _) in enumerate(PIPELINE)}
ANALYSIS, CHECK, TRIAGE, REVIEW, ESCALATION, CLOSING = (INDEX[key] for key in ("analysis", "check", "triage", "review", "escalation", "closing"))

# Which step a progress stage belongs to.
STAGE_STEP = {
    "starting": "intake",
    "preparing": "evidence", "sls_query": "evidence", "sls_ready": "evidence", "context_ready": "evidence",
    "provider_route": "analysis", "zcode_started": "analysis", "zcode_model": "analysis", "zcode_reasoning": "analysis",
    "zcode_tool": "analysis", "zcode_tool_done": "analysis", "zcode_response": "analysis", "zcode_result": "analysis",
    "zcode_analysis": "analysis", "zcode_retry": "analysis", "repairing": "analysis", "worker_retry": "analysis", "provider_fallback": "analysis",
    "validating": "check",
    "review_started": "review", "reviewing": "review", "review_failed": "review",
    "mcode_started": "escalation", "escalation_review": "escalation", "escalated": "escalation",
    "escalation_rejected": "escalation", "escalation_failed": "escalation",
    "validated": "closing", "publishing": "closing", "reporting": "closing", "completed": "closing", "failed": "closing",
}
STATE_LABEL = {
    "pending": "等待", "running": "进行中", "done": "完成", "skipped": "未开启",
    "kept": "未采纳", "doubt": "有疑点", "stalled": "中断", "failed": "失败",
}
STATUS_LABEL = {"queued": "排队中", "running": "运行中", "succeeded": "已完成", "failed": "失败"}
TYPE_LABEL = {"auto": "排查", "debug": "Bug 排障", "consultation": "使用咨询", "requirement": "需求分析"}
SOURCE_LABEL = {"panel": "面板", "wecom": "企业微信", "selftest": "自测", "demo": "演示"}
FEEDBACK_MARKER, REPORT_MARKER = "===FEEDBACK===", "===REPORT==="


def parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def beijing(value: Any) -> str:
    """A moment as people read it in the logs: 12-14 15:02."""
    parsed = parse_time(value)
    return parsed.astimezone(timezone(timedelta(hours=8))).strftime("%m-%d %H:%M:%S") if parsed else "--"


def elapsed(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "--"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} 秒"
    if seconds < 3600:
        return f"{seconds // 60} 分 {seconds % 60} 秒"
    return f"{seconds // 3600} 小时 {(seconds % 3600) // 60} 分"


def _events(task: dict[str, Any]) -> list[dict[str, Any]]:
    history = [entry for entry in (task.get("progress_history") or []) if isinstance(entry, dict)]
    events = list(history)
    stage, message = str(task.get("progress_stage") or ""), str(task.get("progress_message") or "")
    # The row always carries the latest stage; the history is trimmed at a hundred entries,
    # and a failure is written to the row without a line of its own in the history.
    if stage and not (events and events[-1].get("stage") == stage and events[-1].get("message") == message):
        events.append({"stage": stage, "message": message, "time": task.get("progress_updated_at") or task.get("updated_at"), "operation_id": task.get("operation_id")})
    return events


def _step_of(stage: str, message: str) -> int | None:
    # The Worker reports "validating" for both the fixed rules and the three-model step.
    if stage == "validating" and "三个模型" in message:
        return TRIAGE
    key = STAGE_STEP.get(stage)
    return INDEX[key] if key else None


def _finish(steps: list[dict[str, Any]], failed: bool, at: datetime | None) -> None:
    """The task is over: the step at work ended well or badly, the rest never ran."""
    active = _running(steps)
    for step in steps:
        if step is active:
            step["state"] = "failed" if failed else "done"
            step["until"] = at
        elif step["state"] == "pending":
            step["state"] = "skipped"


def _running(steps: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((step for step in reversed(steps) if step["state"] == "running"), None)


def derive(task: dict[str, Any], artifacts: dict[str, Any] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """The steps of one task with their states, the step at work, and what it last said.

    A step that starts closes the ones before it (they ran in order) and resets the ones
    after it (a repair sends the task back to the analysis). What the record never shows
    as having run reads as not switched on once the task is over.
    """
    now = now or datetime.now(timezone.utc)
    artifacts = artifacts or {}
    steps = [{"key": key, "label": label, "sub": sub, "state": "pending", "note": "", "since": None, "until": None, "passes": 0} for key, label, sub in PIPELINE]
    status = str(task.get("status") or "queued")
    created = parse_time(task.get("created_at"))

    def enter(index: int, note: str, at: datetime | None) -> None:
        for before in steps[:index]:
            if before["state"] == "running":
                before["state"], before["until"] = "done", at
        for after in steps[index + 1:]:
            if after["state"] != "pending":
                after.update(state="pending", note="", since=None, until=None)
        # The analysis is entered once per run: a repair sends the task back to it, later lines do not.
        if index != ANALYSIS or steps[index]["state"] != "running":
            steps[index]["passes"] += 1
        # How long a step has been at work counts from its first line, not its latest.
        started = steps[index]["since"] if steps[index]["state"] == "running" else at
        steps[index].update(state="running", note=note or steps[index]["label"], since=started, until=None)

    def close(index: int, state: str, note: str, at: datetime | None) -> None:
        steps[index].update(state=state, note=note or steps[index]["note"], until=at)

    # A task that left the queue was created: the row says so even when no progress line does.
    close(0, "done", "已入队，等待启动" if status == "queued" else "已建任务", created)
    last_at = created
    for event in _events(task):
        stage, message = str(event.get("stage") or ""), str(event.get("message") or "")
        at = parse_time(event.get("time")) or now
        last_at = at
        if stage in {"completed", "failed"}:
            _finish(steps, stage == "failed", at)
            close(CLOSING, "done", "以失败结案" if stage == "failed" else message, at)
            continue
        index = _step_of(stage, message)
        if index is None:
            continue
        if stage in {"sls_ready", "context_ready", "zcode_result"}:
            # A hand-over: the step that just ended is complete, the next one is waiting for its turn.
            enter(index, message, at)
            close(index, "skipped" if stage == "context_ready" else "done", "跳过 SLS 查询" if stage == "context_ready" else message, at)
            if index == ANALYSIS:
                enter(CHECK, "输出已生成，等待后台校验", at)
            else:
                enter(ANALYSIS, "取证完成，准备交给 Worker" if stage == "sls_ready" else "上下文已就绪，准备交给 Worker", at)
        elif stage == "validated":
            for index in range(CHECK, CLOSING):
                if steps[index]["state"] == "running":
                    close(index, "done", steps[index]["note"], at)
            enter(CLOSING, message, at)
        elif stage == "review_failed":
            close(REVIEW, "doubt", message, at)
            enter(CLOSING, "复核仍有疑点，按未验证发布", at)
        elif stage in {"escalation_rejected", "escalation_failed"}:
            close(ESCALATION, "kept", message, at)
            # The original result stands; what follows is its being written down.
            enter(CLOSING, "保留原结果，准备结案", at)
        elif stage == "escalated":
            close(ESCALATION, "done", message, at)
            enter(REVIEW, "复核 MCode 的重分析", at)
            # Entering the review resets the steps after it; the re-analysis did run, so it stays complete.
            close(ESCALATION, "done", message, at)
        else:
            enter(index, message, at)

    if status == "queued":
        # Waiting for a Worker: nothing is at work, whatever an earlier run left in the history.
        close(0, "done", "已入队，等待启动", created)
        for step in steps[1:]:
            step.update(state="pending", note="", since=None, until=None)
    elif not _events(task):
        # No progress recorded at all: a claimed task sits at its first step.
        if status == "running":
            enter(1, "等待 Worker 报告进度", parse_time(task.get("worker_started_at")) or created)
        else:
            # A task from before progress was recorded, or one that ended without a line: it ended as the row says.
            _finish(steps, status == "failed", parse_time(task.get("updated_at")))
            close(CLOSING, "done", "以失败结案" if status == "failed" else "已结束", parse_time(task.get("updated_at")))

    # What the files say about the optional steps is more exact than the absence of a progress line
    # (the history keeps its last hundred entries only).
    verdict = (artifacts.get("final_result") or {}).get("supervisor") if isinstance(artifacts.get("final_result"), dict) else None
    verdict = verdict if isinstance(verdict, dict) else {}
    triage_record = verdict.get("triage") if isinstance(verdict.get("triage"), dict) else None
    if steps[TRIAGE]["state"] in {"pending", "running", "skipped"} and (triage_record or artifacts.get("triage")):
        close(TRIAGE, "done", "三个模型给出了定位", now)
    escalation = verdict.get("escalation") if isinstance(verdict.get("escalation"), dict) else None
    if steps[ESCALATION]["state"] in {"pending", "running", "skipped"} and escalation:
        adopted = escalation.get("status") == "replaced"
        close(ESCALATION, "done" if adopted else "kept", "已采纳 MCode 的重分析" if adopted else str(escalation.get("status") or ""), now)
    if status in {"succeeded", "failed"}:
        for step in steps:
            if step["state"] == "pending":
                step["state"] = "skipped"
            if step["state"] == "running":
                step["state"] = "done"
        if steps[REVIEW]["state"] == "skipped" and not steps[REVIEW]["note"]:
            steps[REVIEW]["note"] = "未开启"
        if steps[ESCALATION]["state"] == "skipped":
            steps[ESCALATION]["note"] = "复核置信度达标，不需要" if steps[REVIEW]["state"] == "done" else "未开启"
    for step in steps:
        if step["state"] == "skipped" and not step["note"]:
            step["note"] = "未开启"

    route = artifacts.get("provider_route") if isinstance(artifacts.get("provider_route"), dict) else {}
    if route.get("model") or route.get("route"):
        steps[ANALYSIS]["sub"] = " · ".join(str(part) for part in (route.get("model"), route.get("route")) if part)

    if status == "running" and not _running(steps):
        # Between two progress lines nothing names the step at work; it is the next one in order.
        reached = max((index for index, step in enumerate(steps) if step["state"] != "pending"), default=0)
        next((step for step in steps[reached:] if step["state"] == "pending"), steps[CLOSING]).update(state="running", note="正在处理", since=last_at or now)

    # A task whose process is gone stopped where it was: the step is shown as interrupted, not at work.
    stalled = _running(steps) if status == "running" and task.get("worker_stale") else None
    if stalled:
        stalled["state"] = "stalled"
    running = _running(steps) if status == "running" else None
    at_work = stalled or running
    for step in steps:
        step["state_label"] = STATE_LABEL.get(step["state"], step["state"])
        step["duration"] = elapsed(((step["until"] or now) - step["since"]).total_seconds()) if step["since"] else None
        # Outward, a moment is text: the page reads it and nothing here computes with it any more.
        step["since"] = step["since"].isoformat() if step["since"] else None
        step["until"] = step["until"].isoformat() if step["until"] else None
    return {
        "status": status,
        "status_label": STATUS_LABEL.get(status, status),
        "steps": steps,
        "current": {"key": at_work["key"], "label": at_work["label"], "note": at_work["note"], "since": at_work["since"], "stalled": bool(stalled)} if at_work else None,
        "elapsed": elapsed(((parse_time(task.get("progress_updated_at") or task.get("updated_at")) or now) - created).total_seconds()) if created else None,
        # How many times the analysis ran again after a repair.
        "repairs": max(0, steps[ANALYSIS]["passes"] - 1),
        "triage": steps[TRIAGE]["state"],
        "review": steps[REVIEW]["state"],
        "escalation": steps[ESCALATION]["state"],
    }


def split_result(text: str) -> tuple[str, str]:
    """(the short text for the person who asked, the full report)."""
    value = str(text or "")
    if FEEDBACK_MARKER in value and REPORT_MARKER in value:
        feedback = value.split(FEEDBACK_MARKER, 1)[1].split(REPORT_MARKER, 1)[0]
        report = value.split(REPORT_MARKER, 1)[1]
        return feedback.strip(), report.strip()
    return "", value.strip()


def conversation(task: dict[str, Any], artifacts: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """One task as a conversation: what was asked, what each agent said in turn, how it ended."""
    artifacts = artifacts or {}
    request = task.get("request") or {}
    blocks: list[dict[str, Any]] = [{
        "kind": "question", "text": request.get("question") or "", "by": request.get("reported_by") or "", "at": task.get("created_at"),
        "params": {name: request.get(name) for name in ("task_type", "environment", "service", "keyword", "trace_id", "minutes", "limit") if request.get(name) not in (None, "")},
        "images": len(request.get("image_paths") or []),
    }]
    if task.get("operation") == "followup" and task.get("followup_prompt"):
        blocks.append({"kind": "followup", "text": task["followup_prompt"], "at": task.get("updated_at")})
    groups: list[dict[str, Any]] = []
    # The row's latest line is read with the history: between two progress lines, it is the
    # only record of what the agent is doing right now. How the task ended is the result's to say.
    for event in _events(task):
        if str(event.get("stage") or "") in {"completed", "failed"} and task.get("status") in {"succeeded", "failed"}:
            continue
        if not isinstance(event, dict):
            continue
        stage, message = str(event.get("stage") or ""), str(event.get("message") or "")
        index = _step_of(stage, message)
        operation = str(event.get("operation_id") or "")
        if not groups or groups[-1]["operation"] != operation or groups[-1]["step"] != (PIPELINE[index][0] if index is not None else stage):
            groups.append({"kind": "agent", "step": PIPELINE[index][0] if index is not None else stage, "label": PIPELINE[index][1] if index is not None else "进度", "operation": operation, "entries": []})
        groups[-1]["entries"].append({"at": event.get("time"), "text": message})
    blocks.extend(groups)
    status = str(task.get("status") or "")
    if status in {"succeeded", "failed"}:
        feedback, report = split_result(task.get("result_text") or "")
        final = artifacts.get("final_result") if isinstance(artifacts.get("final_result"), dict) else {}
        verdict = final.get("supervisor") if isinstance(final.get("supervisor"), dict) else {}
        attempts = artifacts.get("verification") if isinstance(artifacts.get("verification"), dict) else {}
        errors = artifacts.get("validation_error") if isinstance(artifacts.get("validation_error"), dict) else {}
        blocks.append({
            "kind": "result", "status": status,
            "summary": task.get("result_summary") or feedback, "report": report, "feedback": feedback,
            "confidence": verdict.get("confidence"), "review": verdict.get("status"), "review_summary": verdict.get("summary"),
            "issues": verdict.get("issues") or [], "escalation": verdict.get("escalation") if isinstance(verdict.get("escalation"), dict) else None,
            "triage": (verdict.get("triage") or {}).get("status") if isinstance(verdict.get("triage"), dict) else None,
            "attempts": attempts.get("attempts") if isinstance(attempts.get("attempts"), list) else [],
            "failure_code": task.get("failure_code") or errors.get("failure_code") or "", "failure_message": task.get("failure_message") or "",
            "errors": errors.get("errors") if isinstance(errors.get("errors"), list) else [],
            "at": task.get("updated_at"),
        })
    return blocks


# ---- Demo replay -------------------------------------------------------------------------
# Scripted tasks that walk the same pipeline at the same pace as real ones. The questions are
# written for this business; none of them was ever asked, and the page says so.

def _script(question, task_type, service, offset, period, outcome, events, **extra):
    return {"question": question, "task_type": task_type, "service": service, "offset": offset, "period": period, "outcome": outcome, "events": events, **extra}


_SLS = [(0, "preparing", "准备技能和代码仓库上下文"), (12, "sls_query", "正在查询 AgentScope SLS 日志"), (48, "sls_ready", "SLS 日志已取得，准备交给 ZCode"),
        (49, "provider_route", "主线路 primary，备用线路 deepseek")]
_ANALYSIS = [(50, "zcode_started", "ZCode Worker 已启动"), (51, "zcode_model", "ZCode 正在请求 GLM 模型"), (53, "zcode_reasoning", "ZCode 正在分析任务上下文"),
             (95, "zcode_tool", "ZCode 正在执行工具：sls-log-query"), (140, "zcode_tool_done", "ZCode 已完成工具调用，继续整理结果"),
             (168, "zcode_tool", "ZCode 正在执行工具：grep"), (205, "zcode_tool_done", "ZCode 已完成工具调用，继续整理结果"),
             (240, "zcode_response", "ZCode 正在整理可交付结果"), (262, "zcode_result", "ZCode 已生成结果，进入后台校验")]
_RULES = [(263, "validating", "正在校验 Worker 的结论、证据和发布格式")]
_TRIAGE = [(266, "validating", "三个模型正在独立定位问题代码"), (330, "validating", "三个模型指向同一处：pay-callback/handler.go 的回调入队逻辑")]
_CLOSE = [(0, "validated", "Worker 输出已通过校验"), (6, "reporting", "分析完成，正在写入结论"), (9, "completed", "完成")]

_DONE = {"status": "succeeded", "summary": "已判断为 bugfix，已经帮你联系研发处理。订单 C33012184nODXv2 在 11:51 发起支付后回调没有到达，研发正在核实回调链路。",
         "report": "线索：订单 C33012184nODXv2，11:51 付款失败。\n\n分类：bugfix\n\n当天故障时间线：11:40 支付服务重启，11:51 起回调没有到达。\n\n根因：支付回调没有到达。\n\n证据：日志显示该订单在 11:51 发起支付后没有回调。\n\n影响：仅该订单。\n\n建议：研发核实回调链路。\n\n置信度：0.8"}

DEMO_SCRIPTS = [
    _script("订单 C33012184nODXv2 付款失败", "debug", "order", 0, 720, _DONE, _SLS + _ANALYSIS + _RULES + _TRIAGE + [(338, "validated", "Worker 输出已通过逻辑校验"), (344, "reporting", "分析完成，正在写入结论"), (348, "completed", "完成")], keyword="C33012184nODXv2"),
    _script("客资列表打不开，一直转圈", "debug", "customer", 560, 720, _DONE, _SLS + _ANALYSIS + _RULES + _TRIAGE, keyword="客资列表"),
    _script("[咨询] 怎么把客户改成已推荐", "consultation", "customer", 150, 720, {"status": "succeeded", "summary": "在客资档案页右上角点「更多」→「设为已推荐」，只有未成交的客资可以改。", "report": "分类：使用咨询\n\n结论：客资档案页 → 更多 → 设为已推荐。\n\n证据：产品帮助中心「客资状态」一节。\n\n置信度：0.9"},
            [(0, "preparing", "准备技能和代码仓库上下文"), (14, "context_ready", "任务上下文已准备，跳过 SLS 查询"), (15, "provider_route", "主线路 primary，未配置备用线路"), (16, "zcode_started", "ZCode Worker 已启动"),
             (60, "zcode_result", "ZCode 已生成结果，进入后台校验"), (61, "validating", "正在校验 Worker 的结论、证据和发布格式"), (64, "repairing", "输出未通过后台校验，正在同一会话修复（第 1 轮）"),
             (65, "zcode_started", "ZCode Worker 已启动"), (130, "zcode_result", "ZCode 已生成结果，进入后台校验"), (131, "validated", "Worker 输出已通过逻辑校验"), (134, "completed", "完成")]),
    _script("派单失败，提示系统异常", "debug", "dispatch", 300, 720,
            {"status": "succeeded", "summary": "已判断为 bugfix，已经帮你联系研发处理。派单服务的重试队列积压，MCode 重分析后定位到队列消费者的超时设置。", "report": "分类：bugfix\n\n根因：派单重试队列消费者的超时设置过短。\n\n置信度：0.9",
             "supervisor": {"status": "passed", "confidence": 0.9, "summary": "重分析的结论有日志支持", "escalation": {"status": "replaced", "root_cause_agrees": False}, "triage": {"status": "conflict"}}},
            _SLS + _ANALYSIS + _RULES + _TRIAGE + [(335, "review_started", "独立复核已启动"), (370, "reviewing", "输出已通过运行时校验，正在进行独立复核"), (395, "mcode_started", "复核置信度偏低，正在交给 MCode 独立重分析"),
             (470, "escalation_review", "MCode 的重分析已通过校验，正在独立复核"), (500, "escalated", "MCode 独立重分析已通过校验和独立复核，采用其结果"), (501, "validated", "Worker 输出已通过校验和独立复核"), (505, "completed", "完成")]),
    _script("短信发不出去", "debug", "sms", 90, 720,
            {"status": "succeeded", "summary": "已判断为 bugfix，已经帮你联系研发处理。短信通道在 10:20 到 10:35 之间限流。", "report": "分类：bugfix\n\n根因：短信通道限流。\n\n置信度：0.8",
             "supervisor": {"status": "passed", "confidence": 0.8, "summary": "限流有网关日志佐证", "escalation": {"status": "review_rejected"}, "triage": {"status": "agreed"}}},
            _SLS + _ANALYSIS + _RULES + _TRIAGE + [(336, "review_started", "独立复核已启动"), (368, "reviewing", "输出已通过运行时校验，正在进行独立复核"), (390, "mcode_started", "复核置信度偏低，正在交给 MCode 独立重分析"),
             (450, "escalation_rejected", "MCode 的重分析没有通过独立复核，保留原结果"), (451, "validated", "Worker 输出已通过校验和独立复核"), (455, "completed", "完成")]),
    _script("佣金算错了，少了 200", "debug", "commission", 640, 720,
            {"status": "failed", "failure_code": "PROVIDER_UPSTREAM_UNAVAILABLE", "failure_message": "模型中转站返回 HTTP 502；日志与代码查询环境正常，但模型未能生成分析。"},
            [(0, "preparing", "准备技能和代码仓库上下文"), (10, "sls_query", "正在查询 AgentScope SLS 日志"), (40, "sls_ready", "SLS 日志已取得，准备交给 ZCode"), (41, "provider_route", "主线路 primary，备用线路未配置"),
             (42, "zcode_started", "ZCode Worker 已启动"), (43, "zcode_model", "ZCode 正在请求 GLM 模型"), (80, "failed", "失败")]),
    _script("H+ 后台登录后白屏", "debug", "admin", 430, 720,
            {"status": "succeeded", "summary": "初步判断是前端资源加载失败，结论未经复核确认，已附复核意见转研发确认。", "report": "复核意见：白屏与 10:40 的前端发版时间吻合，但没有拿到浏览器侧的报错。\n\n分类：bugfix（未确认）\n\n根因：假设为前端资源 404。\n\n置信度：0.5",
             "supervisor": {"status": "rejected", "confidence": 0.5, "issues": [{"type": "unsupported_claim", "detail": "没有浏览器侧报错，根因只是假设"}], "triage": {"status": "insufficient"}}},
            _SLS + _ANALYSIS + _RULES + _TRIAGE + [(336, "review_started", "独立复核已启动"), (368, "reviewing", "输出已通过运行时校验，正在进行独立复核"), (400, "repairing", "输出未通过独立复核，正在同一会话修复（第 1 轮）"),
             (401, "zcode_started", "ZCode Worker 已启动"), (455, "zcode_result", "ZCode 已生成结果，进入后台校验"), (456, "validating", "三个模型正在独立定位问题代码"), (457, "reviewing", "输出已通过运行时校验，正在进行独立复核"), (482, "review_failed", "复核仍有疑点：结果不作为结论发布，已附复核意见转研发确认"),
             (483, "reporting", "分析完成，正在写入结论"), (486, "completed", "完成")]),
    _script("[需求] 希望能批量导出订单", "requirement", "order", 700, 720,
            {"status": "succeeded", "summary": "记下了：订单列表批量导出。现在只能单条导出，这个需求会转给产品评估。", "report": "分类：需求\n\n现状：订单列表没有批量导出。\n\n建议：在列表页增加多选后导出，格式沿用单条导出。\n\n置信度：0.9"},
            [(0, "preparing", "准备技能和代码仓库上下文"), (20, "context_ready", "任务上下文已准备，跳过 SLS 查询"), (21, "zcode_started", "ZCode Worker 已启动"), (75, "zcode_result", "ZCode 已生成结果，进入后台校验"), (76, "validated", "Worker 输出已通过逻辑校验"), (79, "completed", "完成")], queue=45),
]


def demo_tasks(now: datetime | None = None) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(task, artifacts) for every scripted task at this moment, each looping on its own period."""
    now = now or datetime.now(timezone.utc)
    result = []
    for number, script in enumerate(DEMO_SCRIPTS, start=1):
        queue = int(script.get("queue", 0))
        total = max(time for time, _, _ in script["events"])
        phase = (now.timestamp() + script["offset"]) % script["period"]
        passed = min(phase, total + queue)
        created = now - timedelta(seconds=min(phase, total + queue + 20))
        waiting, running = phase < queue, queue <= phase < total + queue
        status = "queued" if waiting else "running" if running else script["outcome"]["status"]
        events = [{"stage": stage, "message": message, "time": (created + timedelta(seconds=queue + time)).isoformat(), "operation_id": "demo"}
                  for time, stage, message in script["events"] if queue <= passed and time + queue <= passed]
        outcome = script["outcome"] if status in {"succeeded", "failed"} else {}
        latest = events[-1] if events else {"stage": "starting", "message": "已建任务" if waiting else "Worker 已启动", "time": created.isoformat()}
        finished = status in {"succeeded", "failed"}
        if finished:
            # A finished row ends with the Worker's own last line, as a real one does.
            latest = {"stage": "completed" if status == "succeeded" else "failed", "message": "Worker 已完成" if status == "succeeded" else str(outcome.get("failure_message") or "排障任务未完成"), "time": (created + timedelta(seconds=queue + total)).isoformat()}
        # While the task runs, the row carries the latest line and the history the ones before it.
        history = events if finished or waiting else events[:-1]
        task = {
            "id": f"DEMO-{number:02d}", "status": status, "operation": "dispatch", "operation_id": "demo", "platform": "demo", "chat_id": "demo", "chat_type": "dm",
            "created_at": created.isoformat(), "updated_at": latest["time"], "progress_stage": latest["stage"], "progress_message": latest["message"],
            "progress_updated_at": latest["time"], "progress_history": history, "worker_pid": None, "worker_stale": False, "worker_restart_count": 0,
            "result_summary": outcome.get("summary"), "codex_session_id": "demo-session" if finished and outcome["status"] == "succeeded" else None,
            "result_text": (f"{FEEDBACK_MARKER}\n{outcome.get('summary', '')}\n{REPORT_MARKER}\n{outcome.get('report', '')}" if finished and outcome["status"] == "succeeded" else None),
            "failure_code": outcome.get("failure_code"), "failure_message": outcome.get("failure_message"),
            "request": {"task_type": script["task_type"], "environment": "prod", "service": script["service"], "keyword": script.get("keyword", ""), "trace_id": "", "minutes": 60, "limit": 20,
                        "question": script["question"], "reported_at": beijing(created.isoformat()), "reported_by": "演示"},
        }
        artifacts: dict[str, Any] = {}
        if finished and outcome["status"] == "succeeded":
            feedback, report = split_result(task["result_text"])
            verdict = outcome.get("supervisor", {"status": "passed"})
            artifacts["final_result"] = {"valid": True, "feedback": feedback, "report": report, "supervisor": verdict}
            artifacts["verification"] = {"attempts": [{"attempt": 0, "valid": True, "errors": [], "supervisor": verdict.get("status"), "triage": (verdict.get("triage") or {}).get("status"), "escalation": (verdict.get("escalation") or {}).get("status")}]}
        elif finished:
            artifacts["verification"] = {"attempts": [{"attempt": 0, "valid": False, "errors": [], "supervisor": None}]}
        if script["task_type"] == "debug" and passed > 50:
            artifacts["provider_route"] = {"route": "primary", "model": "glm-5.3"}
        result.append((task, artifacts))
    # A task whose process is gone (a reboot, a killed supervisor): the one state an operator must act on.
    stale_at = now - timedelta(minutes=9)
    stale = {
        "id": "DEMO-09", "status": "running", "operation": "dispatch", "operation_id": "demo", "platform": "demo", "chat_id": "demo", "chat_type": "dm",
        "created_at": stale_at.isoformat(), "updated_at": (stale_at + timedelta(minutes=3)).isoformat(), "progress_stage": "sls_query", "progress_message": "正在查询 AgentScope SLS 日志",
        "progress_updated_at": (stale_at + timedelta(minutes=3)).isoformat(), "worker_pid": None, "worker_stale": True, "worker_restart_count": 0, "progress_history": [
            {"stage": "starting", "message": "Worker 已启动", "time": stale_at.isoformat(), "operation_id": "demo"},
            {"stage": "preparing", "message": "准备技能和代码仓库上下文", "time": (stale_at + timedelta(seconds=1)).isoformat(), "operation_id": "demo"},
        ],
        "request": {"task_type": "debug", "environment": "prod", "service": "report", "keyword": "导出", "trace_id": "", "minutes": 60, "limit": 20, "question": "导出的报表打开是乱码", "reported_by": "演示"},
    }
    result.append((stale, {}))
    return result
