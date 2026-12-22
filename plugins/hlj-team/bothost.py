#!/usr/bin/env python3
"""Runs a bot's turn: one process per turn, journaled into the store as it goes.

Whatever hands words to a bot (the page, another bot's finished work, a
schedule) comes through here, so there is exactly one place that decides how
a turn is started and what it is given. The process is its own, in a session
of its own, so a panel that restarts does not end a turn that is at work.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

PLUGIN_DIR = Path(__file__).resolve().parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

import botgitlab  # noqa: E402
import botgraph  # noqa: E402
import launcher  # noqa: E402
import botstore  # noqa: E402
import botview  # noqa: E402
from bots import catalog  # noqa: E402

PUBLIC = ("id", "name", "role", "model", "provider", "color", "avatar", "purpose")
MAX_MESSAGE = 4000
# A turn waiting for a process that was never noted is given this long before it is closed as never started.
QUEUED_GRACE_SECONDS = 45


def bot_config(home: Path | str | None = None, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Everything a turn needs, on top of what a Worker run needs.

    `values` is the merged view of the home's .env and the process environment.
    It is where a credential is read from, in memory, by name; it never leaves
    this process in an answer.
    """
    config = launcher.worker_config(home, environ)
    process = dict(os.environ if environ is None else environ)
    values = {**launcher.load_env(config["home"] / ".env"), **{key: value for key, value in process.items() if value}}

    def pick(name: str, default: str = "") -> str:
        return str(values.get(name) or "").strip() or default

    data_dir = config["data_dir"]
    config.update({
        "values": values,
        "bots_db": Path(pick("HLJ_BOTS_DB", str(data_dir / "bots.sqlite3"))).expanduser(),
        "items_root": Path(pick("HLJ_ITEMS_ROOT", str(data_dir / "items"))).expanduser(),
        "bots_root": Path(pick("HLJ_BOTS_ROOT", str(data_dir / "bots"))).expanduser(),
        "scrape_dir": Path(pick("HLJ_SCRAPE_DIR", str(data_dir / "scrape"))).expanduser(),
        # off never sends; ask leaves the message for the owner to confirm; auto sends what passes the checks.
        "bot_push": launcher._choice_or(pick("HLJ_BOT_PUSH"), ("off", "ask", "auto"), "auto"),
        # What a turn really needs, measured without a step limit: a locator hands its report in
        # after 24 to 104 steps and 1.5 to 8.5 minutes, so the budget is set by the clock and the
        # step count only keeps a bot that never stops from running forever.
        "bot_timeout": max(30, min(launcher._int_or(pick("HLJ_BOT_TIMEOUT"), 600), 600)),
        "bot_max_steps": max(4, min(launcher._int_or(pick("HLJ_BOT_MAX_STEPS"), 150), 200)),
        "bot_soft_steps": max(4, min(launcher._int_or(pick("HLJ_BOT_SOFT_STEPS"), 60), 200)),
        # The last stretch belongs to writing the report down. A slow model with a long chat needs
        # minutes for that, and a wrap-up that times out hands in nothing at all.
        "bot_wrap_seconds": max(10, min(launcher._int_or(pick("HLJ_BOT_WRAP_SECONDS"), 120), 600)),
        # Test hook: a stub runner, the way the Worker has a stub Worker.
        "bot_runner_script": Path(str(process.get("HLJ_BOT_RUNNER_SCRIPT") or PLUGIN_DIR / "bin" / "botrun.py")).expanduser(),
        "feedback_webhook_env": "HLJ_FEEDBACK_WEBHOOK_URL",
        "deep_webhook_env": "HLJ_DEEP_WEBHOOK_URL",
    })
    return config


