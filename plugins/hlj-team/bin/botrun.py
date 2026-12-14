#!/usr/bin/env python3
"""One turn of one bot, in a process of its own.

The turn is claimed from the store, the bot is given its soul, its part and
the chat so far, and then it works: one model call at a time, every tool call
written into the chat as it happens. What ends the turn is the bot handing in
its work (a report, a verdict, a question), the owner stopping it, the step
limit, or the clock. Whatever ends it, the item is never left waiting for a
turn that will not come.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Mapping

PLUGIN_DIR = Path(__file__).resolve().parents[1]
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

import botflow  # noqa: E402
import botmodel  # noqa: E402
import botstore  # noqa: E402
import bottools  # noqa: E402
import bothost  # noqa: E402

# How much of a chat the model is shown: the newest rows, each cut, so a long
# item does not push its own question out of the window.
HISTORY_ROWS = 60
MAX_MESSAGE_CHARS = 4000

RULES: dict[str, str] = {
    "intake": (
        "你在自己的聊天里和主人说话。你现在读不到无影云窗口，也读不到反馈群：主人会把群里的消息贴给你。"
        "把同一件事合成一个事项，用 make_item 建一次；建完在聊天里说清楚建了几件、派给了谁。"
        "不要自己下结论说问题出在哪，那是定位员的事；没给或看不清的信息写「待核」，不要猜。"
    ),
    "locator": (
        "你在一个事项的聊天里，事项的标题和经过在下面。"
        "先查日志、查数仓、读代码，再下结论；查完必须用 submit_report 交报告，缺关键信息就用 ask_owner 问主人，不要猜。"
        "报告里的订单号、traceId、代码位置只能来自你查到的内容。"
    ),
    "judge": (
        "你在一个事项的聊天里，三份定位报告在下面。逐条对照它们的证据，一致的采信，不一致的看谁的对得上。"
        "裁定后必须用 submit_verdict 交出裁定和两段稿子：给同事的摘要不写内部标识和操作步骤，给研发的报告写清结论、位置和证据。"
        "三份都不足，或分歧大到判不了，就在 decision 里写「证据不足」，不要编。"
    ),
    "talk": (
        "你在自己的聊天里和主人说话。可以查日志、查数仓、读代码来回答；不确定就说不确定，不要编。"
    ),
}


def _history(db: Any, chat_id: str) -> list[dict[str, Any]]:
    """The chat so far, as the model sees it: what was said, not the tool rows between."""
    rows = botstore.journal(db, chat_id, limit=400)[-HISTORY_ROWS:]
    messages: list[dict[str, Any]] = []
    for row in rows:
        if row.get("kind") != "message":
            continue
        body = row.get("body") or {}
        text = str(body.get("text") or "").strip()
        files = body.get("attachments") or []
        if isinstance(files, list) and files:
            names = "、".join(Path(str((entry or {}).get("path") if isinstance(entry, dict) else entry)).name for entry in files)
            text = f"{text}（附了 {len(files)} 张图：{names}）".strip()
        if not text:
            continue
        text = text[:MAX_MESSAGE_CHARS]
        if row.get("role") == "bot":
            messages.append({"role": "assistant", "content": text})
        elif row.get("role") == "request":
            who = str(body.get("from") or "").strip()
            messages.append({"role": "user", "content": f"【{who} 派来】{text}" if who else text})
        else:
            messages.append({"role": "user", "content": text})
    return messages


def _item_block(item: Mapping[str, Any]) -> str:
    context = item.get("context") or {}
    lines = [f"## 事项 #{item['number']}：{item['title']}", f"状态：{item['status']}"]
    if context.get("asker"):
        lines.append(f"提问的同事：{context['asker']}")
    if item.get("description"):
        lines.append(f"经过：\n{item['description']}")
    if item.get("done_means"):
        lines.append(f"做到什么算查完：{item['done_means']}")
    return "\n".join(lines)


def _reports_block(db: Any, number: int, team: Mapping[str, Mapping[str, Any]]) -> str:
    parts = []
    for row in botstore.links(db, number=number):
        if row["role"] != "locator":
            continue
        name = str((team.get(row["bot_id"]) or {}).get("name") or row["bot_id"])
        parts.append(f"### {name} 的报告\n" + json.dumps(row.get("report") or {}, ensure_ascii=False, indent=2))
    return "\n\n".join(parts)


def build_messages(config: Mapping[str, Any], bot: Mapping[str, Any], role: str, chat_id: str,
                   item: Mapping[str, Any] | None, team: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What this turn starts from: who the bot is, what it is to do, and the chat so far."""
    system = f"{bot.get('soul') or ''}\n\n## 这一轮你做什么\n{RULES.get(role, RULES['talk'])}"
    if item:
        system += "\n\n" + _item_block(item)
        if role == "judge":
            system += "\n\n## 三份定位报告\n" + _reports_block(config["bots_db"], int(item["number"]), team)
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    messages.extend(_history(config["bots_db"], chat_id))
    if len(messages) == 1:
        # A turn nobody wrote a word for (a schedule, a retry) still needs something to answer.
        messages.append({"role": "user", "content": "请开始。"})
    return messages


def _say(db: Any, chat_id: str, turn_id: str, text: str) -> None:
    botstore.append(db, chat_id, "message", "bot", {"text": str(text or "")[:MAX_MESSAGE_CHARS]}, turn_id)


