#!/usr/bin/env python3
"""One round of watching, done by an mcode TUI: the panel writes down what to look at, hands the round to the TUI,
and takes back what it wrote.

Nothing here reads a screen or presses anything. The TUI looks at the cloud computer's window, clicks into the
conversations with news, reads them in full and cuts what it read into matters. What the panel does is decide when a
round may start (never while the owner is at the keyboard, unless the owner asked for this one), keep the baseline of
what each group last said, and put the matters the TUI hands in into the team's store.

Nothing raises: a round that could not be done says why, in Chinese, for the page to show.
"""

from __future__ import annotations

import json
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

import botmonitor
import mcodetui

ROUNDS_DIR = "mcode-rounds"
OWNER_HERE = "主人正在用电脑：这一轮没有交给 mcode。"
# What one group may hand in, and how long each piece may be.
MAX_TEXT, MAX_WHO, MAX_MORE, MAX_PICTURES, MAX_PICTURE = 500, 64, 6000, 8, 1500
MAX_ITEMS = 20

SCHEMA = """{
  "round": "%s",
  "ok": true,
  "summary": "一句话说这一轮看到了什么",
  "groups": {
    "群名": {
      "who": "列表里最新一条的发言人",
      "text": "列表里最新一条的文字，照抄",
      "unread": 0,
      "opened": false,
      "more": "点进会话读到的、比基线新的消息全文（从旧到新）；没点进去就留空",
      "pictures": ["点开图片看到的内容"],
      "error": ""
    }
  },
  "items": [
    {"title": "", "description": "", "asker": "", "task_type": "debug", "done_means": ""}
  ],
  "screenshots": ["/绝对路径.png"]
}"""


def round_dir(config: Mapping[str, Any], round_id: str) -> Path:
    return Path(config["data_dir"]) / ROUNDS_DIR / round_id


def new_round_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


def _clip(value: Any, most: int) -> str:
    return str(value or "").strip()[:most]


def _count(value: Any) -> int | None:
    number = botmonitor._number(value)
    return int(number) if number is not None and number >= 0 else None


def prompt(watch: Mapping[str, Any], seen: Mapping[str, Any], round_id: str, result_path: Path) -> str:
    """What the TUI is asked to do this round: where to look, what was last seen, what may be touched, and the shape
    of what it writes down."""
    groups = list(watch.get("groups") or [])
    lines = []
    for group in groups:
        before = seen.get(group) or {}
        if before.get("text"):
            lines.append("- " + group + "：最新一条是「" + _clip(before.get("who"), MAX_WHO) + "：" + _clip(before.get("text"), MAX_TEXT)
                         + "」，未读 " + str(before.get("unread") if before.get("unread") is not None else "未知"))
        else:
            lines.append("- " + group + "：还没有基线，看到的最新一条就算新消息")
    return "\n".join([
        "你是「HLJ 巡检」的值班员。这一轮由你一个人做完：看屏幕、点会话、读全文、把新反馈切成事项，最后把结果写成 JSON。",
        "",
        "## 看哪里",
        "- 应用「" + str(watch.get("app") or "云电脑") + "」（无影云电脑）的窗口里跑着企业微信，看它的聊天列表。",
        "- 只盯这几个群：" + "、".join(groups),
        "- 不要碰桌面版的企业微信；不要改面板的代码；不要改 ~/.hlj 下的任何状态文件。",
        "",
        "## 上一轮记下的基线",
        *lines,
        "",
        "## 怎么算新消息",
        "- 列表里最新一条的文字和基线不一样；或者文字没变、未读数比基线涨了。",
        "",
        "## 哪些群要点开",
        "- 头像上有红点（未读大于 0）的群一律点开读完：红点说明里面还有没人看过的消息，列表上那一条文字和基线一样也要点。",
        "- 既没有红点、文字也没变的群不要点进去。",
        "",
        "## 点开的群怎么做",
        "1. 点这一行名字那一片把会话打开，确认打开的标题就是这个群名；不是就退出来。",
        "2. 把比基线新的消息从旧到新读全；基线那条就在里面的话，从它后面读起；实在对不上基线，就把未读的消息都读全。消息里的图片逐张点开看（一个会话最多 4 张）。",
        "3. 读完按安卓的返回键，退回到聊天列表。",
        "- 你的手只落在三处：会话行上名字那一片、消息里的图片、返回键。",
        "- 不要点输入框，不要输入任何文字，不要发送任何消息。",
        "- 屏幕锁着、云电脑的窗口不在、或者被别的窗口完全挡住：不要动，把原因写进这个群的 error。",
        "- 点了没反应就再点一次；还是不行就如实写 error，不要猜。",
        "",
        "## 切成事项",
        "- 每一条新反馈建一个事项，同一件事只建一个。",
        "- title：一句话说清是什么问题。description：经过（谁、什么时候、说了什么、图片里看到了什么）；看不清的写「待核」，不要猜。",
        "- task_type：排障写 debug，使用咨询写 consultation，需求写 requirement。",
        "- asker：反馈的人。done_means：怎么算解决了（可以留空）。",
        "",
        "## 结果",
        "把结果写成 JSON 存到 " + str(result_path) + "，格式：",
        SCHEMA % round_id,
        "- round 必须写 \"" + round_id + "\"；每个群都要有一条，没读到的写 error。",
        "- 写完就结束这一轮，不要再做别的事。",
        "",
    ])


