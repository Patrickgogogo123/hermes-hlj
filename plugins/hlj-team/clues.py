"""What a WeCom message already says about an incident, and what to ask for when it does not.

The people this bot serves are consultants (顾问). What they can see is when
something happened, which customer it happened to (phone number, WeChat id,
name) and the order number. They cannot see service names, environments,
traceIds or raw logs, so nothing here ever asks for those.

Both halves of the bot import this module: the Router plugin (as a package) and
worker.py (as a plain script).
"""

from __future__ import annotations

import re
from typing import Any

# A message with one of these is an incident report rather than a how-to question.
INCIDENT_MARKERS = ("[debug]", "[bugfix]", "[排障]", "报错", "异常", "失败", "无法", "故障", "登录不了", "打不开")

# Asking order: a way to find the logs first, then the time window that narrows them.
_TIME = re.compile(
    r"今天|昨天|前天|大前天|刚才|刚刚|现在|目前|最近|这两天|一直|"
    r"上午|下午|早上|中午|晚上|凌晨|半夜|"
    r"(?<![第\d.])\d{1,2}\s*[点:：]\s*(?:\d{1,2}|多|半|左右|钟)?(?![\d.])|"
    r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]|"
    r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|"
    r"\d+\s*(?:分钟|小时|天|周)(?:以?[内前]|来|左右)?|"
    r"[一二两三四五六七八九十半几]+\s*(?:分钟|小时|天|周)(?:以?[内前]|来|左右)?|"
    r"(?:上|这|本)\s*(?:周|星期|个月|月)|周末|工作日"
)
_ORDER = re.compile(r"(?<![A-Za-z0-9])[CFS]\d{4}[A-Za-z0-9]{6,20}(?![A-Za-z0-9])")
_ORDER_LABELED = re.compile(r"(?:订单号|订单编号|履约单号|付款单号|结算单号|单号)\s*(?:是|为|[:：])?\s*[「『“\"]?\s*([A-Za-z0-9][A-Za-z0-9\-]{5,30})")
_PHONE = re.compile(r"(?<!\d)1[3-9]\d(?:[ -]?\d){8}(?!\d)")
_WECHAT = re.compile(r"(?:微信号|微信|vx|wx|weixin)\s*(?:号|是|为|[:：]|ID|id)?\s*[「『“\"]?\s*([A-Za-z][A-Za-z0-9_\-]{5,19})")
_NAME = re.compile(r"(?:客户|新娘|新郎)(?:名为|名字|叫|是|姓|姓名)\s*[「『“\"]?\s*([\u4e00-\u9fff·]{2,6})")
# Only when the quote is introduced as a person: 「系统异常」 is an error text, not a customer.
_QUOTED = re.compile(r"(?:客户|新娘|新郎|名字|叫|微信)[^「『\n]{0,8}[「『]([^」』\n]{2,20})[」』]")

RECEIPT_PREFIX = "[HLJ-TASK]"
# What the task store writes when a Worker finished normally.
FINISHED_OK = frozenset({"succeeded", "completed"})
_RECEIPT = re.compile(r"^\[HLJ-TASK\]\s+(HLJ-[A-Za-z0-9-]+)\s+(completed|failed)(?:\s+([A-Z0-9_]+))?\s*$", re.MULTILINE)


def looks_like_incident(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in INCIDENT_MARKERS)


def find_clues(text: str) -> dict[str, list[str]]:
    """The clues a message already carries, by kind."""
    text = str(text or "")
    orders = _ORDER.findall(text) + _ORDER_LABELED.findall(text)
    customers = _PHONE.findall(text) + _WECHAT.findall(text) + _NAME.findall(text) + _QUOTED.findall(text)
    return {
        "order": list(dict.fromkeys(orders))[:5],
        "customer": list(dict.fromkeys(customers))[:5],
        "time": _TIME.findall(text)[:5],
    }


def needs_clarification(question: str, task_type: str) -> list[str]:
    """What is still missing before a Worker can look for the incident, in asking order.

    Usage and requirement questions need nothing. For an incident, the Worker
    needs a way to find the logs (an order number, or a customer it can look up)
    and benefits from knowing when it happened.
    """
    kind = str(task_type or "auto").strip().lower()
    if kind in {"consultation", "requirement"}:
        return []
    if kind == "auto" and not looks_like_incident(question):
        return []
    clues = find_clues(question)
    missing = []
    if not clues["order"] and not clues["customer"]:
        missing.append("locator")
    if not clues["time"]:
        missing.append("time")
    return missing


def clarification(missing: list[str]) -> dict[str, Any]:
    """The one question to ask next, in the words a consultant can act on.

    One question per message, as in a brainstorm: the first missing item only.
    """
    kind = str(missing[0]) if missing else ""
    if kind == "locator":
        question = "方便给我一个线索吗：订单号（F 开头的履约单号最好），或者客户的手机号 / 姓名 / 微信号，有其中一个就行。"
    elif kind == "time":
        question = "大概是什么时候出现的？比如：刚刚 / 今天上午 / 今天下午 / 昨天 / 更早。"
    else:
        question = ""
    return {"question": question, "missing": list(missing), "still_to_ask": len(missing)}


def receipt(task_id: str, status: str, failure_code: str | None = None) -> str:
    """The last line a Worker prints, so the Router can recognise its completion notice."""
    parts = [RECEIPT_PREFIX, task_id, "completed" if status in FINISHED_OK else "failed"]
    if status not in FINISHED_OK and failure_code:
        parts.append(str(failure_code))
    return " ".join(parts)


def parse_receipt(text: str) -> tuple[str, str, str] | None:
    """(task id, status, failure code) from a completion notice, or None."""
    match = _RECEIPT.search(str(text or ""))
    if not match:
        return None
    return match.group(1), match.group(2), match.group(3) or ""


def failure_feedback(task_type: str, code: str) -> str:
    """What the person who asked is told when a task fails."""
    if code == "EVIDENCE_INSUFFICIENT":
        return (
            "这次没有查到可用的日志或代码证据，给不出可靠结论，就不猜了。"
            "请补充订单号（F 开头的履约单号最好），或客户的手机号 / 姓名 / 微信号，以及大概发生时间，我再查一次。"
        )
    if task_type == "consultation":
        return f"这次咨询查询没有完成，已经同步研发跟进（错误码：{code}）。"
    if task_type == "requirement":
        return f"这次需求分析没有完成，已经同步研发跟进（错误码：{code}）。"
    return f"这次排障没有完成，已经同步研发跟进（错误码：{code}）。"


def user_facing_result(task: dict[str, Any]) -> str:
    """The stored, already validated text for a finished task; empty while it is still running."""
    status = str(task.get("status") or "")
    if status in FINISHED_OK:
        return str(task.get("result_summary") or "").strip()
    if status == "failed" and task.get("failure_code"):
        return failure_feedback(str((task.get("request") or {}).get("task_type") or "debug"), str(task["failure_code"]))
    return ""
