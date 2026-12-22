#!/usr/bin/env python3
"""The panel's hand on an mcode TUI: find one that is already up, start one in a Terminal window when there is none,
type a line into it, and wait for what it writes down.

A TUI is a program that owns a terminal, and the owner wants to see the one that does the rounds. So the panel does
not run one of its own: it asks Terminal to open a window, and later types into that window's tab with Terminal's own
AppleScript (`do script … in tab`), which lands on whatever program is running there — mcode included. Which tab is
the one is told by its tty, the same name `ps` gives the process.

What comes back is a Chinese sentence when something is wrong, never an exception: the page shows it as it is.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Mapping

SESSION_FILE = "mcode-session.json"
# What a TUI may be called: the launcher, and the program it starts.
TUI_NAMES = ("mcode", "minimax-code")
# What a TUI is not: these do not own a terminal for a person to look at.
NOT_TUI = frozenset({"exec", "acp", "app-server", "app", "init", "login", "logout", "update", "provider", "ppt"})
# Interpreters a TUI may be started through.
RUNNERS = frozenset({"node", "nodejs", "bun", "deno"})
DEFAULT_TIMEOUT = 900
# 巡检只管看屏幕、点会话、抄文字，不必用最好的模型。交互式 TUI 没有 effort 参数（只有 mcode exec 有 --effort），
# 而关掉思考的变体 #none-thinking 会被服务端拒掉，所以这里只能挑便宜的一档模型，思考强度用机器的默认。
DEFAULT_MODEL = "minimax/MiniMax-M3.1-Flash"
# 写这个值就是「不挑模型」，用这台机器自己的默认。
MODEL_AS_IS = "default"
OSASCRIPT_TIMEOUT = 30
NO_TERMINAL = "这台机器上没有 Terminal，弹不出 mcode 的窗口。"
NO_OSASCRIPT = "这台机器上没有 osascript，弹不出 mcode 的窗口，也没法往里打字。"
NO_MCODE = "找不到 mcode 命令：在 PATH 里没有它，HLJ_MCODE_BIN 里也没有写。"
NO_WINDOW = "Terminal 没有给出新窗口的 tty，mcode 的窗口没起来。"
NOT_ALLOWED = ("系统没有允许面板控制 Terminal：到「系统设置 → 隐私与安全 → 自动化」里，把启动面板的那个应用对 Terminal 打开。")


def _value(config: Mapping[str, Any], name: str, default: str = "") -> str:
    values = (config or {}).get("values") or {}
    return str(values.get(name) or os.environ.get(name) or default).strip()


def mcode_bin(config: Mapping[str, Any]) -> str:
    """Where the mcode program is: what HLJ_MCODE_BIN names, then PATH. Empty when nowhere."""
    named = _value(config, "HLJ_MCODE_BIN")
    if named:
        found = shutil.which(named) or (str(Path(named).expanduser()) if Path(named).expanduser().is_file() else "")
        if found:
            return found
    return shutil.which("mcode") or ""


def model(config: Mapping[str, Any]) -> str:
    """Which model the round's window runs on: what HLJ_MCODE_MODEL names, else the cheap one. Empty when the home
    asks for the machine's own default."""
    named = _value(config, "HLJ_MCODE_MODEL", DEFAULT_MODEL)
    return "" if named == MODEL_AS_IS else named


def _session_path(config: Mapping[str, Any]) -> Path:
    return Path(config["data_dir"]) / SESSION_FILE


def _is_tui(argv: list[str]) -> bool:
    """Whether a command line is an mcode TUI: mcode itself, or mcode started through an interpreter, and no
    subcommand that runs without a person at the terminal."""
    if not argv:
        return False
    names = {Path(argv[0]).name}
    if len(argv) > 1 and Path(argv[0]).name in RUNNERS:
        names.add(Path(argv[1]).name)
    if not names & set(TUI_NAMES):
        return False
    return not any(token in NOT_TUI for token in argv[1:4])


def parse_ps(text: str) -> list[dict[str, Any]]:
    """The mcode TUIs in what `ps -Ao pid=,tty=,command=` printed: one row each, with the tty it owns."""
    rows: list[dict[str, Any]] = []
    for line in str(text or "").splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid, tty, command = parts[0].strip(), parts[1].strip(), parts[2].strip()
        # 只有握着自己终端的才是 TUI；没有终端的是后台跑的那种。
        if not tty.startswith("ttys"):
            continue
        if not _is_tui(command.split()):
            continue
        try:
            rows.append({"pid": int(pid), "tty": "/dev/" + tty, "command": command})
        except ValueError:
            continue
    return rows


def running(ps: Callable[[], str] | None = None) -> list[dict[str, Any]]:
    """Every mcode TUI on this machine right now. Nothing when `ps` cannot be read."""
    try:
        text = (ps or _ps)()
    except OSError:
        return []
    return parse_ps(text)


