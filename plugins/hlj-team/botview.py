"""What the page shows, worked out from the rows the store keeps.

Pure functions over plain rows, so a scripted demo and a live home go through
the same reasoning, and the reasoning can be tested without a database.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping

BEIJING = timezone(timedelta(hours=8))

STATUS_LABEL = {"planned": "已计划", "working": "进行中", "waiting": "等待中", "needs_you": "需要你", "done": "已完成", "canceled": "已取消"}
GROUP_LABEL = {"needs_you": "需要你", "working": "进行中", "waiting": "等待中", "planned": "已计划", "closed": "已关闭"}
GROUP_ORDER = ("needs_you", "working", "waiting", "planned", "closed")
CLOSED_GROUP = "closed"
LINK_LABEL = {"queued": "排队中", "running": "进行中", "done": "已交报告", "failed": "失败", "skipped": "未参与"}
ROLE_LABEL = {"intake": "采集", "locator": "定位", "judge": "裁判", "fixer": "修复", "outlet": "出口"}
# What kind of matter an item is, and the ways an item leaves the flow, as the owner reads them.
TASK_LABEL = {"debug": "排障", "consultation": "使用咨询", "requirement": "需求"}
OUTLET_NAME = {"webhook": "群消息", "gitlab": "GitLab MR", "spec": "spec.md"}
PUSH_LABEL = {"feedback": "反馈群摘要", "deep": "研发群报告", "report": "研发群报告", "webhook": "群消息", "gitlab": "GitLab MR", "spec": "spec.md"}
ACTOR_LABEL = {"owner": "你", "flow": "流程"}

# What a failure code means, in words a person can act on. The same words are
# written into the chat when a turn ends badly.
REASONS = {
    "MODEL_NO_QUOTA": "额度不足",
    "MODEL_NOT_ACTIVATED": "产品未开通",
    "MODEL_AUTH_FAILED": "密钥无效",
    "MODEL_RATE_LIMITED": "被限流",
    "MODEL_NOT_FOUND": "型号不存在",
    "MODEL_UPSTREAM_ERROR": "上游服务异常",
    "TRIAGE_NO_CREDENTIAL": "没有配置密钥",
    "TRIAGE_NOT_CONFIGURED": "没有配置端点",
    "TRIAGE_BAD_BASE_URL": "端点地址不合法",
    "TRIAGE_INSECURE_BASE_URL": "端点不是 https",
    "TRIAGE_TIMEOUT": "调用超时",
    "TRIAGE_NETWORK": "网络不通",
    "TRIAGE_BAD_RESPONSE": "返回格式不对",
    "TRIAGE_EMPTY_RESPONSE": "没有返回内容",
    "BOT_STOPPED": "被你停止",
    "BOT_STEP_LIMIT": "步数用完了，还没得出结果",
    "BOT_TIME_LIMIT": "时间到了，还没得出结果",
    "BOT_NO_FINAL_ANSWER": "模型没有给出最终答复",
    "BOT_CRASHED": "进程中途退出",
    "BOT_BAD_TOOL_CALL": "模型调用工具的参数不对",
    "BOT_NOT_CONFIGURED": "这个 bot 还没有配置模型",
    "COMPUTER_WINDOW_HIDDEN": "无影云的窗口不在屏幕上",
    "COMPUTER_NO_PERMISSION": "没有屏幕录制或辅助功能权限",
    "COMPUTER_UNAVAILABLE": "这台机器不能操作窗口",
    "COMPUTER_BUSY": "云手机画面没有响应",
    "PUSH_NOT_CONFIGURED": "没有配置群机器人地址",
    "PUSH_REJECTED": "稿子没过校验",
    "PUSH_FAILED": "发送失败",
}


def reason(code: Any) -> str:
    text = str(code or "")
    return REASONS.get(text, text or "未知原因")


def count_word(count: Any) -> str:
    """A small number as it is said in Chinese, and a large one as it is written: 三 for 3, 两 for 2, 12 for 12."""
    try:
        number = int(count)
    except (TypeError, ValueError):
        return "0"
    return ("零一两三四五六七八九十")[number] if 0 <= number <= 10 else str(number)


def _time(value: Any) -> datetime | None:
    text = str(value or "")
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _seconds(start: Any, end: Any) -> int | None:
    first, last = _time(start), _time(end)
    if first is None or last is None:
        return None
    return max(0, int((last - first).total_seconds()))


def duration(seconds: Any) -> str:
    """A length of time the way it is said: 42 秒, 1 分 20 秒, 2 小时 5 分."""
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return ""
    if total < 60:
        return f"{total} 秒"
    minutes, rest = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} 分" + (f" {rest} 秒" if rest else "")
    hours, minutes = divmod(minutes, 60)
    return f"{hours} 小时" + (f" {minutes} 分" if minutes else "")


def clock(value: Any, now: Any = None) -> str:
    """A moment on the owner's clock: the time today, 昨天 with the time, or the date."""
    moment = _time(value)
    if moment is None:
        return ""
    local = moment.astimezone(BEIJING)
    reference = (_time(now) or datetime.now(timezone.utc)).astimezone(BEIJING)
    if local.date() == reference.date():
        return local.strftime("%H:%M")
    if (reference.date() - local.date()).days == 1:
        return "昨天 " + local.strftime("%H:%M")
    if local.year == reference.year:
        return f"{local.month}月{local.day}日"
    return f"{local.year}年{local.month}月{local.day}日"


