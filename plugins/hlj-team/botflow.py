#!/usr/bin/env python3
"""How work moves between the bots: whoever made an item hands it down the flow, each bot answers, and the item comes out somewhere.

Nothing here talks to a model. The order of a job is written in the store by
these functions, so a bot that dies leaves a record the next step can read.
The shape an item goes through is the flow as it stood when the item was made,
written on the item: a flow changed later leaves an item on its way alone.

A node that takes no items of an item's kind stands aside and the item goes on
below it. Where the flow has ways out, the last judge's word is delivered by
them: a message to a group, a merge request on GitLab, a file on this machine.
Where it has none, the two drafts the judge wrote are pushed to the two groups
as they always were.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping
from urllib import error as urlerror
from urllib import request as urlrequest

import botfix
import botgitlab
import botgraph
import botkeys
import botstore
import launcher
import bothost
import botview
from bots import catalog

# The two drafts the judge writes, and the setting that names where each one goes.
PUSH_TARGETS = (("feedback", "feedback_webhook_env"), ("report", "deep_webhook_env"))
# Why a push is on an item: the ruling found the evidence short, and the group is told what to supply.
MISSING_PUSH = "missing_evidence"
# And why an item that could not go on at all was mentioned in the group. Each of these is said once for an item.
STOPPED_PUSH = "stopped"
OUTLET_PUSH = "outlet_failed"
NO_OUTLET_PUSH = "no_outlet"
NO_NODES_PUSH = "no_nodes"
BLOCKED_PUSH = "draft_blocked"
# What an item says in the group when it could not go on: nothing of how the team works goes in — no bot, no code, no variable.
FALLBACK_WORDS = "这件事暂时没能处理完，我们已经在跟进，暂时不需要你做什么。"
PUSH_QUESTION = "这两段稿子推到群里吗？"
PUSH_OPTIONS = ("推送", "不推送")
# The ways out, as the owner reads them.
OUTLET_NAME = botview.OUTLET_NAME
# What a judge is told about a shortfall that is our own fault: a source that was down is not something a colleague can supply.
JUDGE_TOOLS_LINE = (
    "上游报告里的 unavailable 是我们自己的数据源用不了，不是同事缺资料：缺口全是这一类时，insufficient 填 true、tool_blocked 填 true，missing 的 kind 写「工具不可用」、how 写怎么把数据源修好，并且不要向群里要资料。"
)
# How many times a piece of work that failed a check is handed back to the bot that made it, per item.
MAX_REASKS = 5
# What a way out says when the ruling, not the way out, is what is wrong: each is a thing the judge can put right.
REASK_CODES = ("OUTLET_BLOCKED", "OUTLET_NO_REPO", "OUTLET_NOTHING_TO_WRITE")
# And when the ruling's own drafts did not pass the check.
DRAFT_BLOCKED = "DRAFT_BLOCKED"
# The tool each part hands its work in with.
HAND_IN_TOOL = {"locator": "submit_report", "judge": "submit_verdict", "fixer": "submit_fix"}
# Why an item stopped for a reason of ours is written on it, and nothing is asked of the group.
TOOLS_DOWN_NOTE = "裁定是资料不足，卡在我们自己的数据源上：{what}。没有往群里要资料；把数据源修好后重试。"
# A group robot refuses a message over its byte budget, so a long draft goes in pieces.
WEBHOOK_BYTES = 3500
WEBHOOK_TIMEOUT = 30


def team(config: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Every bot there is, not only those on the flow now: an item on its way may name one that was since taken off."""
    return catalog.by_id(catalog.definitions(config))


def _names(config: Mapping[str, Any], bot_ids: list[str], outlets: Mapping[str, str] | None = None) -> str:
    known = team(config)
    names = []
    for bot_id in bot_ids:
        kind = str((outlets or {}).get(bot_id) or botgraph.OUTLETS.get(bot_id) or "")
        names.append(f"出口「{OUTLET_NAME[kind]}」" if kind else str((known.get(bot_id) or {}).get("name") or bot_id))
    return "、".join(names)


def _kind(item: Mapping[str, Any]) -> str:
    return str(item.get("task_type") or "debug")


def _takes(config: Mapping[str, Any], item: Mapping[str, Any], shape: Mapping[str, Any], node_id: str) -> bool:
    """Whether a node on the way takes an item of this kind: what was said on the flow, else what the bot says, else everything."""
    said = (shape.get("types") or {}).get(node_id)
    if said is None:
        said = (team(config).get(node_id) or {}).get("types")
    return not said or _kind(item) in said


def _below(shape: Mapping[str, Any], start: str) -> list[str]:
    """Every node work reaches from one node downwards."""
    reached: list[str] = []
    frontier = [str(node_id) for node_id in shape["down"].get(start) or []]
    while frontier:
        node_id = frontier.pop(0)
        if node_id not in reached:
            reached.append(node_id)
            frontier.extend(str(nxt) for nxt in shape["down"].get(node_id) or [])
    return reached


def _plan(item: Mapping[str, Any]) -> dict[str, Any]:
    """The shape an item goes through, as written on it when it was made.

    An item made before shapes were written on items goes the way the team shipped then, with no way out below
    the judge, and still does: what came later is not visited on it.
    """
    flow = (item.get("context") or {}).get("flow")
    if isinstance(flow, dict) and isinstance(flow.get("nodes"), list) and isinstance(flow.get("up"), dict) and isinstance(flow.get("down"), dict):
        return flow
    return botgraph.plan(botgraph.legacy(), catalog.INTAKE)


def _stop_with_owner(config: Mapping[str, Any], number: int, note: str, kind: str = STOPPED_PUSH, said: str = "",
                     stop_code: str = "", stop_reason: str = "") -> dict[str, Any]:
    """An item that cannot go on by itself waits with its owner, says why, and is mentioned in the group once:
    nothing an item goes through ends without a word leaving the team."""
    db = config["bots_db"]
    item = botstore.item(db, number) or {"number": number, "title": ""}
    # What the owner is told is why the item stopped; how the group was told is on the item's own record.
    # An empty kind means the group was already told when the step itself failed.
    if kind:
        _tell_group(config, db, number, item, _plan(item), kind, said or _fallback_text(item))
    botstore.set_status(db, number, "needs_you", {"kind": "flow"}, note=note[:200])
    # What the item stopped on is written on it, so that the ruling can be given back without anybody pressing anything.
    if stop_code:
        botstore.set_item(db, number, context={"stop": {"code": stop_code, "reason": stop_reason or note[:200]}})
    botstore.set_item(db, number, wait_event=note[:200])
    return {"state": "needs_you", "reason": note[:200]}