def parse(doc: Mapping[str, Any], groups: list[str]) -> dict[str, Any]:
    """What the TUI wrote, as the panel keeps it: every group it was asked about, its reading, and the matters it cut."""
    raw = doc.get("groups") if isinstance(doc.get("groups"), dict) else {}
    readings: dict[str, dict[str, Any]] = {}
    for group in groups:
        entry = raw.get(group) if isinstance(raw.get(group), dict) else {}
        pictures = entry.get("pictures") if isinstance(entry.get("pictures"), list) else []
        readings[group] = {
            "who": _clip(entry.get("who"), MAX_WHO),
            "text": _clip(entry.get("text"), MAX_TEXT),
            "unread": _count(entry.get("unread")),
            "opened": bool(entry.get("opened")),
            "more": _clip(entry.get("more"), MAX_MORE),
            "pictures": [_clip(picture, MAX_PICTURE) for picture in pictures[:MAX_PICTURES] if _clip(picture, MAX_PICTURE)],
            "error": _clip(entry.get("error"), 500),
        }
    items = []
    for entry in (doc.get("items") if isinstance(doc.get("items"), list) else [])[:MAX_ITEMS]:
        if not isinstance(entry, dict):
            continue
        title, description = _clip(entry.get("title"), 300), _clip(entry.get("description"), 6000)
        if not title or not description:
            continue
        items.append({
            "title": title, "description": description, "asker": _clip(entry.get("asker"), 64),
            "task_type": _clip(entry.get("task_type"), 32), "done_means": _clip(entry.get("done_means"), 500),
        })
    shots = doc.get("screenshots") if isinstance(doc.get("screenshots"), list) else []
    return {"ok": bool(doc.get("ok", True)), "summary": _clip(doc.get("summary"), 500), "groups": readings, "items": items,
            "screenshots": [_clip(shot, 400) for shot in shots[:12]]}


