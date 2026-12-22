#!/usr/bin/env python3
"""One turn of one bot, in a process of its own.

The turn is claimed from the store, the bot is given its soul, its part and
the chat so far, and then it works: one model call at a time, every tool call
written into the chat as it happens. What ends the turn is the bot handing in
its work (a report, a verdict, a question), the owner stopping it, or its
budget running out. A budget that runs out does not cut the bot off: it is
given one last call with nothing but the tool that hands the work in, so what
it has found is written down instead of thrown away. Whatever ends it, the
item is never left waiting for a turn that will not come.
"""

from __future__ import annotations

import argparse
import base64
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
import botview  # noqa: E402
import launcher  # noqa: E402
from bots import catalog  # noqa: E402

# How much of a chat the model is shown: the newest rows, each cut, so a long
# item does not push its own question out of the window.
HISTORY_ROWS = 60
MAX_MESSAGE_CHARS = 4000
# A screenshot travels to the model as a picture it can read. It is sent again
# with every call of the turn, so one that is too large to repeat is left out
# and named instead.
MAX_INLINE_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp",
}
IMAGE_NOTE = "这是这件事的截图。先把图里的页面、报错文案、时间、单号读出来，再去查日志、数仓和代码；图里没有的不要猜。"

RULES: dict[str, str] = {
    "intake": (
        "你在自己的聊天里和主人说话。采集时你可以用 capture_screen 自己去看无影云或企业微信的窗口并截图，"
        "也可以用 run_command 跑其它命令拿回文字结果；主人贴给你的群消息照样能用。"
        "只在需要看屏幕或点窗口时用 capture_screen，其余用 run_command。"
        "看屏幕时不得点开会话、不得输入、不得发送任何消息，除非主人在这一轮明确要求。"
        "把同一件事合成一个事项，用 make_item 建一次；建完在聊天里说清楚建了几件、派给了谁。"
        "不要自己下结论说问题出在哪，那是定位员的事；没给或看不清的信息写「待核」，不要猜。"
    ),
    "locator": (
        "你在一个事项的聊天里，事项的标题和经过在下面。"
        "先查日志、查数仓、读代码，再下结论；查完必须用 submit_report 交报告，缺关键信息就用 ask_owner 问主人，不要猜。"
        "上面有上游交来的报告时，先读它们，再接着查，并在报告里说明你和上游哪里不一样。"
        "事项写了发生时间时，查日志用 from 和 to 指到那段时间（相隔不超过 7 天），不要只看最近半小时。"
        "报告里的订单号、traceId、代码位置只能来自你查到的内容。"
        "派活时会告诉你此刻哪些数据源能用：用不了的不去查，也不写成「查不到记录」，写进报告的 unavailable，缺口 kind 写「工具不可用」。"
    ),
    "judge": (
        "你在一个事项的聊天里，上游交来的报告在下面。逐条对照它们的证据，一致的采信，不一致的看谁的对得上。"
        "裁定后必须用 submit_verdict 交出裁定和稿子。事项写了类型：排障，给研发的报告写清根因、位置和证据，问题在代码里就填 repo；"
        "使用咨询，给同事看的摘要就是答案，不写内部标识和操作步骤；需求，把规格说明写进 spec，必须写。"
        "都不足，或分歧大到判不了，就在 decision 里写「证据不足」，不要编。上面没有报告时，就事项本身查证再裁定。"
        "上游报告的 unavailable 是我们自己的数据源用不了：缺口全是这一类时 tool_blocked 填 true，不向群里要资料。"
    ),
    "fixer": (
        "你在一个事项的聊天里，上游的裁定在下面；改的是哪个仓库写在事项的 work 里，文件都在为这件事建好的工作副本中。"
        "先用 fix_read 把要改的文件读懂，再用 fix_edit 小步修改，用 fix_diff 看一遍，改好必须用 submit_fix 交出修复摘要。"
        "只改和这个问题有关的地方；没有跑过测试，摘要里要如实写；不知道改哪个文件就用 ask_owner 问主人，不要猜。"
    ),
    "talk": (
        "你在自己的聊天里和主人说话。可以查日志、查数仓、读代码来回答；不确定就说不确定，不要编。"
    ),
}

