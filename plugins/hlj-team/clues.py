"""What a WeCom message already says about an incident: the order numbers and customers it names.

The people this bot serves are consultants (顾问). What they can see is when
something happened, which customer it happened to (phone number, WeChat id,
name) and the order number. They cannot see service names, environments,
traceIds or raw logs.

Both halves of the bot import this module: the Router plugin (as a package) and
worker.py (as a plain script).
"""

from __future__ import annotations

import re
from typing import Any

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
