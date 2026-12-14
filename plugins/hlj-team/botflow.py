#!/usr/bin/env python3
"""How work moves between the bots: M4 hands an item out, three locators answer, the judge decides.

Nothing here talks to a model. The order of a job is written in the store by
these functions, so a bot that dies leaves a record the next step can read.
"""

from __future__ import annotations

import json
from typing import Any, Mapping
from urllib import error as urlerror
from urllib import request as urlrequest

import botstore
import bothost
from bots import catalog

# The two drafts the judge writes, and the setting that names where each one goes.
PUSH_TARGETS = (("feedback", "feedback_webhook_env"), ("report", "deep_webhook_env"))
PUSH_QUESTION = "这两段稿子推到群里吗？"
PUSH_OPTIONS = ("推送", "不推送")
# A group robot refuses a message over its byte budget, so a long draft goes in pieces.
WEBHOOK_BYTES = 3500
WEBHOOK_TIMEOUT = 30


def team(config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {bot["id"]: bot for bot in bothost.bots(config)}


def _names(config: Mapping[str, Any], bot_ids: list[str]) -> str:
    known = team(config)
    return "、".join(str((known.get(bot_id) or {}).get("name") or bot_id) for bot_id in bot_ids)


def dispatch(config: Mapping[str, Any], number: int) -> list[dict[str, Any]]:
    """Hand one item to the three locators: a chat each, the request in it, and a turn apiece."""
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None:
        return []
    started: list[dict[str, Any]] = []
    for bot_id in catalog.LOCATORS:
        chat = botstore.item_chat(db, bot_id, number, f"#{number} · {item['title']}")
        botstore.append(db, chat["id"], "message", "request", {
            "text": f"派给你一件事：{item['title']}。查日志、查数仓、读代码，交一份你自己的报告。",
            "from": "m4", "item": number,
        })
        botstore.add_event(db, number, "handoff", {"kind": "bot", "bot": "m4"}, {"to": bot_id})
        botstore.set_link(db, number, bot_id, "locator", chat["id"], "running")
        turn = botstore.create_turn(db, chat["id"], bot_id, "locator", origin="flow", item_number=number)
        result = bothost.start(config, turn["id"])
        if not result.get("ok"):
            # A turn that could not start is ended right there, so the item is not kept waiting for it.
            botstore.set_link(db, number, bot_id, "locator", chat["id"], "failed", error_code="BOT_CRASHED")
        started.append({"bot": bot_id, "turn": turn["id"], "ok": bool(result.get("ok"))})
    return started


def converge(config: Mapping[str, Any], number: int) -> dict[str, Any]:
    """What happens next for an item, now that one bot's turn has ended.

    Three reports start the judge; one failure, or a question nobody has
    answered, stops the item with its owner. Nothing else moves it.
    """
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None or item["status"] in botstore.CLOSED_STATUSES:
        return {"state": "closed"}
    links = {row["bot_id"]: row for row in botstore.links(db, number=number) if row["role"] == "locator"}
    if len(links) < len(catalog.LOCATORS):
        return {"state": "waiting", "reason": "还没有派完"}
    if botstore.asks(db, item_number=number, status="open"):
        return {"state": "needs_you", "reason": "有问题等主人回答"}
    failed = [bot_id for bot_id, row in links.items() if row["state"] == "failed"]
    if failed:
        codes = "、".join(sorted({str(links[bot_id].get("error_code") or "未知原因") for bot_id in failed}))
        note = f"{_names(config, failed)} 没能交报告（{codes}）"
        botstore.set_status(db, number, "needs_you", {"kind": "flow"}, note=note[:200])
        botstore.set_item(db, number, wait_event=note)
        return {"state": "needs_you", "reason": note}
    judge = next((row for row in botstore.links(db, number=number) if row["role"] == "judge"), None)
    if judge is not None and judge["state"] == "failed":
        note = f"{_names(config, [catalog.JUDGE])} 没能裁定（{judge.get('error_code') or '未知原因'}）"
        botstore.set_status(db, number, "needs_you", {"kind": "flow"}, note=note[:200])
        botstore.set_item(db, number, wait_event=note)
        return {"state": "needs_you", "reason": note}
    if any(row["state"] not in botstore.FINISHED_LINKS for row in links.values()):
        return {"state": "waiting", "reason": "还有定位员在查"}
    return start_judge(config, number, item)


def start_judge(config: Mapping[str, Any], number: int, item: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Give the judge its turn. The three reports are already in the store for it to read."""
    db = config["bots_db"]
    item = item or botstore.item(db, number)
    if item is None:
        return {"state": "closed"}
    if any(row["role"] == "judge" for row in botstore.links(db, number=number)):
        return {"state": "judging", "reason": "裁判已经在路上"}
    chat = botstore.item_chat(db, catalog.JUDGE, number, f"#{number} · {item['title']}")
    botstore.append(db, chat["id"], "message", "request", {
        "text": "三个定位员都交了报告。请对照他们的证据裁定，并写出两段稿子。", "item": number,
    })
    for bot_id in catalog.LOCATORS:
        botstore.add_event(db, number, "answer", {"kind": "bot", "bot": bot_id}, {"to": catalog.JUDGE})
    botstore.set_link(db, number, catalog.JUDGE, "judge", chat["id"], "running")
    turn = botstore.create_turn(db, chat["id"], catalog.JUDGE, "judge", origin="flow", item_number=number)
    result = bothost.start(config, turn["id"])
    if not result.get("ok"):
        botstore.set_link(db, number, catalog.JUDGE, "judge", chat["id"], "failed", error_code="BOT_CRASHED")
        botstore.set_status(db, number, "needs_you", {"kind": "flow"}, note="裁判没能启动")
        botstore.set_item(db, number, wait_event=f"{_names(config, [catalog.JUDGE])} 没能启动")
        return {"state": "needs_you", "reason": "裁判没能启动"}
    return {"state": "judging", "turn": turn["id"]}


def retry(config: Mapping[str, Any], number: int) -> dict[str, Any]:
    """Start again every bot whose link on this item failed.

    Each one gets a new request in the chat it already has and a new turn. The
    item goes back to work; what happens next is left to converge, as it is
    when a turn ends by itself.
    """
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None:
        return {"ok": False, "error": "没有找到这件事。"}
    if item["status"] in botstore.CLOSED_STATUSES:
        return {"ok": False, "error": "这件事已经关了，不能重试。"}
    failed = [link for link in botstore.links(db, number=number) if link["state"] == "failed"]
    if not failed:
        return {"ok": False, "error": "这件事没有失败的环节可以重试。"}
    started: list[dict[str, Any]] = []
    for link in failed:
        bot_id, role, chat_id = str(link["bot_id"]), str(link["role"]), str(link["chat_id"])
        if role == "judge":
            body = {"text": "上一次没能裁定。请重新对照三份报告裁定，并写出两段稿子。", "item": number}
        else:
            body = {"text": f"又派给你这件事：{item['title']}。上一次没有交成报告，请重新查日志、查数仓、读代码，交一份你自己的报告。", "from": "m4", "item": number}
        botstore.append(db, chat_id, "message", "request", body)
        botstore.set_link(db, number, bot_id, role, chat_id, "running")
        turn = botstore.create_turn(db, chat_id, bot_id, role, origin="flow", item_number=number)
        result = bothost.start(config, turn["id"])
        if not result.get("ok"):
            # A turn that could not start is ended right there, so the item is not kept waiting for it.
            botstore.set_link(db, number, bot_id, role, chat_id, "failed", error_code="BOT_CRASHED")
        started.append({"bot": bot_id, "role": role, "turn": turn["id"], "ok": bool(result.get("ok"))})
    botstore.set_status(db, number, "working", {"kind": "owner"}, note="重试")
    botstore.set_item(db, number, wait_event=None)
    return {"ok": True, "item": number, "started": started}


def _webhooks(config: Mapping[str, Any]) -> dict[str, str]:
    values = config.get("values") or {}
    return {name: str(values.get(str(config.get(env) or "")) or "").strip() for name, env in PUSH_TARGETS}


def _split_long(line: str, max_bytes: int) -> list[str]:
    if len(line.encode("utf-8")) <= max_bytes:
        return [line]
    parts, current, size = [], "", 0
    for char in line:
        length = len(char.encode("utf-8"))
        if size + length > max_bytes:
            parts.append(current)
            current, size = "", 0
        current, size = current + char, size + length
    if current:
        parts.append(current)
    return parts


def _chunks(text: str, max_bytes: int = WEBHOOK_BYTES) -> list[str]:
    """A draft cut on line boundaries, every piece under the robot's byte budget."""
    chunks: list[str] = []
    current, size = "", 0
    for line in str(text or "").split("\n"):
        for part in _split_long(line, max_bytes):
            length = len(part.encode("utf-8"))
            if current and size + 1 + length > max_bytes:
                chunks.append(current)
                current, size = part, length
            elif current:
                current, size = current + "\n" + part, size + 1 + length
            else:
                current, size = part, length
    if current:
        chunks.append(current)
    return chunks or [""]


def send_webhook(url: str, content: str) -> tuple[bool, str]:
    """Send one draft to a group robot. The address carries its own key, so it never goes into a record."""
    for chunk in _chunks(content):
        payload = {"msgtype": "markdown", "markdown": {"content": chunk}}
        request = urlrequest.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urlrequest.urlopen(request, timeout=WEBHOOK_TIMEOUT) as response:
                status, body = response.status, response.read(4096).decode("utf-8", "replace")
        except urlerror.HTTPError as exc:
            return False, f"群机器人返回 HTTP {exc.code}"
        except (urlerror.URLError, TimeoutError, OSError) as exc:
            return False, f"群机器人没有响应（{type(exc).__name__}）"
        try:
            value = json.loads(body)
        except json.JSONDecodeError:
            value = {}
        errcode = value.get("errcode") if isinstance(value, dict) else None
        if status != 200 or errcode not in (0, None):
            return False, f"群机器人拒绝了这条消息（errcode {errcode}）"
    return True, "已发送"


def _send_all(config: Mapping[str, Any], number: int, drafts: Mapping[str, Any], webhooks: Mapping[str, str]) -> dict[str, Any]:
    db = config["bots_db"]
    waiting = {push["target"]: push for push in botstore.pushes(db, number) if push["status"] == "draft"}
    results: dict[str, Any] = {}
    sent_all = True
    for name, _env in PUSH_TARGETS:
        content = str(drafts.get(name) or "")
        sent, note = send_webhook(webhooks[name], content)
        sent_all = sent_all and sent
        results[name] = {"ok": sent, "note": note}
        if name in waiting:
            botstore.set_push(db, waiting[name]["id"], "sent" if sent else "failed", {"result": note})
        else:
            botstore.record_push(db, number, name, content, "sent" if sent else "failed", {"result": note})
    botstore.add_event(db, number, "push", {"kind": "bot", "bot": catalog.JUDGE}, {"status": "sent" if sent_all else "failed", "results": results})
    if sent_all:
        botstore.set_status(db, number, "done", {"kind": "flow"}, note="已推送到群里")
        botstore.set_item(db, number, wait_event=None)
        return {"status": "sent", "results": results}
    failed = "；".join(f"{name}：{result['note']}" for name, result in results.items() if not result["ok"])
    botstore.set_status(db, number, "needs_you", {"kind": "flow"}, note="推送没有成功")
    botstore.set_item(db, number, wait_event=f"推送没有成功：{failed}"[:200])
    return {"status": "failed", "results": results}


def decide_push(config: Mapping[str, Any], number: int, verdict: Mapping[str, Any]) -> dict[str, Any]:
    """What to do with the two drafts.

    A draft that fails a check is never sent. With the setting at "ask" (the
    default) nothing leaves until the owner says so; at "auto" it is sent only
    when both group robots are configured, and otherwise waits like "ask"; at
    "off" it is recorded and dropped.
    """
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None:
        return {"status": "none"}
    drafts = (verdict or {}).get("drafts") or {}
    errors = list(drafts.get("errors") or [])
    chat_id = botstore.item_chat_id(catalog.JUDGE, number)
    if errors:
        note = "稿子没过校验：" + "；".join(errors)
        botstore.add_event(db, number, "push", {"kind": "bot", "bot": catalog.JUDGE}, {"status": "blocked", "errors": errors})
        botstore.set_status(db, number, "needs_you", {"kind": "flow"}, note=note[:200])
        botstore.set_item(db, number, wait_event=note[:200])
        return {"status": "blocked", "errors": errors}
    mode = str(config.get("bot_push") or "ask")
    if mode == "off":
        for name, _env in PUSH_TARGETS:
            botstore.record_push(db, number, name, str(drafts.get(name) or ""), "skipped", {"reason": "推送设置是 off"})
        botstore.add_event(db, number, "push", {"kind": "bot", "bot": catalog.JUDGE}, {"status": "skipped"})
        botstore.set_status(db, number, "done", {"kind": "flow"}, note="裁定完成，按设置不推送")
        botstore.set_item(db, number, wait_event=None)
        return {"status": "skipped"}
    webhooks = _webhooks(config)
    if mode == "auto" and all(webhooks.values()):
        return _send_all(config, number, drafts, webhooks)
    if mode == "auto":
        botstore.add_event(db, number, "push", {"kind": "flow"}, {"status": "ask", "reason": "没有配置群机器人地址"})
    for name, _env in PUSH_TARGETS:
        botstore.record_push(db, number, name, str(drafts.get(name) or ""), "draft")
    ask = botstore.create_ask(db, number, catalog.JUDGE, chat_id, PUSH_QUESTION, PUSH_OPTIONS, 0, kind="push_confirm")
    botstore.append(db, chat_id, "card", None, {"card": "ask", "ask": ask["id"]})
    botstore.set_status(db, number, "needs_you", {"kind": "bot", "bot": catalog.JUDGE}, note=PUSH_QUESTION)
    botstore.set_item(db, number, wait_event=f"两段稿子等你确认：{PUSH_QUESTION}")
    return {"status": "ask", "ask": ask["id"]}


def answer_push(config: Mapping[str, Any], ask_id: str, choice: int | None = None, text: str = "") -> dict[str, Any]:
    """The owner's answer to a push confirmation: both drafts go out, or both are dropped."""
    db = config["bots_db"]
    row = botstore.ask(db, ask_id)
    if row is None or row["status"] != "open" or row["kind"] != "push_confirm":
        return {"ok": False, "error": "这张确认卡已经处理过了。"}
    options = list(row.get("options") or [])
    picked = int(choice) if choice is not None and 0 <= int(choice) < len(options) else None
    words = str(text or "").strip() or (options[picked] if picked is not None else "")
    if not words:
        return {"ok": False, "error": "选一个选项。"}
    number = row.get("item_number")
    item = botstore.item(db, number) if number is not None else None
    if item is None:
        botstore.resolve_ask(db, ask_id, "answered", {"option": picked, "text": words[:500]})
        return {"ok": False, "error": "没有找到这个事项。"}
    drafts = (item.get("context") or {}).get("drafts") or {}
    botstore.resolve_ask(db, ask_id, "answered", {"option": picked, "text": words[:500]})
    botstore.append(db, row["chat_id"], "message", "owner", {"text": f"回答：{words}", "ask": ask_id})
    wants = picked == 0 if picked is not None else words.startswith("推送")
    if not wants:
        for push in botstore.pushes(db, number):
            if push["status"] == "draft":
                botstore.set_push(db, push["id"], "skipped", {"reason": "主人选择不推送"})
        botstore.add_event(db, number, "push", {"kind": "owner"}, {"status": "skipped"})
        botstore.set_status(db, number, "done", {"kind": "owner"}, note="主人选择不推送")
        botstore.set_item(db, number, wait_event=None)
        return {"ok": True, "ask_id": ask_id, "item": number, "status": "skipped"}
    webhooks = _webhooks(config)
    if not all(webhooks.values()):
        botstore.set_status(db, number, "needs_you", {"kind": "flow"}, note="没有配置群机器人地址")
        botstore.set_item(db, number, wait_event="没有配置群机器人地址，稿子发不出去")
        return {"ok": False, "error": "没有配置群机器人地址，稿子发不出去。", "item": number}
    # What is sent is what the owner was shown: the drafts kept with the item, not a new text.
    result = _send_all(config, number, drafts, webhooks)
    return {"ok": result["status"] == "sent", "ask_id": ask_id, "item": number, **result}