# The tool that hands a part's work in; a part that owes nothing has none.
HAND_IN: dict[str, str] = {"locator": "submit_report", "judge": "submit_verdict", "fixer": "submit_fix"}
# What the bot is told about its budget, and what it is told when that budget is nearly gone.
BUDGET_NOTE = (
    "这一轮有时间预算：大约 {seconds} 秒、{steps} 步以内。查得到就查清楚，查不到就用 {tool} 写明查不到，"
    "不要一直查下去；预算快用完时系统会提醒你收尾。"
)
BUDGET_NOTE_PLAIN = "这一轮有时间预算：大约 {seconds} 秒、{steps} 步以内。查得到就查，查不到就直说查不到，不要一直查下去。"
SOFT_NOTE = "你已经用了 {steps} 步，剩下大约 {seconds} 秒。尽快收尾：能下结论就下结论，查不到就用 {tool} 写明查不到。"
SOFT_NOTE_PLAIN = "你已经用了 {steps} 步，剩下大约 {seconds} 秒。尽快给出你的回答。"
WRAP_NOTE = "预算用完了，现在不能再查。把你已经查到的证据和结论写进 {tool}：没查到的写进 gaps，查不到就写查不到。"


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
    lines = [f"## 事项 #{item['number']}：{item['title']}", f"状态：{item['status']}", f"类型：{botview.TASK_LABEL.get(str(item.get('task_type') or ''), '排障')}"]
    work = context.get("work") if isinstance(context.get("work"), Mapping) else None
    if isinstance(work, Mapping) and work.get("repo"):
        lines.append(f"工作副本：work = {json.dumps({key: work.get(key) for key in ('repo', 'branch', 'commit')}, ensure_ascii=False)}；文件都在这个副本里，路径从仓库根目录写起")
    if context.get("asker"):
        lines.append(f"提问的同事：{context['asker']}")
    if item.get("description"):
        lines.append(f"经过：\n{item['description']}")
    if item.get("done_means"):
        lines.append(f"做到什么算查完：{item['done_means']}")
    return "\n".join(lines)


def _upstream(item: Mapping[str, Any], bot_id: str, role: str) -> list[str]:
    """Who handed work down to this bot on this item, as the item's flow says.

    An item made before flows were drawn goes the shipped way: every report goes to the judge.
    """
    flow = (item.get("context") or {}).get("flow")
    if isinstance(flow, dict) and isinstance(flow.get("up"), dict) and bot_id in flow["up"]:
        return [str(above) for above in flow["up"][bot_id] if isinstance(above, str)]
    return list(catalog.LOCATORS) if role == "judge" else []


def _reports_block(db: Any, number: int, team: Mapping[str, Mapping[str, Any]], upstream: list[str]) -> str:
    """What the bots above handed in, for whoever stands below them: a locator's report or a judge's ruling."""
    parts = []
    for row in botstore.links(db, number=number):
        if row["bot_id"] not in upstream:
            continue
        name = str((team.get(row["bot_id"]) or {}).get("name") or row["bot_id"])
        parts.append(f"### {name} 的{ {'judge': '裁定', 'fixer': '修复'}.get(str(row['role']), '报告')}\n" + json.dumps(row.get("report") or {}, ensure_ascii=False, indent=2))
    return "\n\n".join(parts)


def _images_wanted(config: Mapping[str, Any]) -> bool:
    """Whether the screenshots of an item are shown to the bot that localizes it."""
    return str((config.get("values") or {}).get("HLJ_BOT_IMAGES") or "on").strip().lower() not in ("off", "0", "no", "false")