def run(config: Mapping[str, Any], make_items: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
        stage: Callable[[str], None] | None = None, note: Callable[[str, str], None] | None = None, force: bool = False,
        ensure: Callable[..., dict[str, Any]] | None = None, send: Callable[..., dict[str, Any]] | None = None,
        wait: Callable[..., dict[str, Any]] | None = None, idle: Callable[[], float | None] | None = None,
        sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """One round. `make_items` puts the matters the TUI cut into the team's store and answers what it made; `force`
    is the owner asking for this round by hand, and it goes even while they are at the keyboard."""
    say = stage or (lambda word: None)
    tell = note or (lambda kind, text: None)
    with botmonitor._locked:
        watch = botmonitor.read(config)
        groups = list(watch["groups"])
        if not groups:
            return {"ok": True, "groups": [], "new": [], "made": [], "note": "没有配置要监控的群。"}
        seconds = (idle or botmonitor._idle_seconds)()
        if not force and seconds is not None and seconds < botmonitor.RAISE_IDLE:
            tell("line", OWNER_HERE)
            return {"ok": True, "groups": groups, "new": [], "made": [], "waits": True, "note": "主人正在用电脑，这一轮没有跑。"}
        round_id = new_round_id()
        work = round_dir(config, round_id)
        try:
            work.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "error": f"这一轮的目录建不了：{type(exc).__name__}。"}
        result_path = work / "result.json"
        seen = botmonitor.baseline(config)
        try:
            (work / "prompt.md").write_text(prompt(watch, seen, round_id, result_path), "utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"这一轮的要求写不下来：{type(exc).__name__}。"}

        line = f"巡检一轮：按 {work / 'prompt.md'} 里的要求做，把结果写到 {result_path}。"
        say("准备 mcode 会话…")
        session = (ensure or mcodetui.ensure)(config, work, prompt=line)
        if not session.get("ok"):
            reason = str(session.get("error") or "mcode 的会话没起来。")
            tell("fail", reason)
            return {"ok": False, "error": reason}
        tty = str(session.get("tty") or "")
        window = mcodetui.tabs().get(tty, "")
        tell("line", "mcode 会话：" + ("复用 " if session.get("reused") else "新开 ") + tty + (f"（{window}）" if window else ""))
        if not session.get("prompted"):
            # 新开的窗口是带着这一轮的话起来的；只有复用别人的 TUI 时才要自己往里打字。
            sent = (send or mcodetui.send)(tty, line)
            if not sent.get("ok"):
                reason = str(sent.get("error") or "没能把这一轮交给 mcode。")
                tell("fail", reason)
                return {"ok": False, "error": reason}

        say("等 mcode 巡检…")
        answered = (wait or mcodetui.wait_result)(
            result_path, round_id, timeout=mcodetui.timeout(config),
            alive=lambda: any(row["tty"] == tty for row in mcodetui.running()))
        if not answered.get("ok"):
            reason = str(answered.get("error") or "mcode 没有交回结果。")
            if "退出" in reason:
                # 新开的窗口没有电脑操控权限时会直接退出：权限只能在交互式 TUI 里给。
                reason += "新开的 mcode 窗口若没有电脑操控权限会直接退出：在一个 mcode 界面里运行 /computer-use permissions 授权后再试。"
            tell("fail", reason)
            return {"ok": False, "error": reason}

        parsed = parse(answered["result"], groups)
        if parsed["summary"]:
            tell("line", "mcode：" + parsed["summary"])
        waiting = botmonitor.pending(config)
        fresh: list[dict[str, Any]] = []
        for group in groups:
            now = parsed["groups"][group]
            if not now["text"] and not now["error"]:
                tell("line", group + "：这一轮没读到")
                continue
            if now["text"]:
                tell("line", botmonitor._said(group, now))
            if now["error"]:
                tell("line", group + "：" + now["error"])
            before = seen.get(group) or {}
            was, has = botmonitor._number(before.get("unread")), botmonitor._number(now["unread"])
            # 列表上的字变了、未读涨了，或者点进去真读到了东西：都算这一轮有新消息。
            is_new = bool(now["text"]) and (not botmonitor._same(now["text"], str(before.get("text") or ""))
                                            or (was is not None and has is not None and has > was)
                                            or (now["opened"] and bool(now["more"])))
            if is_new:
                fresh.append({"group": group, "who": now["who"], "text": now["text"], "unread": now["unread"],
                              "more": now["more"], "pictures": now["pictures"], "opened": now["opened"]})
                tell("line", "新消息 · " + botmonitor._said(group, now))
            # 点进去了的会话不用再等全文；没点进去的继续等。
            waiting = [row for row in waiting if str(row.get("group")) != group]
            if is_new and not now["opened"]:
                waiting.append({"group": group, "who": now["who"], "text": now["text"],
                                "after": str(before.get("text") or ""), "since": time.time()})
                tell("line", f"没点进「{group}」，全文等以后再读")
            elif now["opened"]:
                tell("line", f"读到全文 · {group}")
            if now["text"]:
                kept: dict[str, Any] = {"who": now["who"], "text": now["text"]}
                if now["unread"] is not None:
                    # 点进去读过的会话红点已经消了：基线按 0 记，下一轮再冒出来的红点才看得见。
                    kept["unread"] = 0 if now["opened"] and not now["error"] else now["unread"]
                seen[group] = kept
        botmonitor.keep(config, seen, pending=waiting)

        made: list[dict[str, Any]] = []
        if parsed["items"] and make_items is not None:
            try:
                made = list(make_items(parsed["items"]) or [])
            except Exception:  # noqa: BLE001 - 事项建不起来，这一轮的结果也已经记下了
                traceback.print_exc()
                tell("fail", "事项没能建起来；这一轮读到的已经记下。")
        for row in made:
            tell("line", f"建了事项 #{row.get('number')}：{row.get('title')}")
        if not fresh:
            tell("line", "没有新消息")
        return {"ok": True, "round": round_id, "groups": groups, "read": parsed["groups"], "new": fresh,
                "made": [row.get("number") for row in made], "items": made,
                "waiting": [str(row.get("group")) for row in waiting], "made_label": "建了事项"}