def _request(config: Mapping[str, Any], role: str, item: Mapping[str, Any], upstream: list[str], links: Mapping[str, Mapping[str, Any]]) -> str:
    """What a bot is asked for, by the part it plays, by how many reports wait for it, and by what kind of item it is."""
    kind = botview.TASK_LABEL.get(_kind(item), "排障")
    handed = [above for above in upstream if str((links.get(above) or {}).get("state")) == "done"]
    count = botview.count_word(len(handed))
    if role == "fixer":
        return "上游的裁定在下面。请只在工作副本里改代码：fix_read 读、fix_edit 改、fix_diff 看改动，改好用 submit_fix 交修复。改的是哪个仓库，写在事项的 work 里。"
    if role == "judge":
        if upstream and not handed:
            text = f"上游的 {_names(config, upstream)} 不接{kind}类事项，没有参与。请就事项本身查证再裁定；资料不够就写明缺什么。"
        elif handed:
            text = f"上游的{count}份报告都交了。请对照他们的证据裁定，并写出两段稿子。"
            aside = [above for above in upstream if above not in handed]
            if aside:
                text = f"上游的 {_names(config, aside)} 不接这类事项，没有参与，他们的报告不在下面。" + text
        else:
            text = f"派给你一件事：{item['title']}。上面没有报告，请就事项本身查证再裁定；资料不够就写明缺什么。"
        return text + {
            "debug": f"这是{kind}类事项：给研发的报告写清根因、位置和证据；问题在代码里就填 repo（代码快照里的目录，如 limao/order），修复靠它找到要改的地方。",
            "consultation": f"这是{kind}类事项：给同事看的摘要就是答案，写清怎么用、注意什么；不用查根因。",
            "requirement": f"这是{kind}类事项：把规格说明写进 spec（背景、要做成什么、验收标准），必须写。",
        }.get(_kind(item), "") + JUDGE_TOOLS_LINE
    # What can be read right now is said before the locator starts, so a source that is down is never searched and never
    # written down as "no records found".
    now = launcher.sources_line(config)
    if upstream and handed:
        return f"上游交了{count}份报告，都在下面。请接着查：查日志、查数仓、读代码，交一份你自己的报告，并说明你和上游哪里不一样。" + now
    if upstream:
        return f"派给你一件事：{item['title']}。上游没有参与这类事项，没有报告给你。查日志、查数仓、读代码，交一份你自己的报告。" + now
    return f"派给你一件事：{item['title']}。查日志、查数仓、读代码，交一份你自己的报告。" + now


def _unestablished(item: Mapping[str, Any]) -> bool:
    """Whether the ruling on an item says the evidence fell short: a cause was not settled, so there is nothing to fix, to merge or to write down."""
    return bool(((item.get("context") or {}).get("verdict") or {}).get("insufficient"))


def _our_own_tools(item: Mapping[str, Any]) -> str:
    """What the ruling says could not be read because our own sources were down, as one line; "" when what is short
    is something a colleague could supply. Only a ruling of insufficient evidence can be one of ours."""
    verdict = (item.get("context") or {}).get("verdict") or {}
    if not verdict.get("insufficient"):
        return ""
    missing = verdict.get("missing") if isinstance(verdict.get("missing"), list) else []
    ours = [
        str(entry.get("what") or "").strip()[:80]
        for entry in missing if isinstance(entry, Mapping) and entry.get("kind") == "工具不可用"
    ]
    if not (verdict.get("tool_blocked") or (missing and len(ours) == len(missing))):
        return ""
    return "、".join(name for name in ours if name)[:160] or "数据源用不了"


def _missing_evidence(item: Mapping[str, Any]) -> str:
    """What the judge said was missing, as one line; "" when the ruling stood on its own evidence."""
    verdict = (item.get("context") or {}).get("verdict") or {}
    missing = verdict.get("missing") if isinstance(verdict, Mapping) else None
    names = [str(entry.get("what") or "").strip()[:80] for entry in missing or [] if isinstance(entry, Mapping)] if isinstance(missing, list) else []
    return "、".join(name for name in names if name)[:160]


def reask(config: Mapping[str, Any], number: int, bot_id: str, role: str, reason: str) -> dict[str, Any] | None:
    """Hand a piece of work that failed a check back to the bot that made it, with what was wrong, and start its turn again.

    The bot is told the check it failed, in its own chat, and works on the item again; nobody is asked to press anything.
    For a ruling, everything it set going below the judge is forgotten — the links of the fixer and the ways out, the
    questions they were holding, the drafts waiting to be sent and the working copy — so that the new ruling walks the
    same flow from the start. None comes back once that bot has been asked MAX_REASKS times on this item: then the item
    stops with its owner, as it always did.
    """
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None:
        return None
    asked = len(botstore.events(db, number, kinds=["reask"]))
    if asked >= MAX_REASKS:
        return None
    if role == "judge":
        for ask in botstore.asks(db, item_number=number, status="open"):
            botstore.resolve_ask(db, ask["id"], "superseded")
        for push in botstore.pushes(db, number):
            if push["status"] == "draft":
                botstore.set_push(db, push["id"], "skipped", {"reason": "裁判重新裁定"})
        botstore.clear_links(db, number, bot_ids=_below(_plan(item), bot_id))
        botstore.set_item(db, number, context={"outlet_asks": {}, "work": None, "stop": None})
        botfix.clean(config, number)
    else:
        botstore.set_item(db, number, context={"stop": None})
    botstore.add_event(db, number, "reask", {"kind": "flow", "bot": bot_id}, {"reason": reason[:300], "time": asked + 1})
    chat = botstore.item_chat(db, bot_id, number, f"#{number} · {item.get('title') or ''}")
    tool = HAND_IN_TOOL.get(role, "submit_report")
    what = "裁定" if role == "judge" else "报告"
    again = "重新裁定，并重新写两段稿子" if role == "judge" else "重新查证，并写一份报告"
    text = f"上一次的{what}没有通过运行校验：{reason}。请{again}，仍然用 {tool} 交。"
    botstore.append(db, chat["id"], "message", "request", {"text": text, "item": number})
    botstore.set_link(db, number, bot_id, role, chat["id"], "running")
    turn = botstore.create_turn(db, chat["id"], bot_id, role, origin="flow", item_number=number)
    result = bothost.start(config, turn["id"])
    if not result.get("ok"):
        botstore.set_link(db, number, bot_id, role, chat["id"], "failed", error_code="BOT_CRASHED")
    botstore.set_status(db, number, "working", {"kind": "flow"}, note="重新裁定" if role == "judge" else "重新查证")
    botstore.set_item(db, number, wait_event=None)
    return {"bot": bot_id, "role": role, "turn": turn["id"], "ok": bool(result.get("ok")), "reask": asked + 1}