def library(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Every bot there is: the shipped ones with the home's say over them, and the ones made on the page."""
    return catalog.definitions(config)


def bots(config: dict[str, Any]) -> list[dict[str, Any]]:
    """The team as it stands on the flow, in the order the flow keeps them. A bot only in the library is not at work."""
    known = catalog.by_id(library(config))
    return [known[node["id"]] for node in botgraph.load(config)["nodes"] if node["id"] in known]


def public(bot: dict[str, Any], config: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the page may know about a bot."""
    shown = {key: bot.get(key) for key in PUBLIC}
    shown["soul"] = bot.get("soul") or ""
    # Which kinds of item it takes, when it was said to take only some.
    shown["types"] = [str(kind) for kind in bot.get("types") or []]
    shown["home"] = str(Path(config["bots_root"]) / bot["id"]) if config else ""
    # Which variable holds this bot's key, and whether it is set: never the value.
    provider = (config or {}).get("triage_providers", {}).get(bot.get("provider") or "", {})
    name = str(provider.get("auth_env") or "")
    shown["key_name"] = name
    shown["has_key"] = bool(name and str((config or {}).get("values", {}).get(name) or "").strip())
    return shown


def role_for(bot: dict[str, Any], chat_row: Mapping[str, Any]) -> str:
    """What part the next turn in this chat plays."""
    if chat_row.get("kind") == "item":
        return str(bot.get("role") or "talk")
    return "intake" if bot.get("role") == "intake" else "talk"


def item_dir(config: dict[str, Any], number: int) -> Path:
    return Path(config["items_root"]) / str(int(number))


def ensure(config: dict[str, Any]) -> None:
    """The folders a turn writes to, private to this user, and a home chat for every bot there is."""
    for path in (Path(config["items_root"]), Path(config["bots_root"]), Path(config["data_dir"]) / "logs"):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    team = library(config)
    for bot in team:
        home = Path(config["bots_root"]) / bot["id"]
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
    botstore.ensure_home_chats(config["bots_db"], [bot["id"] for bot in team])


def runner_command(config: dict[str, Any], turn_id: str) -> list[str]:
    """The command that runs one turn. The only place this is written."""
    return [sys.executable, str(Path(config.get("bot_runner_script") or PLUGIN_DIR / "bin" / "botrun.py")), "--turn", turn_id, "--home", str(config["home"])]


def launch(config: dict[str, Any], turn_id: str) -> dict[str, Any]:
    """Start a waiting turn in a process group of its own; its output goes to a log file."""
    ensure(config)
    logs = Path(config["data_dir"]) / "logs"
    log = logs / f"bot-{turn_id[:12]}.log"
    with log.open("ab") as handle:
        try:
            os.chmod(log, 0o600)
        except OSError:
            pass
        handle.write(f"\n===== {launcher.store.beijing_now()} turn {turn_id[:8]} =====\n".encode("utf-8"))
        handle.flush()
        process = subprocess.Popen(
            runner_command(config, turn_id), stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
            cwd=str(config["data_dir"]), start_new_session=True,
        )
    launcher.track(process)
    botstore.arm_turn(config["bots_db"], turn_id, process.pid)
    return {"pid": process.pid, "log": str(log)}


def start(config: dict[str, Any], turn_id: str) -> dict[str, Any]:
    """Launch a waiting turn; one that could not start is ended right there, never left waiting."""
    try:
        started = launch(config, turn_id)
    except OSError as exc:
        botstore.finish_turn(config["bots_db"], turn_id, "failed", error_code="BOT_CRASHED", error_message=f"回合进程没能启动：{type(exc).__name__}")
        return {"ok": False, "turn_id": turn_id, "error": f"回合进程没能启动：{type(exc).__name__}"}
    return {"ok": True, "turn_id": turn_id, "pid": started["pid"], "log": started["log"]}


def live_turn(config: dict[str, Any], chat_id: str) -> dict[str, Any] | None:
    for row in botstore.turns(config["bots_db"], chat_id=chat_id):
        if botview.live(row, launcher.alive):
            return row
    return None


def say(
    config: dict[str, Any], bot_id: str, text: str, *, chat_id: str | None = None, item_number: int | None = None,
    attachments: list[Any] | tuple[Any, ...] = (), origin: str = "owner", launch_it: bool = True,
) -> dict[str, Any]:
    """The owner's words to a bot: written into its chat, then answered by one turn.

    A chat answers one turn at a time: words that arrive while the bot is
    still working are refused rather than queued behind work nobody can see.
    """
    words = str(text or "").strip()
    if len(words) > MAX_MESSAGE:
        return {"ok": False, "error": f"一次最多 {MAX_MESSAGE} 个字符。"}
    # A picture is kept with both names: where it is on disk for the bot, and how the page shows it.
    files = [entry if isinstance(entry, dict) else {"path": str(entry)} for entry in attachments if str((entry or {}).get("path") if isinstance(entry, dict) else entry).strip()]
    files = files[:launcher.MAX_IMAGES]
    if not words and not files:
        return {"ok": False, "error": "先写点什么，或者附一张图。"}
    # A bot that is only in the library can still be spoken to: about an item it had a hand in before it was taken off the flow.
    team = {bot["id"]: bot for bot in library(config)}
    bot = team.get(bot_id)
    if bot is None:
        return {"ok": False, "error": "没有这个 bot。"}
    ensure(config)
    db = config["bots_db"]
    chat_row = botstore.chat(db, chat_id) if chat_id else None
    if chat_row is None:
        chat_id, chat_row = botstore.home_chat_id(bot_id), botstore.chat(db, botstore.home_chat_id(bot_id))
    if chat_row["bot_id"] != bot_id:
        return {"ok": False, "error": "这段聊天不是这个 bot 的。"}
    if live_turn(config, chat_id) is not None:
        return {"ok": False, "error": "它正在回复。等这一轮结束，或者先停止它。"}
    item = item_number or chat_row.get("item_number")
    botstore.append(db, chat_id, "message", "owner", {"text": words, "attachments": files})
    botstore.mark_read(db, chat_id)
    answer: dict[str, Any] = {"ok": True, "chat_id": chat_id, "bot_id": bot_id}
    if not launch_it:
        return answer
    turn = botstore.create_turn(db, chat_id, bot_id, role_for(bot, chat_row), origin=origin, item_number=item)
    started = start(config, turn["id"])
    answer.update({"turn_id": turn["id"], "started": started["ok"]})
    if not started["ok"]:
        answer["error"] = started["error"]
    return answer


def answer(config: dict[str, Any], ask_id: str, choice: int | None = None, text: str = "") -> dict[str, Any]:
    """The owner's answer to a bot's question: written into the chat that asked, and the bot goes on."""
    db = config["bots_db"]
    row = botstore.ask(db, ask_id)
    if row is None or row["status"] != "open":
        return {"ok": False, "error": "这个问题已经答过了，或者已被新的问题替代。"}
    if row["kind"] != "question":
        # A push confirmation is answered by the flow that made it: it sends both drafts, or drops both.
        import botflow  # imported here, because botflow starts its turns through this module
        return botflow.answer_push(config, ask_id, choice, text)
    words = str(text or "").strip()
    picked = None
    if choice is not None:
        options = list(row.get("options") or [])
        if not 0 <= int(choice) < len(options):
            return {"ok": False, "error": "没有这个选项。"}
        picked, words = int(choice), options[int(choice)]
    if not words:
        return {"ok": False, "error": "选一个选项，或者写下你的回答。"}
    botstore.resolve_ask(db, ask_id, "answered", {"option": picked, "text": words[:MAX_MESSAGE]})
    bot = {bot["id"]: bot for bot in library(config)}.get(row["bot_id"])
    chat_row = botstore.chat(db, row["chat_id"])
    if bot is None or chat_row is None:
        return {"ok": True, "ask_id": ask_id, "started": False}
    if live_turn(config, row["chat_id"]) is not None:
        botstore.append(db, row["chat_id"], "message", "owner", {"text": f"回答：{words}", "ask": ask_id})
        return {"ok": True, "ask_id": ask_id, "started": False}
    turn = botstore.create_turn(db, row["chat_id"], row["bot_id"], role_for(bot, chat_row), origin="owner", item_number=row.get("item_number") or chat_row.get("item_number"))
    botstore.append(db, row["chat_id"], "message", "owner", {"text": f"回答：{words}", "ask": ask_id}, turn["id"])
    started = start(config, turn["id"])
    return {"ok": True, "ask_id": ask_id, "chat_id": row["chat_id"], "turn_id": turn["id"], "started": started["ok"]}


def stop(config: dict[str, Any], turn_id: str) -> dict[str, Any]:
    """End a running turn: asked first, then signalled, then forced.

    The runner was started in a session of its own, so a signal to its group
    reaches it and anything it started.
    """
    row = botstore.request_stop(config["bots_db"], turn_id)
    if row is None:
        return {"ok": False, "error": "这一轮已经结束了。" if botstore.turn(config["bots_db"], turn_id) else "没有找到这个回合。"}
    pid = row.get("pid")
    if row["status"] == "running" and pid:
        # Give the runner a moment to see the flag and end its turn itself, with its last words in the chat.
        for _ in range(30):
            if not launcher.alive(pid):
                break
            time.sleep(0.1)
        # Windows has no SIGKILL; there the tree is ended by taskkill whatever the sign.
        for signum in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
            if not launcher.alive(pid):
                break
            _signal_group(pid, signum)
            for _ in range(30):
                if not launcher.alive(pid):
                    break
                time.sleep(0.1)
        row = botstore.turn(config["bots_db"], turn_id) or row
        if row["status"] in ("queued", "running"):
            row = botstore.finish_turn(config["bots_db"], turn_id, "interrupted", error_code="BOT_STOPPED", error_message="被你停止") or row
            _leave_item(config, row, "BOT_STOPPED")
    return {"ok": True, "turn_id": turn_id, "status": (row or {}).get("status")}


def _signal_group(pid: Any, signum: int) -> None:
    """Signal a turn's process group. Windows has no groups to signal: the tree is ended from its root."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
            return
        os.killpg(int(pid), signum)
    except (OSError, ValueError):
        return


def _age(stamp: Any) -> float:
    """Seconds since a moment written by the store. One that cannot be read counts as just now."""
    try:
        return max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(str(stamp))).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def _leave_item(config: Mapping[str, Any], turn: Mapping[str, Any], code: str) -> None:
    """A turn that ended without its report leaves the item: its link fails, and the flow moves on.

    Only the runner closes a link when it ends its own turn. A turn that was
    stopped, or whose process is gone, used to leave the item waiting for a
    bot that would never come back.
    """
    number, role = turn.get("item_number"), str(turn.get("role") or "")
    if number is None or role not in ("locator", "judge"):
        return
    db = config["bots_db"]
    row = next((link for link in botstore.links(db, number=number, bot_id=turn["bot_id"]) if link["role"] == role), None)
    if row is None or row["state"] in botstore.FINISHED_LINKS:
        return
    botstore.set_link(db, number, turn["bot_id"], role, turn["chat_id"], "failed", error_code=code)
    import botflow  # imported here, because botflow starts its turns through this module

    botflow.converge(config, int(number))


def reap(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Close the turns whose process is gone without an end, so the work after them is not kept waiting.

    A process that died before it claimed its turn counts too: left alone, that turn would wait for ever.
    """
    launcher.collect_children()
    db = Path(config["bots_db"])
    # A home that has not got a store yet has nothing to close; making one here would leave out the bots' chats.
    if not db.exists():
        return []
    ended = []
    for row in botstore.turns(db):
        pid = row.get("pid")
        if row["status"] == "running" and not pid:
            continue
        if pid:
            if launcher.alive(pid):
                continue
        elif _age(row.get("created_at")) < QUEUED_GRACE_SECONDS:
            continue
        never_started = row["status"] == "queued"
        closed = botstore.finish_turn(
            db, row["id"], "interrupted", error_code="BOT_CRASHED", error_message="回合没有启动" if never_started else "进程中途退出",
        ) or row
        _leave_item(config, closed, "BOT_CRASHED")
        ended.append(closed)
    _close_links_without_turn(config, db)
    return ended


def _asks_owner(db: Path, link: Mapping[str, Any]) -> bool:
    """Whether the way out of one link is waiting on a question of the owner's that is still open."""
    number = int(link["item_number"])
    item = botstore.item(db, number) or {}
    asked = str(((item.get("context") or {}).get("outlet_asks") or {}).get(str(link["bot_id"])) or "")
    return bool(asked) and any(str(ask["id"]) == asked for ask in botstore.asks(db, item_number=number, status="open"))


def _close_links_without_turn(config: Mapping[str, Any], db: Path) -> None:
    """Fail the links that are still at work with no turn behind them.

    A link is opened when the turn is made, so one that is left at work long
    after its turn ended belongs to a bot that will never hand anything in.

    A way out is not swept while it waits for the owner to say whether it may send: it has no turn of its own, and
    the owner may take as long as they like. One left at work with no question open is swept like any other.
    """
    at_work = {(turn.get("item_number"), turn["bot_id"], str(turn.get("role") or "")) for turn in botstore.turns(db)}
    for link in botstore.links(db, states=("queued", "running")):
        if (link["item_number"], link["bot_id"], link["role"]) in at_work:
            continue
        if link["role"] == "outlet" and _asks_owner(db, link):
            continue
        if _age(link.get("dispatch_at")) < QUEUED_GRACE_SECONDS:
            continue
        botstore.set_link(db, link["item_number"], link["bot_id"], link["role"], link["chat_id"], "failed", error_code="BOT_CRASHED")
        import botflow  # imported here, because botflow starts its turns through this module

        botflow.converge(config, int(link["item_number"]))


def readiness(config: dict[str, Any]) -> dict[str, Any]:
    """What is missing before the team can work. Each check only says whether a piece is there, by name."""
    team = bots(config)
    without = [bot["name"] for bot in team if not public(bot, config)["has_key"]]
    problems: list[str] = []
    if len(without) == len(team):
        problems.append(f"{botview.count_word(len(team))}个 bot 都没有配置模型密钥")
    warnings: list[str] = []
    if without and len(without) < len(team):
        warnings.append("没有密钥、暂时不能干活的有：" + "、".join(without))
    if not launcher._has_log_query_key(config):
        warnings.append("本机没有日志查询密钥，定位 bot 查不了 SLS")
    if not launcher.has_code_snapshots(config.get("repository_root")):
        warnings.append("没有代码快照，定位 bot 只能依据日志")
    values = config.get("values") or {}
    if not all(str(values.get(name) or "").strip() for name in launcher.DWS_REQUIRED):
        warnings.append("没有配置数仓连接（" + "、".join(launcher.DWS_REQUIRED) + "），定位 bot 查不了数仓副本")
    ways = {botgraph.way_of(node) for node in botgraph.load(config)["nodes"] if botgraph.way_of(node)}
    if not ways:
        # A flow with no way out pushes the two drafts to the two groups, as it always did.
        if any(not str(values.get(name) or "").strip() for name in (config["feedback_webhook_env"], config["deep_webhook_env"])):
            warnings.append("没有配置群机器人地址，裁定结果推不回群")
    else:
        # What the ways out on the flow still need, said by the name of the variable that holds it.
        if "webhook" in ways and not any(str(values.get(env) or "").strip() for env in botgraph.WEBHOOK_ENVS):
            warnings.append(f"没有配置群机器人地址（{botgraph.WEBHOOK_ENVS[0]}），出口「{botview.OUTLET_NAME['webhook']}」送不出去")
        if "gitlab" in ways and not str(values.get(botgitlab.TOKEN_ENV) or "").strip():
            warnings.append(f"没有配置 {botgitlab.TOKEN_ENV}，出口「{botview.OUTLET_NAME['gitlab']}」建不了合并请求")
    return {"ready": not problems, "problems": problems, "warnings": warnings, "push": config["bot_push"]}