def _ps() -> str:
    done = subprocess.run(["ps", "-Ao", "pid=,tty=,command="], capture_output=True, text=True, timeout=15, check=False)
    return done.stdout or ""


def _osascript(lines: list[str], args: list[str] | None = None) -> tuple[bool, str]:
    """Run an AppleScript made of `lines` with `args` as its argv. (ok, what it printed or the reason it did not)."""
    if not shutil.which("osascript"):
        return False, NO_OSASCRIPT
    argv = ["osascript"]
    for line in lines:
        argv += ["-e", line]
    argv += list(args or [])
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=OSASCRIPT_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        return False, "osascript 等 Terminal 回应，等得太久没有回来。"
    except OSError as exc:
        return False, f"osascript 没能启动：{type(exc).__name__}。"
    if done.returncode != 0:
        said = (done.stderr or "").strip()
        if "-1743" in said or "Not authorized" in said or "not allowed" in said.lower():
            return False, NOT_ALLOWED
        return False, f"Terminal 没有照做：{said[:200] or '未知原因'}。"
    return True, (done.stdout or "").strip()


_LIST_TABS = [
    "on run argv",
    '  set out to ""',
    "  set sep to (ASCII character 9)",
    '  tell application "Terminal"',
    "    repeat with w in windows",
    '      set wname to ""',
    "      try",
    "        set wname to (name of w) as text",
    "      end try",
    "      set n to 0",
    "      try",
    "        set n to (count of tabs of w)",
    "      end try",
    "      repeat with i from 1 to n",
    '        set tt to ""',
    "        try",
    "          set tt to (tty of tab i of w) as text",
    "        end try",
    '        set out to out & tt & sep & wname & linefeed',
    "      end repeat",
    "    end repeat",
    "  end tell",
    "  return out",
    "end run",
]

_SEND = [
    "on run argv",
    "  set theText to item 1 of argv",
    "  set theTty to item 2 of argv",
    '  tell application "Terminal"',
    "    repeat with w in windows",
    "      repeat with t in tabs of w",
    "        try",
    "          if (tty of t) is theTty then",
    "            do script theText in t",
    '            return "sent"',
    "          end if",
    "        end try",
    "      end repeat",
    "    end repeat",
    "  end tell",
    '  return "not found"',
    "end run",
]

_OPEN = [
    "on run argv",
    '  tell application "Terminal"',
    "    set t to do script (item 1 of argv)",
    "    delay 0.8",
    "    try",
    "      return (tty of t) as text",
    "    on error",
    '      return ""',
    "    end try",
    "  end tell",
    "end run",
]


def tabs() -> dict[str, str]:
    """Which Terminal tab owns which tty, by window name. Empty when Terminal cannot be asked."""
    ok, said = _osascript(_LIST_TABS)
    if not ok:
        return {}
    found: dict[str, str] = {}
    for line in said.splitlines():
        tty, _, name = line.partition("\t")
        tty = tty.strip()
        if tty.startswith("/dev/ttys"):
            found[tty] = name.strip()
    return found


def remembered(config: Mapping[str, Any]) -> str:
    """The tty the panel started its mcode window on, when it started one."""
    try:
        doc = json.loads(_session_path(config).read_text("utf-8"))
    except (OSError, ValueError):
        return ""
    return str(doc.get("tty") or "") if isinstance(doc, dict) else ""


def remember(config: Mapping[str, Any], tty: str, pid: int = 0) -> None:
    """Keep the tty of the mcode window the rounds go through."""
    try:
        _session_path(config).write_text(json.dumps({"tty": tty, "pid": int(pid or 0), "at": time.time()}, ensure_ascii=False), "utf-8")
    except OSError:
        pass


def state(config: Mapping[str, Any]) -> dict[str, Any]:
    """For the page: whether an mcode TUI is up, which one the rounds would use, and what its window is called."""
    rows = running()
    mine = remembered(config)
    row = next((entry for entry in rows if entry["tty"] == mine), None) or (rows[0] if rows else None)
    window = tabs().get(row["tty"], "") if row else ""
    return {
        "ok": True,
        "state": "running" if row else "none",
        "tty": row["tty"] if row else "",
        "pid": row["pid"] if row else 0,
        "window": window,
        "mine": bool(row and row["tty"] == mine),
        "count": len(rows),
        "bin": mcode_bin(config),
    }


