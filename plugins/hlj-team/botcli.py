#!/usr/bin/env python3
"""Run one MCode turn for a bot: headless on the command line, or inside a pseudo terminal.

Two ways a bot hands work to MCode. ``run_cli`` runs ``mcode exec`` with no
interface and reads the one JSON line it prints; that is for reading files,
running scripts and answering in words. ``run_tui`` starts the interactive
``mcode --computer-use`` interface in a pseudo terminal of its own, because
computer use is only offered there, and reads the result the interface was
asked to write into ``result.json``. Neither function raises: what went wrong
comes back as a Chinese sentence a bot can act on.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

try:  # A pseudo terminal exists on POSIX only; elsewhere run_tui says it cannot be used.
    import fcntl
    import pty
    import struct
    import termios
except ImportError:  # pragma: no cover - only reached on a system without a pseudo terminal
    fcntl = pty = struct = termios = None  # type: ignore[assignment]

DEFAULT_CLI_TIMEOUT = 300
DEFAULT_TUI_TIMEOUT = 420
MIN_TIMEOUT = 30
MAX_TIMEOUT = 1800
# How much of what a failed run said on stderr is worth carrying back.
STDERR_TAIL = 400
# What the interface is always told to do at the end, on top of the task it was given.
TUI_CLOSING = (
    "\n\n【收尾要求】事情做完后，把结果写成一个 JSON 对象存到 {result}，例如 "
    "{{\"summary\": \"看到了什么\", \"screenshots\": [\"截图文件的绝对路径\"]}}；"
    "写完之后就结束这一轮，不要再做别的事。"
)


def _clamp(value: Any, default: int) -> int:
    """How long a run may take: a number of seconds no caller can push past the limits."""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        seconds = default
    return max(MIN_TIMEOUT, min(seconds, MAX_TIMEOUT))


def _tail(text: Any) -> str:
    """The end of what a run printed on stderr, no longer than what is kept."""
    return str(text or "")[-STDERR_TAIL:]


def _resolve_mcode(mcode_bin: str = "") -> str:
    """Where the mcode program is: what was named, then the environment, then PATH. Empty when nowhere."""
    for name in (str(mcode_bin or "").strip(), str(os.environ.get("HLJ_MCODE_BIN") or "").strip()):
        if not name:
            continue
        candidate = Path(name).expanduser()
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(name)
        if found:
            return found
    return shutil.which("mcode") or ""


def _parse_result(text: str) -> dict[str, Any] | None:
    """The exec result JSON mcode printed, or None when there is none to read."""
    stripped = str(text or "").strip()
    start = stripped.find("{")
    if start < 0:
        return None
    try:
        value, _end = json.JSONDecoder().raw_decode(stripped, start)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def run_cli(task: str, workdir: str | Path, timeout: int = DEFAULT_CLI_TIMEOUT, mcode_bin: str = "") -> dict[str, Any]:
    """Run one headless MCode turn in workdir and bring back its answer.

    The answer is the final text of the exec result JSON. Anything else that
    can end the run (exit code, unreadable output, a status other than
    succeeded, the clock) comes back as ok False with the reason in Chinese.
    """
    executable = _resolve_mcode(mcode_bin)
    if not executable:
        return {"ok": False, "error": "找不到 mcode CLI。", "status": ""}
    seconds = _clamp(timeout, DEFAULT_CLI_TIMEOUT)
    work = Path(workdir).expanduser()
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "error": f"工作目录建不了：{type(exc).__name__}。", "status": ""}
    argv = [
        executable, "exec", "--cwd", str(work), "--output-format", "json",
        "--permission", "full", "--prompt-mode", "work", "--timeout", f"{seconds}s", str(task or ""),
    ]
    try:
        done = subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=seconds + 60, check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"mcode 超过 {seconds} 秒没有返回。", "status": "timeout"}
    except OSError as exc:
        return {"ok": False, "error": f"mcode 没能启动：{type(exc).__name__}。", "status": ""}
    except Exception as exc:  # a run that breaks must not take the turn down with it
        return {"ok": False, "error": f"mcode 运行出错：{type(exc).__name__}。", "status": ""}
    stderr = _tail(done.stderr)
    value = _parse_result(done.stdout)
    status = str((value or {}).get("status") or "")
    if done.returncode != 0:
        result: dict[str, Any] = {"ok": False, "error": f"mcode 退出码为 {done.returncode}，没有跑出结果。", "status": status}
    elif value is None:
        result = {"ok": False, "error": "mcode 的输出不是能读的 JSON，拿不到结果。", "status": status}
    elif status != "succeeded":
        result = {"ok": False, "error": f"mcode 的任务状态是 {status or '未知'}，没有完成。", "status": status}
    else:
        return {"ok": True, "status": status, "output": str(value.get("output") or "")}
    if stderr:
        result["stderr"] = stderr
    return result


# ------------------------------------------------------------ the computer-use interface in a pseudo terminal


def _posix() -> bool:
    """Whether this system has the pseudo terminal computer use is driven through."""
    return os.name == "posix" and pty is not None and fcntl is not None and termios is not None


def _clock() -> float:
    return time.monotonic()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _spawn(work: Path, argv: list[str]) -> tuple[int, int]:
    """Start argv in a pseudo terminal of its own: (child pid, master fd).

    Replaced in tests, so no test ever starts a real interface or touches a screen.
    """
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.chdir(str(work))
            os.environ["TERM"] = "xterm-256color"
            os.execvp(argv[0], argv)
        finally:  # only reached when exec failed: the child leaves without running the parent's code
            os._exit(127)
    return pid, fd


def _set_winsize(fd: int) -> None:
    """A screen roomy enough for a full page: 40 lines by 120 columns."""
    if fcntl is None or termios is None or struct is None:
        return
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
    except OSError:
        pass


def _read_ready(fd: int, wait: float = 1.0) -> bytes | None:
    """What the terminal wrote within wait seconds: bytes, b'' at its end, None when it stayed quiet."""
    try:
        ready, _, _ = select.select([fd], [], [], wait)
    except (OSError, ValueError):
        return b""
    if not ready:
        return None
    try:
        chunk = os.read(fd, 65536)
    except OSError:
        return b""
    return chunk or b""


def _exited(pid: int) -> bool:
    """Whether the child has ended; a reaped or vanished child is over, not something to signal."""
    try:
        gone, _code = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return True
    except OSError:
        return False
    return gone == pid


def _send_key(fd: int, data: bytes) -> None:
    try:
        os.write(fd, data)
    except OSError:
        pass


def _signal(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except OSError:
        pass


def _stop(pid: int, fd: int) -> None:
    """End the interface the way a person would: two interrupts, then terminate, then kill."""
    _sleep(2)
    for _ in range(2):
        _send_key(fd, b"\x03")
        _sleep(1)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if _exited(pid):
            break
        _signal(pid, sig)
        _sleep(1)
    for _ in range(10):
        if _exited(pid):
            break
        _sleep(0.2)
    try:
        os.close(fd)
    except OSError:
        pass


def run_tui(task: str, workdir: str | Path, timeout: int = DEFAULT_TUI_TIMEOUT, mcode_bin: str = "") -> dict[str, Any]:
    """Drive one computer-use turn of the mcode TUI and bring back what it wrote to result.json.

    The interface needs a terminal, so it runs in a pseudo terminal beside the
    work directory; what the screen shows is kept in tui.log there. The run is
    over when result.json appears, the interface exits, or time runs out; the
    interface is then interrupted and terminated so no process is left behind.
    """
    if not _posix():
        return {"ok": False, "error": "当前系统不支持伪终端，跑不了电脑操控。", "state": "unsupported"}
    executable = _resolve_mcode(mcode_bin)
    if not executable:
        return {"ok": False, "error": "找不到 mcode CLI。", "state": "missing"}
    seconds = _clamp(timeout, DEFAULT_TUI_TIMEOUT)
    work = Path(workdir).expanduser()
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"ok": False, "error": f"工作目录建不了：{type(exc).__name__}。", "state": "error"}
    result_file = work / "result.json"
    try:
        # A result left from an earlier run in the same folder must not be read as this run's answer.
        if result_file.exists():
            result_file.unlink()
        log = (work / "tui.log").open("wb")
    except OSError as exc:
        return {"ok": False, "error": f"工作目录写不了：{type(exc).__name__}。", "state": "error"}
    prompt = str(task or "") + TUI_CLOSING.format(result=str(result_file))
    pid, fd = 0, -1
    state, error, start = "error", "", _clock()
    try:
        pid, fd = _spawn(work, [executable, "--computer-use", prompt])
        _set_winsize(fd)
        state = "timeout"
        while _clock() - start < seconds:
            chunk = _read_ready(fd, 1.0)
            if chunk is None:
                pass
            elif not chunk:
                state = "eof"
                break
            else:
                log.write(chunk)
                log.flush()
            if result_file.exists():
                state = "done"
                break
            if _exited(pid):
                state = "exited"
                break
    except Exception as exc:  # nothing here may escape: the turn needs an answer it can read
        state, error = "error", f"mcode 的界面没能跑起来：{type(exc).__name__}。"
    finally:
        try:
            log.close()
        except OSError:
            pass
        if pid and fd >= 0:
            try:
                _stop(pid, fd)
            except Exception:
                pass
    elapsed = round(_clock() - start, 1)
    if state == "done":
        try:
            value = json.loads(result_file.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return {"ok": False, "error": "result.json 写出来了，但读不出有效的 JSON。", "state": "done", "seconds": elapsed}
        return {"ok": True, "state": "done", "result": value, "seconds": elapsed}
    if state == "timeout":
        return {"ok": False, "error": f"等了 {seconds} 秒，界面上还没有写出 result.json。", "state": "timeout", "seconds": elapsed}
    if state in ("eof", "exited"):
        return {"ok": False, "error": "mcode 的界面提前退出了，没有写出 result.json。", "state": state, "seconds": elapsed}
    return {"ok": False, "error": error or "mcode 的界面没有写出 result.json。", "state": state, "seconds": elapsed}