def _stuck_reason(db: Any, item: Mapping[str, Any]) -> tuple[str, str]:
    """Why an item is waiting: the check its ruling failed, and the words the judge is to be told.

    What the item stopped on is written on it; an item that stopped before that was written down is read from its
    own rows — the way out that failed, and the drafts that did not pass the check. ("", "") when it waits for
    something else.
    """
    context = item.get("context") or {}
    stop = context.get("stop") if isinstance(context.get("stop"), Mapping) else None
    if stop and stop.get("code"):
        return str(stop.get("code")), str(stop.get("reason") or "裁定没有通过运行校验")
    drafts = context.get("drafts") if isinstance(context.get("drafts"), Mapping) else {}
    errors = drafts.get("errors") if isinstance(drafts, Mapping) else None
    if errors:
        return DRAFT_BLOCKED, "稿子没过校验：" + "；".join(str(error) for error in errors)
    shape = _plan(item)
    for row in botstore.links(db, number=int(item["number"])):
        code = str(row.get("error_code") or "")
        if row.get("state") != "failed" or code not in REASK_CODES:
            continue
        kind = str((shape.get("outlets") or {}).get(str(row.get("bot_id"))) or "")
        note = str((row.get("report") or {}).get("note") or "")
        return code, f"出口「{OUTLET_NAME.get(kind, kind)}」 没走通：{note}"
    return "", ""