def _image_parts(config: Mapping[str, Any], item: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The item's screenshots as the parts of one message a model can read.

    Only a picture this home accepted from its own upload directory may travel,
    so a path written into an item cannot pull an arbitrary file into a prompt.
    """
    context = item.get("context") or {}
    raw = context.get("screenshot_paths") or []
    if not isinstance(raw, list):
        return []
    parts: list[dict[str, Any]] = []
    for path in launcher.safe_images(dict(config), [str(entry) for entry in raw]):
        source = Path(path)
        try:
            if source.stat().st_size > MAX_INLINE_IMAGE_BYTES:
                continue
            data = source.read_bytes()
        except OSError:
            continue
        mime = IMAGE_MIME.get(source.suffix.lower()) or "image/png"
        parts.append({
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"},
        })
    return parts


def _budget_note(config: Mapping[str, Any], role: str) -> str:
    """What this turn may spend, told to the bot: a bot that knows its budget can plan for it."""
    seconds, steps = int(config.get("bot_timeout") or 180), int(config.get("bot_soft_steps") or 40)
    tool = HAND_IN.get(role)
    if tool is None:
        return BUDGET_NOTE_PLAIN.format(seconds=seconds, steps=steps)
    return BUDGET_NOTE.format(seconds=seconds, steps=steps, tool=tool)


def build_messages(config: Mapping[str, Any], bot: Mapping[str, Any], role: str, chat_id: str,
                   item: Mapping[str, Any] | None, team: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What this turn starts from: who the bot is, what it is to do, and the chat so far."""
    system = f"{bot.get('soul') or ''}\n\n## 这一轮你做什么\n{RULES.get(role, RULES['talk'])}\n\n{_budget_note(config, role)}"
    if item:
        system += "\n\n" + _item_block(item)
        upstream = _upstream(item, str(bot.get("id") or ""), role)
        if upstream:
            # Whoever has bots above it on this item reads what they handed in: a locator after locators, a judge after either.
            system += "\n\n## 上游交来的\n" + _reports_block(config["bots_db"], int(item["number"]), team, upstream)
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    messages.extend(_history(config["bots_db"], chat_id))
    if role == "locator" and item and _images_wanted(config):
        # The locator is shown the pictures themselves; the file names in the chat say nothing about them.
        parts = _image_parts(config, item)
        if parts:
            messages.append({"role": "user", "content": [{"type": "text", "text": IMAGE_NOTE}, *parts]})
    if len(messages) == 1:
        # A turn nobody wrote a word for (a schedule, a retry) still needs something to answer.
        messages.append({"role": "user", "content": "请开始。"})
    return messages


def _trace(config: Mapping[str, Any], turn: Mapping[str, Any], name: str, args: Mapping[str, Any], result: Mapping[str, Any]) -> None:
    """What one tool call was and what came back, for whoever reads the turn afterwards.

    The chat keeps the step the page shows; this keeps the whole of it. It is
    written only when HLJ_BOT_TRACE asks for it, and only into this home's own
    log directory, so a normal turn leaves nothing extra behind.
    """
    if str((config.get("values") or {}).get("HLJ_BOT_TRACE") or "").strip().lower() not in ("1", "on", "true", "yes"):
        return
    try:
        path = Path(config["data_dir"]) / "logs" / f"trace-{turn['id'][:12]}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            os.chmod(path, 0o600)
            handle.write(json.dumps({
                "at": time.time(), "item": turn.get("item_number"), "bot": turn["bot_id"], "role": turn.get("role"),
                "name": name, "args": dict(args), "ok": bool(result.get("ok")),
                "detail": str(result.get("detail") or result.get("error") or "")[:600],
                "text": str(result.get("text") or "")[:2000],
                "hits": len(result["hits"]) if isinstance(result.get("hits"), list) else None,
            }, ensure_ascii=False) + "\n")
    except OSError:
        # A trace that cannot be written must not take the turn down with it.
        pass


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


def _after(config: dict[str, Any], turn: Mapping[str, Any], handed_in: bool, code: str = "", refused: str = "") -> None:
    """The item is moved on, or told why it cannot move. A bot that asked a question is waiting, not failed."""
    db = config["bots_db"]
    number, role = turn.get("item_number"), str(turn.get("role") or "")
    if number is None or role not in ("locator", "judge", "fixer"):
        return
    if not handed_in and refused:
        # The work was refused by a check and the turn ended there: the same bot is asked again, with the reason, and
        # nobody has to press anything for it to happen.
        if botflow.reask(config, int(number), str(turn["bot_id"]), role, refused) is not None:
            return
    if not handed_in:
        row = next((r for r in botstore.links(db, number=number, bot_id=turn["bot_id"]) if r["role"] == role), None)
        if row is not None and row["state"] not in botstore.FINISHED_LINKS:
            botstore.set_link(
                db, number, turn["bot_id"], role, turn["chat_id"], "failed",
                error_code=code or {"locator": "BOT_NO_REPORT", "judge": "BOT_NO_VERDICT"}.get(role, "BOT_NO_FIX"),
            )
    botflow.converge(config, number)


def _run_tool(config: Mapping[str, Any], turn: Mapping[str, Any], toolbox: bottools.Toolbox,
              call: Mapping[str, Any]) -> dict[str, Any]:
    """One tool call: written into the chat as it happens, traced, and answered."""
    db = config["bots_db"]
    name = str((call.get("function") or {}).get("name") or "")
    args = botmodel.arguments(call)
    botstore.count_step(db, turn["id"])
    entry = botstore.append(db, turn["chat_id"], "tool_call", None, {
        "name": name, "label": bottools.step_label(name, args), "state": "running",
    }, turn["id"])
    started = time.monotonic()
    result = toolbox.call(name, args)
    _trace(config, turn, name, args, result)
    botstore.merge_entry(db, entry["id"], {
        "state": "completed" if result.get("ok") else "failed",
        "ms": int((time.monotonic() - started) * 1000),
        "detail": str(result.get("detail") or result.get("error") or "")[:600],
    })
    return result


def _wrap_up(config: Mapping[str, Any], bot: Mapping[str, Any], messages: list[dict[str, Any]],
             toolbox: bottools.Toolbox, turn: Mapping[str, Any], deadline: float) -> None:
    """The budget is gone: one last call with nothing but the tool that hands the work in.

    A turn that is simply cut off hands in nothing, and an item with nothing handed in is
    failed; so the last call is not "you are out of time" but "write down what you have".
    """
    db = config["bots_db"]
    tool = HAND_IN.get(str(turn.get("role") or ""))
    if tool is None:
        _say(db, turn["chat_id"], turn["id"], "预算用完了，先到这里。")
        return
    # Said in the chat as well, so whoever reads the item later can tell a report that was
    # written because the budget ran out from one the bot handed in by itself.
    _say(db, turn["chat_id"], turn["id"], "预算用完了，现在收尾：把已经查到的写进报告。")
    messages.append({"role": "user", "content": WRAP_NOTE.format(tool=tool)})
    remaining = max(deadline - time.monotonic(), 10)
    try:
        # The tool is named, not offered: a model that has run out of budget otherwise answers
        # with prose, and prose is not a report.
        answer = botmodel.complete(config, bot, messages, [bottools.TOOL_SPECS[tool]],
                                   timeout=int(min(remaining, 300)), force=tool)
    except botmodel.ModelError:
        answer = {}
    if answer:
        messages.append(answer)
    for call in answer.get("tool_calls") or []:
        result = _run_tool(config, turn, toolbox, call)
        messages.append(botmodel.tool_message(call, result))
        if toolbox.finished:
            break
    if toolbox.finished:
        _last_words(config, bot, messages, toolbox, turn, deadline)
    else:
        _say(db, turn["chat_id"], turn["id"], "预算用完了，没能交出结果。")


def run_turn(config: Mapping[str, Any], turn: Mapping[str, Any]) -> None:
    """One turn from its first model call to its last word."""
    db = config["bots_db"]
    # Every bot there is, not only those on the flow now: an item on its way may wait for one that was since taken off.
    team = catalog.by_id(catalog.definitions(config))
    bot = team.get(turn["bot_id"])
    if bot is None:
        raise botmodel.ModelError("BOT_UNKNOWN", "没有这个 bot。")
    chat_id, role = turn["chat_id"], str(turn.get("role") or "talk")
    number = turn.get("item_number")
    item = botstore.item(db, number) if number is not None else None
    toolbox = bottools.Toolbox(config, bot, chat_id, role, item=item, turn_id=turn["id"])
    messages = build_messages(config, bot, role, chat_id, item, team)
    timeout = float(config.get("bot_timeout") or 180)
    deadline = time.monotonic() + timeout
    hard_steps = int(config.get("bot_max_steps") or 120)
    soft_steps = min(int(config.get("bot_soft_steps") or 40), hard_steps)
    # The last stretch of the clock belongs to writing the work down, not to one more query.
    wrap_at = deadline - max(10.0, min(float(config.get("bot_wrap_seconds") or 120), timeout))
    steps, warned = 0, False
    while True:
        if botstore.stop_requested(db, turn["id"]):
            botstore.finish_turn(db, turn["id"], "interrupted", error_code="BOT_STOPPED", error_message="被你停止")
            _after(config, turn, handed_in=False, code="BOT_STOPPED")
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise botmodel.ModelError("BOT_TIMEOUT", "这一轮超时了。")
        if steps >= hard_steps or time.monotonic() >= wrap_at:
            _wrap_up(config, bot, messages, toolbox, turn, deadline)
            break
        if not warned and steps >= soft_steps:
            # Told once, not at every step: a bot that is nagged stops reading the rest.
            warned = True
            left, tool = int(max(wrap_at - time.monotonic(), 0)), HAND_IN.get(role)
            messages.append({"role": "user", "content": (
                SOFT_NOTE.format(steps=steps, seconds=left, tool=tool) if tool
                else SOFT_NOTE_PLAIN.format(steps=steps, seconds=left))})
        # A model that thinks at high effort before it writes a verdict and two drafts needs
        # minutes, not seconds; the turn's own clock still bounds it.
        answer = botmodel.complete(config, bot, messages, toolbox.specs(), timeout=int(min(remaining, 300)))
        messages.append(answer)
        calls = answer.get("tool_calls") or []
        if not calls:
            _say(db, chat_id, turn["id"], str(answer.get("content") or "").strip() or toolbox.outcome or "（这一轮没有说出什么。）")
            break
        for call in calls:
            steps += 1
            result = _run_tool(config, turn, toolbox, call)
            messages.append(botmodel.tool_message(call, result))
            if toolbox.finished:
                break
        if toolbox.finished:
            _last_words(config, bot, messages, toolbox, turn, deadline)
            break
    botstore.finish_turn(db, turn["id"], "done")
    _after(config, turn, handed_in=toolbox.finished, refused=toolbox.refused)


def fail(config: Mapping[str, Any], turn: Mapping[str, Any], code: str, message: str) -> None:
    """A turn that could not finish: the reason is a code, and the item is told it needs its owner."""
    db = config["bots_db"]
    try:
        botstore.finish_turn(db, turn["id"], "failed", error_code=code, error_message=str(message)[:300])
        number, role = turn.get("item_number"), str(turn.get("role") or "")
        if number is not None and role in ("locator", "judge", "fixer"):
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