def group_of(status: str) -> str:
    return CLOSED_GROUP if status in ("done", "canceled") else status


def actor_label(actor: dict[str, Any] | None, names: dict[str, str] | None = None) -> str:
    who = dict(actor or {})
    kind = who.get("kind")
    if kind == "owner":
        return "你"
    if kind == "bot":
        return (names or {}).get(str(who.get("bot") or ""), str(who.get("bot") or "bot"))
    return "流程"


# ---------------------------------------------------------------- turns

def turn_status(turn: dict[str, Any], now: Any = None, alive: Callable[[Any], bool] | None = None) -> dict[str, Any]:
    """The line under a bot's last words: 思考中, 处理中…, 已工作 1 分, or how it ended."""
    status = str(turn.get("status") or "")
    started = turn.get("started_at") or turn.get("created_at")
    ended = turn.get("ended_at")
    if status in ("queued", "running"):
        elapsed = _seconds(started, now)
        if alive is not None and turn.get("pid") and not alive(turn["pid"]):
            return {"status": "interrupted", "label": "已中断", "elapsed": elapsed, "error_code": "BOT_CRASHED", "started_at": started}
        thinking = not turn.get("steps")
        return {"status": "running", "label": "思考中" if thinking else "处理中…", "elapsed": elapsed, "started_at": started}
    elapsed = _seconds(started, ended) if ended else None
    if status == "done":
        label = f"已工作 {duration(elapsed)}" if elapsed is not None else "已结束"
    elif status == "failed":
        label = f"{duration(elapsed)}后失败" if elapsed is not None else "失败"
    elif status == "interrupted":
        label = f"{duration(elapsed)}后中断" if elapsed is not None else "已中断"
    else:
        label = STATUS_LABEL.get(status, status)
    return {"status": status, "label": label, "elapsed": elapsed, "started_at": started, "error_code": turn.get("error_code"), "error_label": reason(turn.get("error_code")), "error_message": turn.get("error_message")}


def live(turn: dict[str, Any], alive: Callable[[Any], bool] | None = None) -> bool:
    """Whether a turn is waiting or at work in a process that still exists."""
    if turn.get("status") not in ("queued", "running"):
        return False
    # Waiting with no process noted yet is between being made and being started.
    return alive is None or not turn.get("pid") or bool(alive(turn.get("pid")))


def _live(turn: dict[str, Any], alive: Callable[[Any], bool] | None) -> bool:
    return live(turn, alive)


# ---------------------------------------------------------------- the bot list