def resume_stuck(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Give the ruling back to its judge for every item that stopped because a ruling failed a check.

    Nobody has to press anything for it to be tried again: the item waits with its owner until the check is put
    right, and the judge is asked, at most MAX_REASKS times, with what was wrong.
    """
    db = config["bots_db"]
    started: list[dict[str, Any]] = []
    for item in botstore.items(db, statuses=("needs_you",)):
        code, reason = _stuck_reason(db, item)
        if code not in REASK_CODES and code != DRAFT_BLOCKED:
            continue
        number = int(item["number"])
        judge = next((row["bot_id"] for row in botstore.links(db, number=number)
                      if row["role"] == "judge" and row["state"] == "done"), "")
        if not judge:
            continue
        out = reask(config, number, judge, "judge", reason or "裁定没有通过运行校验")
        if out is None:
            # Asked as often as it may be asked: the item stays with its owner.
            botstore.set_item(db, number, context={"stop": None})
            continue
        started.append(out)
    return started


def _group_robot(config: Mapping[str, Any], shape: Mapping[str, Any]) -> tuple[str, str]:
    """The group robot a way out would use: the variable its address is kept in, and the address itself. A flow with no
    group way out, or one whose address is not set, falls back to whichever group robot is configured."""
    node = next((node_id for node_id, kind in (shape.get("outlets") or {}).items() if kind == "webhook"), "")
    settings = (shape.get("settings") or {}).get(node) or {}
    env = str(settings.get("env") or botgraph.WEBHOOK_ENVS[0])
    values = config.get("values") or {}
    url = str(values.get(env) or "").strip()
    if url:
        return env, url
    for name in botgraph.WEBHOOK_ENVS:
        found = str(values.get(name) or "").strip()
        if found:
            return name, found
    return env, ""


def _ask_text(item: Mapping[str, Any]) -> str:
    """What the group is asked for when the evidence fell short: what is missing, one line each. The reply the
    judge wrote for colleagues stands in when the ruling named nothing. "" when there is nothing to ask."""
    verdict = (item.get("context") or {}).get("verdict") or {}
    lines = []
    for entry in verdict.get("missing") if isinstance(verdict.get("missing"), list) else []:
        if not isinstance(entry, Mapping):
            continue
        what, how = str(entry.get("what") or "").strip()[:120], str(entry.get("how") or "").strip()[:120]
        if what:
            lines.append("- " + what + (f"（{how}）" if how else ""))
    if not lines:
        drafts = verdict.get("drafts") or {}
        written = str(drafts.get("feedback") or "").strip()
        return written if written and not drafts.get("errors") else ""
    head = f"**#{item['number']} {item['title']}**\n这件事还缺资料，暂时没法继续，麻烦在群里补一下："
    return head + "\n" + "\n".join(lines) + "\n补上后回复本群即可，我们会重新跟进。"


def _fallback_text(item: Mapping[str, Any]) -> str:
    """What the group is told about an item that could not go on: what the item is, and that it is being followed up."""
    head = f"**#{item.get('number')} {str(item.get('title') or '').strip()[:120]}**"
    return head + "\n" + FALLBACK_WORDS


def _tell_group(config: Mapping[str, Any], db: Any, number: int, item: Mapping[str, Any], shape: Mapping[str, Any],
                kind: str, content: str) -> str:
    """Say one thing about an item in the group, once for that reason on that item; a try that did not get through is
    tried again the next time the item is looked at. What comes back is a sentence for the owner: what went out, or
    why nothing did."""
    rows = [push for push in botstore.pushes(db, number) if (push.get("result") or {}).get("reason") == kind]
    if any(push["status"] == "sent" for push in rows):
        return "这件事已经往群里说过了。"
    if not content:
        _keep_push(db, number, rows, kind, "", "skipped", "没有要说的内容")
        return "没有往群里推：没有要说的内容。"
    if _mode(config) == "off":
        _keep_push(db, number, rows, kind, content, "skipped", "推送设置是 off")
        return "按设置没有往群里推。"
    env, url = _group_robot(config, shape)
    if not url:
        _keep_push(db, number, rows, kind, content, "failed", f"没有配置群机器人地址（{env}）")
        return f"群里没推成：没有配置群机器人地址（{env}）。"
    sent, note = send_webhook(url, content)
    _keep_push(db, number, rows, kind, content, "sent" if sent else "failed", note)
    botstore.add_event(db, number, "push", {"kind": "flow"}, {"status": "sent" if sent else "failed", "reason": kind})
    return "已把情况推送到群里。" if sent else f"群里没推成：{note}。"


def _keep_push(db: Any, number: int, rows: list[Mapping[str, Any]], kind: str, content: str, status: str, note: str) -> None:
    """Write how the notice about `kind` ended. A try that failed before is written over rather than piled up beside it."""
    failed = next((push for push in rows if push["status"] == "failed"), None)
    if failed is not None:
        botstore.set_push(db, failed["id"], status, {"reason": kind, "result": note})
    else:
        botstore.record_push(db, number, "webhook", content, status, {"reason": kind, "result": note})


def _mode(config: Mapping[str, Any]) -> str:
    """How things leave the team: at once, or only once the owner has said so, or not at all. At once unless said otherwise."""
    return str(config.get("bot_push") or "auto")


def _skip(config: Mapping[str, Any], db: Any, number: int, node_id: str, role: str, chat_id: str, item: Mapping[str, Any], why: str = "") -> dict[str, Any]:
    """A node on the way that takes no part in this item is marked as having stood aside, and the item goes on below it."""
    note = why or f"这件事是{botview.TASK_LABEL.get(_kind(item), '排障')}类事项，这里不接"
    botstore.append(db, chat_id, "message", "request", {"text": f"{note}，没有参与。", "item": number})
    botstore.set_link(db, number, node_id, role, chat_id, "skipped", {"note": note})
    return {"bot": node_id, "role": role, "ok": True, "skipped": True, "note": note}


def _working_copy(config: Mapping[str, Any], number: int, item: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Make the copy the fixer works in. What comes back is where it is, or "" and why there is none."""
    db = config["bots_db"]
    verdict = (item.get("context") or {}).get("verdict") or {}
    repo = str(verdict.get("repo") or "")
    if not repo:
        why = "裁定里没有写 repo，没有做修复"
    else:
        try:
            work = botfix.prepare(config, number, repo)
        except botfix.FixError as exc:
            why = f"没有做成工作副本：{exc.message}"
        else:
            botstore.set_item(db, number, context={"work": work})
            botstore.add_event(db, number, "work", {"kind": "flow"}, {"status": "ready", "repo": repo})
            return work, ""
    # The snapshot is never touched: a copy that could not be made leaves nothing behind.
    botstore.add_event(db, number, "work", {"kind": "flow"}, {"status": "skipped", "note": why})
    return None, why


def _start(config: Mapping[str, Any], number: int, item: Mapping[str, Any], bot_id: str, shape: Mapping[str, Any]) -> dict[str, Any]:
    """Give one node its turn on an item: a chat, the request in it, a link, and a turn (or, for a way out, the delivery).

    What a bot is asked depends on who is above it on this item and on what kind of item it is. A node that takes
    no items of that kind stands aside. A bot that is not there any more stops the item with its owner rather than
    leaving it waiting.
    """
    db = config["bots_db"]
    if bot_id in (shape.get("outlets") or {}):
        return _reach(config, number, item, bot_id, shape)
    bot = team(config).get(bot_id)
    role = str((bot or {}).get("role") or "")
    if bot is None or role not in ("locator", "judge", "fixer"):
        # Only a locator, a judge or a fixer can be handed an item. Anything else on the way is a hole in the flow, and the owner is told.
        why = f"流程里的 {bot_id} 不在了" if bot is None else f"流程里的 {bot_id} 是采集，不能接在别的 bot 下面"
        return {**_stop_with_owner(config, number, f"{why}，这件事走不下去。改好流程图后重试。"), "bot": bot_id, "ok": False, "error": why}
    upstream = [str(above) for above in shape["up"].get(bot_id) or []]
    links = {row["bot_id"]: row for row in botstore.links(db, number=number)}
    chat = botstore.item_chat(db, bot_id, number, f"#{number} · {item['title']}")
    if not _takes(config, item, shape, bot_id):
        return _skip(config, db, number, bot_id, role, chat["id"], item)
    if role == "fixer":
        if _unestablished(item):
            # Nothing was settled above, so there is nothing to change: a fix made now would be a guess in the code.
            return _skip(config, db, number, bot_id, role, chat["id"], item, "裁定是资料不足，原因没有定下来，修复没有做")
        work, why = _working_copy(config, number, item)
        if work is None:
            return _skip(config, db, number, bot_id, role, chat["id"], item, why)
    body: dict[str, Any] = {"text": _request(config, role, item, upstream, links), "item": number}
    source = str(shape.get("source") or catalog.INTAKE)
    # A request says who it comes from, as the locators' always did; a judge that has reports above it is told by them instead.
    if role not in ("judge", "fixer") or not any(str((links.get(above) or {}).get("state")) == "done" for above in upstream):
        body["from"] = upstream[0] if upstream else source
    for above in upstream:
        if str((links.get(above) or {}).get("state")) != "skipped":
            botstore.add_event(db, number, "answer", {"kind": "bot", "bot": above}, {"to": bot_id})
    if not upstream:
        botstore.add_event(db, number, "handoff", {"kind": "bot", "bot": source}, {"to": bot_id})
    botstore.append(db, chat["id"], "message", "request", body)
    botstore.set_link(db, number, bot_id, role, chat["id"], "running")
    turn = botstore.create_turn(db, chat["id"], bot_id, role, origin="flow", item_number=number)
    result = bothost.start(config, turn["id"])
    if not result.get("ok"):
        # A turn that could not start is ended right there, so the item is not kept waiting for it.
        botstore.set_link(db, number, bot_id, role, chat["id"], "failed", error_code="BOT_CRASHED")
    return {"bot": bot_id, "role": role, "turn": turn["id"], "ok": bool(result.get("ok"))}


def dispatch(config: Mapping[str, Any], number: int, from_bot: str = catalog.INTAKE) -> list[dict[str, Any]]:
    """Hand one item to whoever stands below the bot that made it: a chat each, the request in it, and a turn apiece.

    The shape the item goes through is written on the item now. A flow with
    nothing below its maker has nowhere to send an item, and says so.
    """
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None:
        return []
    shape = botgraph.plan(botgraph.load(config), from_bot)
    item = botstore.set_item(db, number, context={"flow": shape}) or item
    if not shape["nodes"]:
        _stop_with_owner(config, number, f"流程图上 {_names(config, [from_bot])} 的下面没有接别的 bot，这件事派不出去。改好流程图后重试。", kind=NO_NODES_PUSH)
        return []
    return [_start(config, number, item, bot_id, shape) for bot_id in shape["down"].get(from_bot, [])]


def revive(config: Mapping[str, Any], number: int) -> list[dict[str, Any]]:
    """Start every node that stands at the top of the item's flow and has no link: what was forgotten is begun again."""
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None:
        return []
    shape = _plan(item)
    have = {str(row["bot_id"]) for row in botstore.links(db, number=number)}
    source = str(shape.get("source") or catalog.INTAKE)
    return [_start(config, number, item, bot_id, shape) for bot_id in shape["down"].get(source, []) if bot_id not in have]


def _stopped(config: Mapping[str, Any], number: int, shape: Mapping[str, Any], links: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """An item that cannot go on: who failed, at what, and why. It waits with its owner until they are started again."""
    failed = [bot_id for bot_id in shape["nodes"] if bot_id in links and links[bot_id]["state"] == "failed"]
    if not failed:
        return None
    db = config["bots_db"]
    parts = []
    for role, words in (("locator", "没能交报告"), ("judge", "没能裁定"), ("fixer", "没能交修复"), ("outlet", "没走通")):
        mine = [bot_id for bot_id in failed if str(links[bot_id]["role"]) == role]
        if not mine:
            continue
        if role == "outlet":
            # Why a way out did not go through was said in words when it ended; its code is for the record.
            notes = "；".join(str((links[bot_id].get("report") or {}).get("note") or "未知原因") for bot_id in mine)
            parts.append(f"{_names(config, mine, shape.get('outlets'))} {words}：{notes}")
            continue
        codes = "、".join(sorted({str(links[bot_id].get("error_code") or "未知原因") for bot_id in mine}))
        parts.append(f"{_names(config, mine, shape.get('outlets'))} {words}（{codes}）")
    # A way out that failed has already told the group when it failed; only what failed above one is told here.
    kind = "" if all(str(links[bot_id]["role"]) == "outlet" for bot_id in failed) else STOPPED_PUSH
    return _stop_with_owner(config, number, "；".join(parts)[:200], kind=kind)


def converge(config: Mapping[str, Any], number: int) -> dict[str, Any]:
    """What happens next for an item, now that one bot's turn has ended.

    Every bot whose upstream has all handed in gets its turn. One failure, or a
    question nobody has answered, stops the item with its owner. When nothing is
    left to start and nothing is at work, the item is done.
    """
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None or item["status"] in botstore.CLOSED_STATUSES:
        return {"state": "closed"}
    shape = _plan(item)
    links = {row["bot_id"]: row for row in botstore.links(db, number=number) if row["bot_id"] in shape["up"]}
    # The maker of an item writes a link for each bot right below it as it hands the item out; one of those without a link is not handed out yet.
    pending = [bot_id for bot_id in shape["nodes"] if bot_id not in links]
    if any(not (shape["up"].get(bot_id) or []) for bot_id in pending):
        return {"state": "waiting", "reason": "还没有派完"}
    if botstore.asks(db, item_number=number, status="open"):
        return {"state": "needs_you", "reason": "有问题等主人回答"}
    halted = _stopped(config, number, shape, links)
    if halted is not None:
        return halted
    # Ready is whoever is still waiting for a turn with everybody above it finished (having handed in, or having stood aside);
    # whoever is above one still waiting has no link yet.
    ready = [bot_id for bot_id in pending if all(above in links and links[above]["state"] in botstore.FINISHED_LINKS for above in shape["up"].get(bot_id) or [])]
    if not ready:
        if pending or any(row["state"] not in botstore.FINISHED_LINKS for row in links.values()):
            return {"state": "waiting", "reason": "还有 bot 在查"}
        if item["status"] in ("working", "waiting"):
            ways = [bot_id for bot_id in shape["nodes"] if bot_id in (shape.get("outlets") or {})]
            if ways and all(str((links.get(way) or {}).get("state")) == "skipped" for way in ways):
                # Every way out stood aside and nothing was sent. The owner is told, rather than the item ending quietly,
                # when nothing could have come out: the ruling settled nothing, or no way out takes this kind of item.
                blocked = _our_own_tools(item)
                if blocked:
                    # Our own sources were down: the group is not asked for anything, and the owner is told what to fix.
                    return _stop_with_owner(config, number, TOOLS_DOWN_NOTE.format(what=blocked), kind="")
                if _unestablished(item):
                    short = f"：缺 {_missing_evidence(item)}" if _missing_evidence(item) else ""
                    return _stop_with_owner(config, number, f"裁定是资料不足{short}，这件事没有往下走，也没有送出去。补上资料后让裁判重新裁定。",
                                            kind=MISSING_PUSH, said=_ask_text(item))
                if all(not _takes(config, item, shape, way) for way in ways):
                    return _stop_with_owner(config, number, f"流程里的出口都不接{botview.TASK_LABEL.get(_kind(item), '排障')}类事项，这件事没有送出去。给出口加上这类事项，或者改这件事的类型。",
                                            kind=NO_OUTLET_PUSH)
            came_out = [f"{OUTLET_NAME[shape['outlets'][way]]}：{str((links[way].get('report') or {}).get('note') or '已完成')}" for way in ways if links.get(way, {}).get("state") == "done"]
            stood = [str((links[way].get("report") or {}).get("note") or "") for way in ways if links.get(way, {}).get("state") == "skipped" and _takes(config, item, shape, way)]
            # What came out is the note on the item; when nothing did, why each way out stood aside is.
            note = "、".join(came_out or [words for words in stood if words] or ["流程走完了"])[:200]
            botstore.set_status(db, number, "done", {"kind": "flow"}, note=note)
            botstore.set_item(db, number, wait_event=None)
        return {"state": "done"}
    started = [_start(config, number, item, bot_id, shape) for bot_id in ready]
    # Something that became ready because a node above it stood aside just now, and takes no part in this item either,
    # is marked so at once; the rest waits until the owner has answered whatever is open.
    links = {row["bot_id"]: row for row in botstore.links(db, number=number) if row["bot_id"] in shape["up"]}
    aside = [
        bot_id for bot_id in shape["nodes"] if bot_id not in links and bot_id in shape["up"]
        and all(above in links and links[above]["state"] in botstore.FINISHED_LINKS for above in shape["up"].get(bot_id) or [])
        and not _takes(config, item, shape, bot_id)
    ]
    started.extend(_start(config, number, item, bot_id, shape) for bot_id in aside)
    if not all(entry["ok"] for entry in started):
        # One that could not start failed like any other step; one that is not there any more said so when it was asked.
        links = {row["bot_id"]: row for row in botstore.links(db, number=number) if row["bot_id"] in shape["up"]}
        halted = _stopped(config, number, shape, links)
        return halted or {"state": "needs_you", "reason": "；".join(str(entry.get("error") or "") for entry in started if not entry["ok"])}
    reasked = next((entry for entry in started if entry.get("reask")), None)
    if reasked is not None:
        # The ruling was handed back: what the other ways out were holding is withdrawn, and the judge is at work again.
        return {"state": "judging", "turn": reasked["turn"]}
    waiting = next((entry for entry in started if entry.get("ask")), None)
    if waiting is not None:
        return {"state": "needs_you", "reason": "等主人确认后才送出去", "ask": waiting["ask"]}
    ruling = next((entry for entry in started if entry["role"] == "judge"), None)
    if ruling is not None:
        return {"state": "judging", "turn": ruling["turn"]}
    # What was started may have ended at once (a way out that stood aside, or wrote its file), and the item is looked at again:
    # every node started here has a link now, so each look starts with less left to do.
    return converge(config, number)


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
    shape = _plan(item)
    source = str(shape.get("source") or catalog.INTAKE)
    started: list[dict[str, Any]] = []
    for link in failed:
        bot_id, role, chat_id = str(link["bot_id"]), str(link["role"]), str(link["chat_id"])
        upstream = [str(above) for above in shape["up"].get(bot_id) or []]
        if role in ("fixer", "outlet"):
            # Both are started the way the flow starts them: the one needs its working copy made again, the other tries once more to deliver.
            started.append(_start(config, number, item, bot_id, shape))
            continue
        if role == "judge":
            count = botview.count_word(len(upstream))
            body: dict[str, Any] = {
                "text": f"上一次没能裁定。请重新对照上游的{count}份报告裁定，并写出两段稿子。" if upstream else "上一次没能裁定。请重新就事项本身裁定，并写出两段稿子。",
                "item": number,
            }
        else:
            body = {"text": f"又派给你这件事：{item['title']}。上一次没有交成报告，请重新查日志、查数仓、读代码，交一份你自己的报告。", "from": upstream[0] if upstream else source, "item": number}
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
    state: dict[str, Any] = {}
    if any(entry["role"] == "outlet" for entry in started):
        # A way out ends as it starts, or waits for the owner: the item is looked at again, as it is when a turn ends.
        state = converge(config, number)
    return {"ok": True, "item": number, "started": started, "state": state.get("state")}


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


def _send_all(config: Mapping[str, Any], number: int, drafts: Mapping[str, Any], webhooks: Mapping[str, str],
              judge: str = catalog.JUDGE) -> dict[str, Any]:
    """Send the two drafts to the two groups. A group with no robot configured is left out and said so; as long as one
    of them went out the item has left the team, and what did not go is written on it."""
    db = config["bots_db"]
    waiting = {push["target"]: push for push in botstore.pushes(db, number) if push["status"] == "draft"}
    results: dict[str, Any] = {}
    sent_any = False
    for name, _env in PUSH_TARGETS:
        content = str(drafts.get(name) or "")
        url = str(webhooks.get(name) or "").strip()
        sent, note = send_webhook(url, content) if url else (False, "没有配置这个群的机器人地址")
        sent_any = sent_any or sent
        results[name] = {"ok": sent, "note": note}
        if name in waiting:
            botstore.set_push(db, waiting[name]["id"], "sent" if sent else "failed", {"result": note})
        else:
            botstore.record_push(db, number, name, content, "sent" if sent else "failed", {"result": note})
    botstore.add_event(db, number, "push", {"kind": "bot", "bot": judge}, {"status": "sent" if sent_any else "failed", "results": results})
    missed = "；".join(f"{name}：{result['note']}" for name, result in results.items() if not result["ok"])
    if sent_any:
        botstore.set_status(db, number, "done", {"kind": "flow"}, note=("已推送到群里" + (f"（{missed}）" if missed else ""))[:200])
        botstore.set_item(db, number, wait_event=None)
        return {"status": "sent", "results": results}
    _stop_with_owner(config, number, f"推送没有成功：{missed}"[:160])
    return {"status": "failed", "results": results}


def _rulers(config: Mapping[str, Any], item: Mapping[str, Any]) -> list[str]:
    """The judges whose word ends an item, in the order its nodes come: the ones with no judge below them on the item's flow."""
    shape = _plan(item)
    known = team(config)
    return [
        bot_id for bot_id in shape["nodes"]
        if str((known.get(bot_id) or {}).get("role")) == "judge"
        and not any(str((known.get(below) or {}).get("role")) == "judge" for below in _below(shape, bot_id))
    ]


def _ruling(shape: Mapping[str, Any], node_id: str, links: Mapping[str, Mapping[str, Any]]) -> str:
    """The judge whose word a way out delivers: the nearest one above it that has ruled, or whoever is above it, or the shipped judge."""
    judges = [bot_id for bot_id in shape["nodes"] if str((links.get(bot_id) or {}).get("role")) == "judge"]
    for above in reversed(shape["up"].get(node_id) or []):
        if str((links.get(above) or {}).get("state")) == "done" and str((links.get(above) or {}).get("role")) == "judge":
            return above
    return (shape["up"].get(node_id) or judges or [catalog.JUDGE])[0]


def _spec_path(config: Mapping[str, Any], number: int) -> Path:
    """Where a specification is written: with the item's own files, under the name the owner asked for."""
    root = config.get("items_root") or (Path(config["data_dir"]) / "items")
    return Path(root) / str(number) / "spec.md"


def _plan_outlet(config: Mapping[str, Any], number: int, item: Mapping[str, Any], node_id: str, kind: str, shape: Mapping[str, Any]) -> dict[str, Any]:
    """What a way out would do with this item, worked out before anything leaves: what goes where, and what is wrong with it.

    A group robot's address is in what comes back for the moment of sending and is never written anywhere else.
    """
    context = item.get("context") or {}
    verdict = context.get("verdict") or {}
    drafts = verdict.get("drafts") or {}
    settings = (shape.get("settings") or {}).get(node_id) or {}
    if kind == "spec":
        text = str(verdict.get("spec") or "")
        if not text:
            return {"ok": False, "error": "裁定里没有 spec，没有可写的需求说明。", "code": "OUTLET_NOTHING_TO_WRITE"}
        return {"ok": True, "text": text}
    if kind == "webhook":
        if drafts.get("errors"):
            return {"ok": False, "error": "稿子没过校验：" + "；".join(str(error) for error in drafts["errors"]), "code": "OUTLET_BLOCKED"}
        env = str(settings.get("env") or botgraph.WEBHOOK_ENVS[0])
        url = str((config.get("values") or {}).get(env) or "").strip()
        if not url:
            return {"ok": False, "error": f"没有配置群机器人地址（{env}）。", "code": "OUTLET_NOT_CONFIGURED"}
        return {"ok": True, "text": str(drafts.get("feedback") or ""), "url": url, "question": "把给同事的回复推送到群吗？", "options": ("推送", "不推送")}
    project = str(verdict.get("repo") or (context.get("work") or {}).get("repo") or "")
    if not project:
        return {"ok": False, "error": "裁定没有写 repo，没有指到代码仓库，没有东西可以提合并请求。", "code": "OUTLET_NO_REPO"}
    if not str((config.get("values") or {}).get(botgitlab.TOKEN_ENV) or "").strip():
        # Said before the owner is asked, not after they said yes: only the name of the variable, never what is in it.
        return {"ok": False, "error": f"没有配置 {botgitlab.TOKEN_ENV}，无法提交到 GitLab。", "code": "GITLAB_NO_TOKEN"}
    fix, work = context.get("fix"), context.get("work") or {}
    if fix and work.get("work"):
        try:
            files = botfix.changes(Path(str(work["work"])))
        except botfix.FixError as exc:
            return {"ok": False, "error": exc.message, "code": exc.code}
        unreadable = [entry["path"] for entry in files if entry.get("binary") or entry.get("oversize")]
        if unreadable:
            return {"ok": False, "error": "这些文件不是文本，或者太大了，带不进合并请求：" + "、".join(unreadable[:5]), "code": "OUTLET_UNREADABLE"}
        actions = [
            {"action": {"added": "create", "modified": "update"}.get(entry["status"], "delete"), "file_path": entry["path"],
             **({} if entry["status"] == "deleted" else {"content": entry["content"]})}
            for entry in files
        ]
        description = (
            f"{fix.get('summary') or ''}\n\n## 裁定\n{verdict.get('summary') or ''}\n\n{verdict.get('reasoning') or ''}\n\n## 验证\n{fix.get('tests') or '没有跑测试'}\n\n"
            "由 HLJ 小队提交，没有跑测试。"
        )
    else:
        # With no fix to carry, the merge request holds the report, so that nothing an item found is lost.
        report = str(drafts.get("report") or verdict.get("summary") or "")
        actions = [{"action": "create", "file_path": f"hlj-reports/{number}.md", "content": report}]
        description = "这次只带了定位报告，没有修复。\n\n" + report
    branch = str(settings.get("branch") or "master")
    return {
        "ok": True, "project": project, "branch": branch, "source": f"hlj/fix-{number}", "actions": actions,
        "title": f"#{number} {item['title']}"[:250], "description": description[:60000],
        "question": f"在 GitLab 上建合并请求吗？{project}，{len(actions)} 个文件，目标分支 {branch}", "options": ("创建 MR", "不创建"),
    }


def _run_outlet(config: Mapping[str, Any], number: int, kind: str, plan: Mapping[str, Any]) -> dict[str, Any]:
    """Do what a way out does. What comes back says whether it worked, in words, and holds no credential."""
    if kind == "spec":
        path = _spec_path(config, number)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            botkeys.write_private(path, str(plan["text"]))
        except OSError:
            return {"ok": False, "note": "没能写进 spec.md", "code": "OUTLET_WRITE_FAILED"}
        return {"ok": True, "note": "已写入 spec.md", "result": {"did": "written", "path": str(path)}}
    if kind == "webhook":
        sent, note = send_webhook(str(plan["url"]), str(plan["text"]))
        return {"ok": sent, "note": note, "code": "OUTLET_SEND_FAILED", "result": {"did": "sent" if sent else "failed"}}
    try:
        opened = botgitlab.open_merge(
            config, str(plan["project"]), str(plan["branch"]), str(plan["source"]), str(plan["title"]), str(plan["description"]), list(plan["actions"]),
        )
    except botgitlab.GitlabError as exc:
        return {"ok": False, "note": exc.message, "code": exc.code}
    return {"ok": True, "note": "合并请求已创建", "result": {"did": "opened", **opened}}


def _outlet_end(config: Mapping[str, Any], number: int, node_id: str, kind: str, chat: str, judge: str, outcome: Mapping[str, Any], plan: Mapping[str, Any]) -> dict[str, Any]:
    """Record how one way out ended: on the item, in its chat, and on the row of the delivery itself."""
    db = config["bots_db"]
    state = "skipped" if outcome.get("skipped") else "done" if outcome.get("ok") else "failed"
    result = {key: value for key, value in (outcome.get("result") or {}).items()}
    result["note"] = outcome.get("note")
    botstore.set_link(db, number, node_id, "outlet", chat, state, result, error_code=str(outcome["code"]) if state == "failed" else None)
    if state != "skipped" or outcome.get("note") == "主人选择不推送":
        # A delivery the owner was asked about ends on its own row, whichever way it went; one that stood aside before
        # anyone was asked (another kind of item, nothing settled, the setting at off) was recorded when it stood aside.
        waiting = [push for push in botstore.pushes(db, number) if push["status"] == "draft" and str((push.get("result") or {}).get("outlet") or "") == node_id]
        # How it ended is kept the way the two drafts always kept it: under "result", in words.
        kept = {key: value for key, value in result.items() if key != "note"}
        written = {**kept, **({"reason": outcome["note"]} if state == "skipped" else {"result": outcome["note"]})}
        for push in waiting:
            botstore.set_push(db, push["id"], "sent" if state == "done" else state, written)
        if not waiting and state != "skipped":
            botstore.record_push(db, number, kind, str(plan.get("text") or plan.get("description") or ""), "sent" if outcome.get("ok") else "failed", written)
    botstore.add_event(db, number, "outlet", {"kind": "flow"}, {"outlet": node_id, "way": kind, **result, "status": state})
    if state == "failed":
        note = f"{OUTLET_NAME[kind]}没走通：{outcome.get('note')}"
        # What the owner is told, said the same way, so that the judge is given the words the owner sees.
        said = f"出口「{OUTLET_NAME[kind]}」 没走通：{outcome.get('note')}"
        _stop_with_owner(config, number, note, kind=OUTLET_PUSH, stop_code=str(outcome.get("code") or ""), stop_reason=said)
    return {"bot": node_id, "role": "outlet", "ok": state != "failed", "skipped": state == "skipped"}


def _reach(config: Mapping[str, Any], number: int, item: Mapping[str, Any], node_id: str, shape: Mapping[str, Any]) -> dict[str, Any]:
    """Hand an item to a way out: it is sent, written or opened, or left for the owner to say yes to."""
    db = config["bots_db"]
    kind = str((shape.get("outlets") or {}).get(node_id) or "")
    links = {row["bot_id"]: row for row in botstore.links(db, number=number)}
    judge = _ruling(shape, node_id, links)
    chat = botstore.item_chat(db, judge, number, f"#{number} · {item['title']}")["id"]
    if not _takes(config, item, shape, node_id):
        return _skip(config, db, number, node_id, "outlet", chat, item)
    blocked = _our_own_tools(item)
    if blocked:
        # Nothing leaves when the shortfall is our own: a message asking the group for what our tools could not read would be a lie.
        return _skip(config, db, number, node_id, "outlet", chat, item, f"裁定卡在我们自己的数据源上（{blocked}），没有送出去")
    if kind in ("gitlab", "spec") and _unestablished(item):
        # Nothing was settled above: a merge request or a specification made now would be a guess. A message to the
        # group still goes, because the reply to the colleague is how what is missing gets asked for.
        return _skip(config, db, number, node_id, "outlet", chat, item, {"gitlab": "裁定是资料不足，没有提合并请求", "spec": "裁定是资料不足，没有写 spec.md"}[kind])
    botstore.set_link(db, number, node_id, "outlet", chat, "running")
    botstore.append(db, chat, "message", "request", {"text": f"这件事交给了出口「{OUTLET_NAME.get(kind, kind)}」。", "item": number, "from": judge})
    plan = _plan_outlet(config, number, item, node_id, kind, shape)
    if not plan.get("ok"):
        if str(plan.get("code") or "") in REASK_CODES:
            # What is wrong is the ruling, not the way out: the judge is told what failed and rules again.
            asked = reask(config, number, judge, "judge", str(plan.get("error") or ""))
            if asked is not None:
                return asked
        return _outlet_end(config, number, node_id, kind, chat, judge, {"ok": False, "note": plan.get("error"), "code": plan.get("code") or "OUTLET_FAILED"}, {})
    mode = _mode(config)
    if kind != "spec" and mode == "off":
        botstore.record_push(db, number, kind, str(plan.get("text") or plan.get("description") or ""), "skipped", {"reason": "推送设置是 off"})
        return _outlet_end(config, number, node_id, kind, chat, judge, {"ok": True, "skipped": True, "note": "推送设置是 off，按设置没有做"}, plan)
    if kind == "spec" or mode == "auto":
        return _outlet_end(config, number, node_id, kind, chat, judge, _run_outlet(config, number, kind, plan), plan)
    # Nothing leaves until the owner says so.
    botstore.record_push(db, number, kind, str(plan.get("text") or plan.get("description") or ""), "draft", {"outlet": node_id})
    ask = botstore.create_ask(db, number, judge, chat, str(plan["question"]), list(plan["options"]), 0, kind="push_confirm")
    botstore.append(db, chat, "card", None, {"card": "ask", "ask": ask["id"]})
    # Another way out may have asked in this same round, after `item` was read: merge into what is kept now, not into that.
    fresh = botstore.item(db, number) or item
    botstore.set_item(db, number, context={"outlet_asks": {**((fresh.get("context") or {}).get("outlet_asks") or {}), node_id: ask["id"]}})
    botstore.set_status(db, number, "needs_you", {"kind": "bot", "bot": judge}, note=str(plan["question"]))
    botstore.set_item(db, number, wait_event=f"{OUTLET_NAME.get(kind, kind)}：{plan['question']}")
    return {"bot": node_id, "role": "outlet", "ok": True, "ask": ask["id"]}


def delivered(config: Mapping[str, Any], number: int) -> bool:
    """Whether anything of an item has already left the flow: a message sent, a merge request opened, a file written."""
    db = config["bots_db"]
    if any(push["status"] == "sent" for push in botstore.pushes(db, number)):
        return True
    return any(
        str(row.get("role")) == "outlet" and str(row.get("state")) == "done"
        for row in botstore.links(db, number=number)
    )


def decide_push(config: Mapping[str, Any], number: int, verdict: Mapping[str, Any], judge: str = "") -> dict[str, Any]:
    """What to do with the two drafts a judge wrote.

    Only a judge with nobody below it on the item's flow ends the item; with
    more than one at the bottom, the last to rule does, with what is kept on
    the item. A draft that fails a check is never sent. With the setting at
    "ask" (the default) nothing leaves until the owner says so; at "auto" it is
    sent only when both group robots are configured, and otherwise waits like
    "ask"; at "off" it is recorded and dropped.
    """
    db = config["bots_db"]
    item = botstore.item(db, number)
    if item is None:
        return {"status": "none"}
    drafts = (verdict or {}).get("drafts") or {}
    errors = list(drafts.get("errors") or [])
    rulers = _rulers(config, item)
    if judge and judge not in rulers:
        # A judge with someone below it has made a step, not the end: the next one reads what it ruled.
        return {"status": "step"}
    judge_id = judge or (rulers[-1] if rulers else catalog.JUDGE)
    chat_id = botstore.item_chat_id(judge_id, number)
    if errors:
        note = "稿子没过校验：" + "；".join(errors)
        asked = reask(config, number, judge_id, "judge", note)
        if asked is not None:
            return {"status": "reask", **asked}
        botstore.add_event(db, number, "push", {"kind": "bot", "bot": judge_id}, {"status": "blocked", "errors": errors})
        _stop_with_owner(config, number, note, kind=BLOCKED_PUSH, stop_code=DRAFT_BLOCKED, stop_reason=note)
        return {"status": "blocked", "errors": errors}
    ruled = {row["bot_id"]: row["state"] for row in botstore.links(db, number=number) if row["role"] == "judge"}
    if any(ruled.get(other) != "done" for other in rulers if other != judge_id):
        return {"status": "waiting", "note": "还有裁判没有裁定"}
    blocked = _our_own_tools(item)
    if blocked:
        # Our own sources were down: nothing is pushed, and the item waits with its owner until they are fixed.
        botstore.add_event(db, number, "push", {"kind": "bot", "bot": judge_id}, {"status": "held", "reason": "tool_blocked"})
        _stop_with_owner(config, number, TOOLS_DOWN_NOTE.format(what=blocked), kind="")
        return {"status": "held", "blocked": blocked}
    ways = _below(_plan(item), judge_id)
    if ways:
        # Something stands below this judge (a fixer, or a way out, or both): the flow carries the item on from here,
        # as it starts everything else, and the last of them delivers it.
        botstore.add_event(db, number, "push", {"kind": "bot", "bot": judge_id}, {"status": "flow", "below": ways})
        return {"status": "flow", "below": ways}
    mode = _mode(config)
    if mode == "off":
        for name, _env in PUSH_TARGETS:
            botstore.record_push(db, number, name, str(drafts.get(name) or ""), "skipped", {"reason": "推送设置是 off"})
        botstore.add_event(db, number, "push", {"kind": "bot", "bot": judge_id}, {"status": "skipped"})
        botstore.set_status(db, number, "done", {"kind": "flow"}, note="裁定完成，按设置不推送")
        botstore.set_item(db, number, wait_event=None)
        return {"status": "skipped"}
    webhooks = _webhooks(config)
    if mode == "auto":
        # What can be sent is sent at once, to whichever group robots are configured; what could not is said in words.
        return _send_all(config, number, drafts, webhooks, judge_id)
    for name, _env in PUSH_TARGETS:
        botstore.record_push(db, number, name, str(drafts.get(name) or ""), "draft")
    ask = botstore.create_ask(db, number, judge_id, chat_id, PUSH_QUESTION, PUSH_OPTIONS, 0, kind="push_confirm")
    botstore.append(db, chat_id, "card", None, {"card": "ask", "ask": ask["id"]})
    botstore.set_status(db, number, "needs_you", {"kind": "bot", "bot": judge_id}, note=PUSH_QUESTION)
    botstore.set_item(db, number, wait_event=f"两段稿子待确认：{PUSH_QUESTION}")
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
    # The asks a way out is waiting on are kept by the way out's node; the card the owner answered is one of their ids.
    outlet = next((node for node, waiting in ((item.get("context") or {}).get("outlet_asks") or {}).items() if str(waiting) == str(ask_id)), "")
    if outlet:
        return _answer_outlet(config, row, item, outlet, wants)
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
    # The push is the judge's that asked, as the confirmation card is.
    result = _send_all(config, number, drafts, webhooks, str(row.get("bot_id") or catalog.JUDGE))
    return {"ok": result["status"] == "sent", "ask_id": ask_id, "item": number, **result}


def _answer_outlet(config: Mapping[str, Any], row: Mapping[str, Any], item: Mapping[str, Any], outlet: str, wants: bool) -> dict[str, Any]:
    """The owner's answer to a way out's confirmation: it delivers the item now, or stands aside for good."""
    db = config["bots_db"]
    number = int(row["item_number"])
    shape = _plan(item)
    kind = str((shape.get("outlets") or {}).get(outlet) or "")
    chat, judge = str(row.get("chat_id") or ""), str(row.get("bot_id") or "")
    context = item.get("context") or {}
    botstore.set_item(db, number, context={"outlet_asks": {node: ask for node, ask in (context.get("outlet_asks") or {}).items() if node != outlet}})
    if not kind:
        return {"ok": False, "error": "这件事的流程里已经没有这个出口了。", "item": number}
    if not wants:
        botstore.add_event(db, number, "push", {"kind": "owner"}, {"status": "skipped", "outlet": outlet})
        outcome = _outlet_end(config, number, outlet, kind, chat, judge, {"ok": True, "skipped": True, "note": "主人选择不推送"}, {})
    else:
        plan = _plan_outlet(config, number, item, outlet, kind, shape)
        done = _run_outlet(config, number, kind, plan) if plan.get("ok") else {"ok": False, "note": plan.get("error"), "code": plan.get("code")}
        outcome = _outlet_end(config, number, outlet, kind, chat, judge, done, plan)
        # Once the merge request is open, the working copy has done its work.
        if kind == "gitlab" and outcome.get("ok"):
            botfix.clean(config, number)
    if outcome.get("ok"):
        # Back to work, so that the flow ends the item when nothing else is waiting.
        botstore.set_status(db, number, "working", {"kind": "owner"}, note="已确认")
        botstore.set_item(db, number, wait_event=None)
    state = converge(config, number)
    if state.get("state") == "needs_you":
        # Another way out is still holding its own question: the item stays with its owner, not back at work.
        botstore.set_status(db, number, "needs_you", {"kind": "flow"}, note="等主人确认后才送出去")
    return {"ok": bool(outcome.get("ok")), "ask_id": str(row.get("id") or ""), "item": number, "status": state.get("state")}