def _last_words(config: Mapping[str, Any], bot: Mapping[str, Any], messages: list[dict[str, Any]],
                toolbox: bottools.Toolbox, turn: Mapping[str, Any], deadline: float) -> None:
    """After the work is handed in the bot says what it did, in its own words; without tools, so nothing else happens."""
    text, remaining = "", deadline - time.monotonic()
    if remaining > 5:
        try:
            answer = botmodel.complete(config, bot, messages, None, timeout=int(min(remaining, 60)))
            text = str(answer.get("content") or "").strip()
        except botmodel.ModelError:
            text = ""
    _say(config["bots_db"], turn["chat_id"], turn["id"], text or toolbox.outcome or "（已交出结果。）")


def _after(config: Mapping[str, Any], turn: Mapping[str, Any], handed_in: bool, code: str = "") -> None:
    """The item is moved on, or told why it cannot move. A bot that asked a question is waiting, not failed."""
    db = config["bots_db"]
    number, role = turn.get("item_number"), str(turn.get("role") or "")
    if number is None or role not in ("locator", "judge"):
        return
    if not handed_in:
        row = next((r for r in botstore.links(db, number=number, bot_id=turn["bot_id"]) if r["role"] == role), None)
        if row is not None and row["state"] not in botstore.FINISHED_LINKS:
            botstore.set_link(
                db, number, turn["bot_id"], role, turn["chat_id"], "failed",
                error_code=code or ("BOT_NO_REPORT" if role == "locator" else "BOT_NO_VERDICT"),
            )
    botflow.converge(config, number)


def run_turn(config: Mapping[str, Any], turn: Mapping[str, Any]) -> None:
    """One turn from its first model call to its last word."""
    db = config["bots_db"]
    team = {bot["id"]: bot for bot in bothost.bots(config)}
    bot = team.get(turn["bot_id"])
    if bot is None:
        raise botmodel.ModelError("BOT_UNKNOWN", "没有这个 bot。")
    chat_id, role = turn["chat_id"], str(turn.get("role") or "talk")
    number = turn.get("item_number")
    item = botstore.item(db, number) if number is not None else None
    toolbox = bottools.Toolbox(config, bot, chat_id, role, item=item, turn_id=turn["id"])
    messages = build_messages(config, bot, role, chat_id, item, team)
    deadline = time.monotonic() + float(config.get("bot_timeout") or 180)
    max_steps = int(config.get("bot_max_steps") or 40)
    steps = 0
    while True:
        if botstore.stop_requested(db, turn["id"]):
            botstore.finish_turn(db, turn["id"], "interrupted", error_code="BOT_STOPPED", error_message="被你停止")
            _after(config, turn, handed_in=False, code="BOT_STOPPED")
            return
        if steps >= max_steps:
            _say(db, chat_id, turn["id"], "这一步数用完了，先到这里。")
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise botmodel.ModelError("BOT_TIMEOUT", "这一轮超时了。")
        answer = botmodel.complete(config, bot, messages, toolbox.specs(), timeout=int(min(remaining, 120)))
        messages.append(answer)
        calls = answer.get("tool_calls") or []
        if not calls:
            _say(db, chat_id, turn["id"], str(answer.get("content") or "").strip() or toolbox.outcome or "（这一轮没有说出什么。）")
            break
        for call in calls:
            name = str((call.get("function") or {}).get("name") or "")
            args = botmodel.arguments(call)
            steps += 1
            botstore.count_step(db, turn["id"])
            entry = botstore.append(db, chat_id, "tool_call", None, {
                "name": name, "label": bottools.step_label(name, args), "state": "running",
            }, turn["id"])
            started = time.monotonic()
            result = toolbox.call(name, args)
            botstore.merge_entry(db, entry["id"], {
                "state": "completed" if result.get("ok") else "failed",
                "ms": int((time.monotonic() - started) * 1000),
                "detail": str(result.get("detail") or result.get("error") or "")[:600],
            })
            messages.append(botmodel.tool_message(call, result))
            if toolbox.finished or steps >= max_steps:
                break
        if toolbox.finished:
            _last_words(config, bot, messages, toolbox, turn, deadline)
            break
    botstore.finish_turn(db, turn["id"], "done")
    _after(config, turn, handed_in=toolbox.finished)


def fail(config: Mapping[str, Any], turn: Mapping[str, Any], code: str, message: str) -> None:
    """A turn that could not finish: the reason is a code, and the item is told it needs its owner."""
    db = config["bots_db"]
    try:
        botstore.finish_turn(db, turn["id"], "failed", error_code=code, error_message=str(message)[:300])
        number, role = turn.get("item_number"), str(turn.get("role") or "")
        if number is not None and role in ("locator", "judge"):
            botstore.set_link(db, number, turn["bot_id"], role, turn["chat_id"], "failed", error_code=code)
            botflow.converge(config, number)
    except Exception:
        # The store is the only way to say what happened; nothing more can be done from here.
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="跑一个 bot 的一个回合")
    parser.add_argument("--turn", required=True)
    parser.add_argument("--home", required=True)
    args = parser.parse_args(argv)
    config = bothost.bot_config(args.home)
    turn = botstore.claim_turn(config["bots_db"], args.turn, os.getpid())
    if turn is None:
        # Stopped before it started, or ended already: there is nothing for this process to do.
        return 0
    print(f"turn {turn['id'][:8]} {turn['bot_id']} {turn['role']} start", flush=True)
    try:
        run_turn(config, turn)
        print(f"turn {turn['id'][:8]} done", flush=True)
    except botmodel.ModelError as exc:
        fail(config, turn, exc.code, exc.message)
        print(f"turn {turn['id'][:8]} failed {exc.code}", flush=True)
    except Exception as exc:
        fail(config, turn, "BOT_CRASHED", f"回合中途出错：{type(exc).__name__}")
        print(f"turn {turn['id'][:8]} crashed {type(exc).__name__}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