def ensure(config: Mapping[str, Any], workdir: str | Path, prompt: str = "", ps: Callable[[], str] | None = None) -> dict[str, Any]:
    """The mcode TUI the round goes through: the one the panel started, else one that is already up, else a new
    Terminal window. Says which of the three it was.

    A window that is opened is started with `prompt` as its first task — the interface takes no task prompt of its own
    and will not start without one — and `prompted` says the round was given there; a TUI that was already up is left
    for `send` to type into."""
    rows = running(ps)
    mine = remembered(config)
    row = next((entry for entry in rows if entry["tty"] == mine), None)
    if row:
        return {"ok": True, "tty": row["tty"], "pid": row["pid"], "started": False, "reused": True, "own": True, "prompted": False}
    # 只有带着电脑操控起来的 TUI 才接得住一轮巡检；主人自己开着的会话不去打扰——它点不了屏幕，
    # 巡检的要求打进去也做不成。同有好几个时，用最新起来的那个。
    row = next((entry for entry in sorted(rows, key=lambda entry: entry["pid"], reverse=True)
                if "--computer-use" in entry["command"].split()), None)
    if row:
        remember(config, row["tty"], row["pid"])
        return {"ok": True, "tty": row["tty"], "pid": row["pid"], "started": False, "reused": True, "own": False, "prompted": False}
    executable = mcode_bin(config)
    if not executable:
        return {"ok": False, "error": NO_MCODE}
    work = Path(workdir).expanduser()
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "error": f"工作目录建不了：{type(exc).__name__}。"}
    command = "cd " + shlex.quote(str(work)) + " && exec " + shlex.quote(executable) + " --computer-use"
    chosen = model(config)
    if chosen:
        command += " --model " + shlex.quote(chosen)
    first = " ".join(str(prompt or "").split())
    if first:
        command += " " + shlex.quote(first)
    ok, said = _osascript(_OPEN, [command])
    if not ok:
        return {"ok": False, "error": said}
    if not said.startswith("/dev/ttys"):
        return {"ok": False, "error": NO_WINDOW}
    # 新窗口里的 mcode 要一会儿才起来；等它握住终端，再把这一轮交给它。
    deadline = time.time() + 30
    while time.time() < deadline:
        row = next((entry for entry in running(ps) if entry["tty"] == said), None)
        if row:
            remember(config, said, row["pid"])
            return {"ok": True, "tty": said, "pid": row["pid"], "started": True, "reused": False, "own": True,
                    "prompted": bool(first)}
        time.sleep(1)
    return {"ok": False, "error": "Terminal 的窗口开出来了，里面却没有 mcode 起来。"}


def send(tty: str, text: str, ps: Callable[[], str] | None = None) -> dict[str, Any]:
    """Type one line into the mcode TUI on `tty` and press return. Refused when no mcode TUI is on that tty:
    typed into a plain shell the line would be run as a command."""
    if not tty:
        return {"ok": False, "error": "没有可用的 mcode 窗口。"}
    if not any(entry["tty"] == tty for entry in running(ps)):
        return {"ok": False, "error": f"{tty} 上已经没有 mcode 在跑了。"}
    line = " ".join(str(text or "").split())
    if not line:
        return {"ok": False, "error": "没有要交给 mcode 的话。"}
    ok, said = _osascript(_SEND, [line, tty])
    if not ok:
        return {"ok": False, "error": said}
    if said != "sent":
        return {"ok": False, "error": f"Terminal 里找不到 {tty} 这个窗口。"}
    return {"ok": True}


def wait_result(path: str | Path, round_id: str, timeout: int = DEFAULT_TIMEOUT, alive: Callable[[], bool] | None = None,
                sleep: Callable[[float], None] = time.sleep, poll: float = 2.0) -> dict[str, Any]:
    """Wait for the JSON the round writes to `path`: the one whose `round` is `round_id`. A file that is there but
    is not that — half written, or someone else's — is waited for; one that stays wrong for half a minute is given up on."""
    file = Path(path)
    deadline = time.time() + max(30, int(timeout))
    wrong_since = 0.0
    while True:
        if file.exists():
            try:
                doc = json.loads(file.read_text("utf-8"))
            except (OSError, ValueError):
                doc = None
            if isinstance(doc, dict) and str(doc.get("round") or "") == round_id:
                return {"ok": True, "result": doc}
            wrong_since = wrong_since or time.time()
            if time.time() - wrong_since > 30:
                return {"ok": False, "error": f"{file.name} 写出来了，但读不出这一轮的结果。"}
        if alive is not None and not alive():
            return {"ok": False, "error": "mcode 的界面退出了，没有写出结果。"}
        if time.time() >= deadline:
            return {"ok": False, "error": f"等了 {int(timeout)} 秒，mcode 还没有写出结果。"}
        sleep(poll)


def timeout(config: Mapping[str, Any]) -> int:
    """How long a round may take, from HLJ_MCODE_TIMEOUT; the factory one when it is not a number in range."""
    raw = _value(config, "HLJ_MCODE_TIMEOUT")
    try:
        seconds = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return max(60, min(seconds, 3600)) if seconds > 0 else DEFAULT_TIMEOUT