def _standing(
    role: str, bot_id: str, links: list[dict[str, Any]], open_items: set[Any], ruled: set[Any], purpose: str,
) -> tuple[str, str]:
    """What a bot that is not at work is doing: waiting for a ruling, done with its own, or nothing.

    Only an item still open counts. A judge whose turn ended with its verdict
    in is done with its ruling even while its link waits for the push to be
    settled; a locator that handed in its report waits until the judge rules.
    """
    # A judge's link stays at work until the push is settled, long after its turn ended.
    handed_in = [link for link in links if link.get("bot_id") == bot_id and link.get("state") in (("done", "running") if role == "judge" else ("done",))]
    latest = max(handed_in, key=lambda link: str(link.get("finished_at") or link.get("dispatch_at") or ""), default=None)
    number = (latest or {}).get("item_number")
    if latest is None or number not in open_items:
        return "idle", purpose
    if role == "judge":
        return "ruled", "已裁定"
    if role == "locator" and number not in ruled:
        return "waiting", "等裁定"
    return "idle", purpose


def sidebar(
    bots: list[dict[str, Any]], chat_rows: list[dict[str, Any]], turn_rows: list[dict[str, Any]],
    ask_rows: list[dict[str, Any]], now: Any = None, alive: Callable[[Any], bool] | None = None,
    link_rows: list[dict[str, Any]] | None = None, item_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """One row per bot: its status mark and the one line under its name.

    No bot is ever shown as waiting for a person. A bot is at work, waiting
    for the judge to rule on an item it reported on, done with its own
    ruling, idle, or left over from a round that did not finish.
    """
    live = [turn for turn in turn_rows if _live(turn, alive)]
    finished = sorted((turn for turn in turn_rows if turn.get("status") in ("done", "failed", "interrupted")), key=lambda turn: str(turn.get("ended_at") or ""))
    links = list(link_rows or [])
    open_items = {row.get("number") for row in (item_rows or []) if str(row.get("status")) not in ("done", "canceled")}
    ruled = {link.get("item_number") for link in links if link.get("role") == "judge" and link.get("state") == "done"}
    rows: list[dict[str, Any]] = []
    for bot in bots:
        bot_id = bot["id"]
        mine = [turn for turn in live if turn.get("bot_id") == bot_id]
        my_chats = [row for row in chat_rows if row.get("bot_id") == bot_id]
        unread = sum(int(row.get("unread") or 0) for row in my_chats)
        open_asks = [row for row in ask_rows if row.get("bot_id") == bot_id and row.get("status") == "open"]
        place = None
        if mine:
            latest = max(mine, key=lambda turn: str(turn.get("created_at") or ""))
            place = f"#{latest['item_number']}" if latest.get("item_number") else None
            status, line = "working", "正在回复"
        else:
            last = next((turn for turn in reversed(finished) if turn.get("bot_id") == bot_id), None)
            if last is not None and last.get("status") != "done":
                status, line = "failed", "上一轮没有完成"
            else:
                status, line = _standing(str(bot.get("role") or ""), bot_id, links, open_items, ruled, str(bot.get("purpose") or ""))
        rows.append({
            "id": bot_id, "name": bot["name"], "purpose": bot.get("purpose") or "", "role": bot.get("role") or "",
            # Which kinds of item it takes, when it was said to take only some.
            "types": [str(kind) for kind in bot.get("types") or []],
            "model": bot.get("model") or "", "provider": bot.get("provider") or "", "color": bot.get("color") or "",
            "avatar": bot.get("avatar") or "", "chat_id": f"home-{bot_id}",
            "status": status, "line": line, "place": place, "needs_you": len(open_asks), "unread": unread,
        })
    return rows


# ---------------------------------------------------------------- items

def outlet_way(item: dict[str, Any], node_id: str) -> str:
    """Which way out a node of the item's flow is: what it is called there, or "" for anything else."""
    context = item.get("context")
    flow = context.get("flow") if isinstance(context, dict) else None
    return str((flow.get("outlets") or {}).get(node_id) or "") if isinstance(flow, dict) else ""


def _node_label(item: dict[str, Any], link: dict[str, Any], names: dict[str, str]) -> str:
    """What one link is called on the page: a bot by its name, a way out by what it does."""
    if link.get("role") == "outlet":
        return OUTLET_NAME.get(outlet_way(item, str(link.get("bot_id"))), str(link.get("bot_id")))
    return str(names.get(str(link.get("bot_id")), link.get("bot_id")))


def stage(item: dict[str, Any], item_links: list[dict[str, Any]], open_asks: list[dict[str, Any]], names: dict[str, str]) -> str:
    """Where the item stands, in one sentence for the list."""
    status = item.get("status")
    if status == "planned":
        return "等采集派发"
    if status == "working":
        running = [_node_label(item, link, names) for link in item_links if link.get("state") == "running"]
        roles = {link.get("role") for link in item_links if link.get("state") == "running"}
        word = "正在改代码" if "fixer" in roles else "正在裁定" if "judge" in roles else "正在送达" if "outlet" in roles else "正在查"
        return "、".join(running) + " " + word if running else "正在处理"
    if status == "waiting":
        return str(item.get("wait_event") or "等待中")
    if status == "needs_you":
        if open_asks:
            return str(open_asks[0].get("question") or "")
        return str(item.get("wait_event") or "需要你看一下")
    return str(item.get("close_note") or STATUS_LABEL.get(str(status), ""))


def item_rows(
    item_list: list[dict[str, Any]], link_rows: list[dict[str, Any]], ask_rows: list[dict[str, Any]],
    turn_rows: list[dict[str, Any]], bots: list[dict[str, Any]], now: Any = None, alive: Callable[[Any], bool] | None = None,
    closers: Mapping[int, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    names = {bot["id"]: bot["name"] for bot in bots}
    live = [turn for turn in turn_rows if _live(turn, alive) and turn.get("item_number")]
    rows: list[dict[str, Any]] = []
    for item in item_list:
        number = item.get("number")
        item_links = [link for link in link_rows if link.get("item_number") == number]
        open_asks = [row for row in ask_rows if row.get("item_number") == number and row.get("status") == "open"]
        running = {turn.get("bot_id") for turn in live if turn.get("item_number") == number}
        progress = []
        for link in item_links:
            state = link.get("state") or "queued"
            if state in ("done", "failed") and link.get("bot_id") in running:
                # Asked something, got its answer, and is at work again.
                state = "running"
            progress.append({
                "bot": link["bot_id"], "name": names.get(link["bot_id"], link["bot_id"]), "role": link.get("role"),
                "state": state, "label": LINK_LABEL.get(state, state),
                "reason": reason(link.get("error_code")) if state == "failed" else "",
            })
        context = item.get("context") or {}
        rows.append({
            "number": number, "title": item.get("title") or "", "status": item.get("status"), "status_label": STATUS_LABEL.get(str(item.get("status")), ""),
            "group": group_of(str(item.get("status"))), "owner_bot_id": item.get("owner_bot_id"),
            "owner_name": names.get(str(item.get("owner_bot_id")), str(item.get("owner_bot_id"))),
            "task_type": item.get("task_type") or "", "reporter": context.get("reporter") or "", "group_name": context.get("group") or "",
            "created_at": item.get("created_at"), "created_clock": clock(item.get("created_at"), now), "updated_at": item.get("updated_at"),
            "stage": stage(item, item_links, open_asks, names), "progress": progress,
            "ask": {"id": open_asks[0]["id"], "kind": open_asks[0].get("kind"), "bot": open_asks[0].get("bot_id")} if open_asks else None,
            # Closed by the owner's own hand, as against closed by the flow with something to show for it.
            "by_hand": bool(group_of(str(item.get("status"))) == CLOSED_GROUP and ((closers or {}).get(int(number or 0)) or {}).get("kind") == "owner"),
        })
    # What the owner closed by hand sinks below what the flow closed; everything else keeps the order it came in.
    rows.sort(key=lambda row: 1 if row["by_hand"] else 0)
    return rows


def groups(rows: list[dict[str, Any]], include_closed: bool = False) -> list[dict[str, Any]]:
    """Items in the order the list shows them: what needs the owner first, closed ones last and folded."""
    result = []
    for key in GROUP_ORDER:
        if key == CLOSED_GROUP and not include_closed:
            continue
        found = [row for row in rows if row["group"] == key]
        if found or key != CLOSED_GROUP:
            result.append({"key": key, "label": GROUP_LABEL[key], "items": found, "folded": key == CLOSED_GROUP})
    return result


# ---------------------------------------------------------------- the chat

def transcript(
    rows: list[dict[str, Any]], turn_rows: list[dict[str, Any]], ask_rows: list[dict[str, Any]],
    now: Any = None, alive: Callable[[Any], bool] | None = None,
) -> list[dict[str, Any]]:
    """A chat from its rows: messages as they came, each turn as one line with its tool calls folded under it."""
    turns = {turn["id"]: turn for turn in turn_rows}
    asks = {ask["id"]: ask for ask in ask_rows}
    blocks: list[dict[str, Any]] = []
    open_turns: dict[str, dict[str, Any]] = {}
    for row in rows:
        kind, body = row.get("kind"), row.get("body") or {}
        if kind == "turn":
            found = turns.get(str(body.get("turn") or ""))
            if found is None:
                continue
            block = {"type": "turn", "id": found["id"], "role": found.get("role"), "steps": [], "error_message": found.get("error_message"), **turn_status(found, now, alive)}
            open_turns[found["id"]] = block
            blocks.append(block)
        elif kind == "tool_call":
            step = {
                "name": str(body.get("name") or ""), "label": str(body.get("label") or body.get("name") or ""), "state": str(body.get("state") or "completed"),
                "ms": body.get("ms"), "detail": str(body.get("detail") or ""), "images": list(body.get("images") or []), "at": row.get("at"),
            }
            owner = open_turns.get(str(row.get("turn_id") or ""))
            if owner is None:
                owner = {"type": "turn", "id": row.get("turn_id"), "status": "done", "label": "已工作", "steps": []}
                open_turns[str(row.get("turn_id") or "")] = owner
                blocks.append(owner)
            owner["steps"].append(step)
        elif kind == "message":
            blocks.append({
                "type": "message", "id": row.get("id"), "role": row.get("role"), "text": str(body.get("text") or ""),
                "attachments": list(body.get("attachments") or []), "from": body.get("from"), "item": body.get("item"),
                "at": row.get("at"), "clock": clock(row.get("at"), now),
            })
        elif kind == "card":
            card = dict(body)
            card["type"] = "card"
            if card.get("card") == "ask":
                found = asks.get(str(card.get("ask") or ""))
                card["ask_state"] = found.get("status") if found else "superseded"
                if found:
                    card["question"] = found.get("question")
                    card["options"] = list(found.get("options") or [])
                    card["recommended"] = found.get("recommended")
                    card["answer"] = found.get("answer")
            blocks.append(card)
    # A turn that has already used a tool is no longer only thinking, whatever its row last counted.
    for block in blocks:
        if block["type"] == "turn" and block["status"] == "running" and block["steps"] and block["label"] == "思考中":
            block["label"] = "处理中…"
    return blocks


# ---------------------------------------------------------------- one item

def said(who: str, words: str) -> str:
    """A name written in Latin letters is set off from Chinese with a space; a Chinese one reads as one phrase."""
    return f"{who} {words}" if who and who[-1].isascii() and who[-1].isalnum() else who + words


def event_line(event: dict[str, Any], names: dict[str, str]) -> str:
    who = actor_label(event.get("actor"), names)
    kind, data = event.get("kind"), event.get("data") or {}
    if kind == "made":
        return said(who, "建了这件事")
    if kind == "status":
        line = f"{who}：{STATUS_LABEL.get(str(data.get('from')), data.get('from'))} → {STATUS_LABEL.get(str(data.get('to')), data.get('to'))}"
        return line + (f"（{data['note']}）" if data.get("note") else "")
    if kind == "handoff":
        return said(who, f"把它交给了 {names.get(str(data.get('to')), data.get('to'))}")
    if kind == "answer":
        return said(who, f"把答复交给了 {names.get(str(data.get('to')), data.get('to'))}")
    if kind == "report":
        return said(who, "交了报告")
    if kind == "verdict":
        return said(who, f"裁定：{data.get('summary') or '已裁定'}")
    if kind == "fix":
        return said(who, f"交了修复：{str(data.get('summary') or '')[:80]}")
    if kind == "work":
        return f"没有做修复：{data.get('note')}" if data.get("status") == "skipped" else f"为修复建好了工作副本（{data.get('repo')}）"
    if kind == "outlet":
        name = OUTLET_NAME.get(str(data.get("way")), "出口")
        if data.get("status") == "failed":
            return f"{name}没走通：{data.get('note')}"
        return f"{name}：{data.get('note') or '已完成'}" if data.get("status") == "done" else f"{name}没有参与"
    if kind == "compose":
        return said(who, "写好了两段稿子")
    if kind == "push":
        if data.get("status") == "flow":
            return said(who, "把这件事交给了下游")
        if data.get("status") == "ask":
            return said(who, "等主人确认推送")
        if data.get("status") == "blocked":
            return said(who, "稿子没过校验，没有推送")
        return said(who, f"{'推送了' if data.get('status') == 'sent' else '没有推送'}{PUSH_LABEL.get(str(data.get('target')), '')}")
    if kind == "commented":
        return str(data.get("text") or "")
    return f"{who}：{kind}"


def item_detail(
    item: dict[str, Any], event_rows: list[dict[str, Any]], link_rows: list[dict[str, Any]], ask_rows: list[dict[str, Any]],
    push_rows: list[dict[str, Any]], bots: list[dict[str, Any]], now: Any = None,
) -> dict[str, Any]:
    names = {bot["id"]: bot["name"] for bot in bots}
    number = item.get("number")
    mine = [link for link in link_rows if link.get("item_number") == number]
    open_asks = [row for row in ask_rows if row.get("item_number") == number and row.get("status") == "open"]
    context = item.get("context") or {}
    verdicts = [event.get("data") or {} for event in event_rows if event.get("kind") == "verdict"]
    drafts = dict(context.get("drafts") or {})
    reports = [
        {
            "bot": link["bot_id"], "name": names.get(link["bot_id"], link["bot_id"]), "state": link.get("state"), "label": LINK_LABEL.get(str(link.get("state")), ""),
            "report": link.get("report") or {}, "chat_id": link.get("chat_id"),
            "reason": reason(link.get("error_code")) if link.get("state") == "failed" else "",
        }
        for link in mine if link.get("role") == "locator"
    ]
    # With judges one below another on the item's flow, the one at the bottom is the one whose word is shown.
    flow = context.get("flow") if isinstance(context.get("flow"), dict) else {}
    order = [str(bot_id) for bot_id in (flow.get("nodes") or [])]
    judges = sorted(
        (link for link in mine if link.get("role") == "judge"),
        key=lambda link: order.index(link["bot_id"]) if link["bot_id"] in order else -1,
    )
    judge = judges[-1] if judges else None
    return {
        "number": number, "uid": item.get("uid"), "title": item.get("title") or "", "description": item.get("description") or "",
        "done_means": item.get("done_means") or "", "status": item.get("status"), "status_label": STATUS_LABEL.get(str(item.get("status")), ""),
        "group": group_of(str(item.get("status"))), "version": item.get("version"), "task_type": item.get("task_type") or "",
        "owner_bot_id": item.get("owner_bot_id"), "owner_name": names.get(str(item.get("owner_bot_id")), ""), "source_chat_id": item.get("source_chat_id"),
        "reporter": context.get("reporter") or "", "group_name": context.get("group") or "", "happened_at": context.get("happened_at") or "",
        "seen": context.get("seen") or "", "screenshots": list(context.get("screenshots") or []), "files": list(context.get("files") or []),
        # Where the working copy is on this machine is not the page's to know: the copy is named by its repository alone.
        "context": {**context, "work": {key: value for key, value in context["work"].items() if key in ("repo", "branch", "commit")}} if isinstance(context.get("work"), dict) else context,
        "close_note": item.get("close_note") or "", "wait_event": item.get("wait_event") or "",
        "created_at": item.get("created_at"), "created_clock": clock(item.get("created_at"), now), "updated_at": item.get("updated_at"),
        "reports": reports, "judge": (
            {"bot": judge["bot_id"], "name": names.get(judge["bot_id"], judge["bot_id"]), "state": judge.get("state"), "label": LINK_LABEL.get(str(judge.get("state")), ""),
             "chat_id": judge.get("chat_id"), "reason": reason(judge.get("error_code")) if judge.get("state") == "failed" else ""}
            if judge else None
        ),
        "verdict": verdicts[-1] if verdicts else None,
        "task_label": TASK_LABEL.get(str(item.get("task_type") or ""), "排障"),
        # The fix as it was handed in and how far the fixer got; the copy it was written in is named by its repository only.
        "fix": dict(context.get("fix") or {}), "work": {
        key: value for key, value in (context.get("work") or {}).items() if key in ("repo", "branch", "commit")
        },
        "fixer": next(({
            "bot": link["bot_id"], "name": names.get(link["bot_id"], link["bot_id"]), "state": link.get("state"), "label": LINK_LABEL.get(str(link.get("state")), ""),
            "note": str((link.get("report") or {}).get("note") or ""), "reason": reason(link.get("error_code")) if link.get("state") == "failed" else "",
        } for link in mine if link.get("role") == "fixer"), None),
        # The ways out, in the order the item's flow reaches them, and how each ended.
        "outlets": [
            {
                "id": link["bot_id"], "way": outlet_way(item, str(link["bot_id"])), "name": OUTLET_NAME.get(outlet_way(item, str(link["bot_id"])), str(link["bot_id"])),
                "state": link.get("state"), "label": "待确认" if link.get("state") == "running" else ("已完成" if link.get("state") == "done" else LINK_LABEL.get(str(link.get("state")), "")),
                "result": dict(link.get("report") or {}), "chat_id": link.get("chat_id"),
            }
            for link in sorted((link for link in mine if link.get("role") == "outlet"), key=lambda link: order.index(link["bot_id"]) if link["bot_id"] in order else -1)
        ],
        # Once anything has left the flow, what kind of matter it was can no longer be changed.
        "delivered": any(push.get("status") == "sent" for push in push_rows) or any(link.get("role") == "outlet" and link.get("state") == "done" for link in mine),
        "drafts": {"feedback": str(drafts.get("feedback") or ""), "report": str(drafts.get("report") or ""), "errors": list(drafts.get("errors") or [])},
        "pushes": push_rows, "asks": open_asks,
        "comments": [
            {"text": str((event.get("data") or {}).get("text") or ""), "who": actor_label(event.get("actor"), names), "clock": clock(event.get("at"), now)}
            for event in event_rows if event.get("kind") == "commented"
        ],
        "timeline": [
            dict(event, who=actor_label(event.get("actor"), names), line=event_line(event, names), clock=clock(event.get("at"), now))
            for event in event_rows if event.get("kind") != "commented"
        ],
        "chats": {link["bot_id"]: link.get("chat_id") for link in mine},
    }


# ---------------------------------------------------------------- a bot's home page

def home(bot_id: str, rows: list[dict[str, Any]], automation_rows: list[dict[str, Any]] | None = None, now: Any = None) -> dict[str, Any]:
    """The activity of one bot: only the items it made or has a hand in."""
    involved = [row for row in rows if row.get("owner_bot_id") == bot_id or any(step.get("bot") == bot_id for step in row.get("progress") or [])]
    open_rows = [row for row in involved if row["group"] != CLOSED_GROUP]
    closed = [row for row in involved if row["group"] == CLOSED_GROUP][:8]
    sections = []
    for key in GROUP_ORDER:
        found = closed if key == CLOSED_GROUP else [row for row in open_rows if row["group"] == key]
        if found or key != CLOSED_GROUP:
            sections.append({"key": key, "label": "已完成" if key == CLOSED_GROUP else GROUP_LABEL[key], "items": found, "folded": key == CLOSED_GROUP})
    needs = sum(1 for row in open_rows if row["group"] == "needs_you")
    working = sum(1 for row in open_rows if row["group"] == "working")
    headline = f"{needs} 个需要你" if needs else (f"{working} 个工作中" if working else "空闲")
    return {"sections": sections, "needs_you": needs, "working": working, "headline": headline, "automations": automations_view(automation_rows or [], now)}


def automations_view(rows: list[dict[str, Any]], now: Any = None) -> list[dict[str, Any]]:
    result = []
    for row in rows:
        enabled = bool(row.get("enabled"))
        result.append({
            "id": row.get("id"), "bot_id": row.get("bot_id"), "label": row.get("label") or "", "every_minutes": row.get("every_minutes"),
            "active_from": row.get("active_from") or "", "active_to": row.get("active_to") or "", "prompt": row.get("prompt") or "",
            "enabled": enabled, "last_run_clock": clock(row.get("last_run_at"), now), "last_result": row.get("last_result") or "",
            "next_clock": clock(row.get("next_run_at"), now) if enabled and row.get("next_run_at") else "",
        })
    return result


# ---------------------------------------------------------------- what a bot said to the other bots

def dialogue(
    bot_id: str, bots: list[dict[str, Any]], item_list: list[dict[str, Any]], link_rows: list[dict[str, Any]],
    journals: dict[str, list[dict[str, Any]]], turn_rows: list[dict[str, Any]], ask_rows: list[dict[str, Any]],
    now: Any = None, alive: Callable[[Any], bool] | None = None, limit: int = 12,
) -> list[dict[str, Any]]:
    """What one bot said to the other bots, one thread per item, newest first.

    Only words that passed between bots are kept. What a person wrote, and the
    cards the page draws for a person, are left out: the team runs by itself.
    A question a bot put to its owner is kept as a notice, not as a reply.
    """
    items = {item.get("number"): item for item in item_list}
    turns_by_chat: dict[str, list[dict[str, Any]]] = {}
    for turn in turn_rows:
        turns_by_chat.setdefault(str(turn.get("chat_id") or ""), []).append(turn)
    asks_by_chat: dict[str, list[dict[str, Any]]] = {}
    for ask in ask_rows:
        asks_by_chat.setdefault(str(ask.get("chat_id") or ""), []).append(ask)

    def said(chat_id: str, speaker: str) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        for block in transcript(journals.get(chat_id) or [], turns_by_chat.get(chat_id, []), asks_by_chat.get(chat_id, []), now, alive):
            if block["type"] == "message":
                if block.get("role") == "owner":
                    continue
                who = block.get("from") if block.get("role") == "request" else speaker
                blocks.append(dict(block, who=str(who or "flow")))
            elif block["type"] == "turn":
                blocks.append(dict(block, who=speaker))
            elif block["type"] == "card" and block.get("card") == "ask" and block.get("question"):
                blocks.append({"type": "ask", "who": speaker, "ask": block.get("ask"), "ask_state": block.get("ask_state"), "question": block.get("question")})
        return blocks

    def thread(number: Any, link: dict[str, Any] | None, blocks: list[dict[str, Any]]) -> dict[str, Any]:
        item = items.get(number) or {}
        status = str(item.get("status") or "")
        state = str((link or {}).get("state") or status)
        # The thread is as recent as the last word in it, not as the item's own last change.
        stamps = [str(block.get("at") or "") for block in blocks if block["type"] == "message"]
        stamps += [str(block.get("started_at") or "") for block in blocks if block["type"] == "turn"]
        last = max(stamps) if stamps else ""
        return {
            "last_at": last or str(item.get("updated_at") or item.get("created_at") or ""),
            "item": number, "title": item.get("title") or "", "status": status,
            "status_label": STATUS_LABEL.get(status, ""), "group": group_of(status),
            "state": state, "label": LINK_LABEL.get(state, STATUS_LABEL.get(status, "")),
            "reason": reason((link or {}).get("error_code")) if state == "failed" else "",
            "at": item.get("updated_at") or item.get("created_at") or "", "blocks": blocks,
        }

    role = next((str(bot.get("role") or "") for bot in bots if bot.get("id") == bot_id), "")
    threads: list[dict[str, Any]] = []
    if role == "intake":
        # What the intake bot said lives in the chats of the bots it handed the work to.
        numbers: list[Any] = []
        for link in link_rows:
            if link.get("item_number") not in numbers:
                numbers.append(link.get("item_number"))
        for number in numbers:
            mine = [link for link in link_rows if link.get("item_number") == number]
            mine.sort(key=lambda link: 0 if link.get("role") == "locator" else 1)
            blocks: list[dict[str, Any]] = []
            for link in mine:
                blocks += said(str(link.get("chat_id") or ""), str(link.get("bot_id") or ""))
            threads.append(thread(number, None, blocks))
    else:
        for link in link_rows:
            if link.get("bot_id") != bot_id:
                continue
            threads.append(thread(link.get("item_number"), link, said(str(link.get("chat_id") or ""), bot_id)))
    threads.sort(key=lambda row: str(row["last_at"]), reverse=True)
    return threads[:limit]