#!/usr/bin/env python3
"""Run one turn of a vendor's agent program for a bot: headless on the command line, or inside a pseudo terminal.

Whose program a bot hands work to follows the vendor of the model it thinks
with (``VENDORS``): Zhipu's GLM goes to ZCode, MiniMax goes to MCode.

For MCode there are two ways. ``run_cli`` runs ``mcode exec`` with no
interface and reads the one JSON line it prints; that is for reading files,
running scripts and answering in words. ``run_tui`` starts the interactive
``mcode --computer-use`` interface in a pseudo terminal of its own, because
computer use is only offered there, and reads the result the interface was
asked to write into ``result.json``.

ZCode offers computer use in a plain prompt as well, so ``run_zcode`` runs one
headless turn and needs no interface to be driven. The turn thinks with the
bot's own model: ``zcode_model_config`` puts the bot's provider, model and key
in the shape of ZCode's provider settings, and the run reads them from a
private file that lives exactly as long as the turn.

None of the functions raises: what went wrong comes back as a Chinese
sentence a bot can act on.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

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


def has_mcode(mcode_bin: str = "") -> bool:
    """Whether this machine has the mcode program a computer-use turn is run through."""
    return bool(_resolve_mcode(mcode_bin))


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


# ------------------------------------------------------------ whose program does the looking, by the vendor of the model

# 一个 bot 用哪家的模型，看屏幕、点窗口就交给那家的程序：智谱 GLM 交给 ZCode，MiniMax 交给 mcode。
# providers 是这家模型在本仓库里的名字；hosts 是它的接口地址里认得出的域名——自己起过别的名字的别名也认得出来。
VENDORS: tuple[dict[str, Any], ...] = (
    {"id": "zcode", "program": "zcode", "providers": ("zhipu", "bigmodel", "bigmodel-api", "zai"), "hosts": ("bigmodel.cn", "z.ai")},
    {"id": "mcode", "program": "mcode", "providers": ("minimax",), "hosts": ("minimaxi.com", "minimax.io", "minimax.chat")},
)
VENDOR_IDS = frozenset(str(vendor["id"]) for vendor in VENDORS)
VENDOR_OFF = "面板里把 HLJ_COMPUTER_USE_VENDOR 设成了 off：这个 bot 不交给任何程序去看屏幕、点窗口。"
# 桌面版 ZCode 自带的命令行：没有单独装 zcode 命令时，找一个能启动它的 Node 直接跑它；机器上一个 Node 都没有时，
# 桌面版自己的程序就是那个 Node——带上 ELECTRON_RUN_AS_NODE=1 它就按 Node 跑，ZCode 自己找不到 Node 时也是这么退的。
ZCODE_CJS = "/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs"
ZCODE_BINARY = "/Applications/ZCode.app/Contents/MacOS/ZCode"
ZCODE_SCRIPTS = (".cjs", ".js", ".mjs")
ZCODE_MISSING = ("这个 bot 用的是智谱 GLM，看屏幕、点窗口要交给 ZCode，可这台机器上没找到 ZCode 命令："
                 "装 ZCode 桌面版（/Applications/ZCode.app），或把 zcode 命令加进 PATH，或在面板里把 HLJ_ZCODE_BIN 指到它。")
# ZCode 的 computer use 不只在它的终端界面里才有：一条无界面的 prompt 同样带着它。所以没有界面要驱动——
# 任务就是一条 prompt，程序退出这一轮就结束，它最后回答的那句就是答复；结果照旧写进 result.json，截图跟着它回来。
ZCODE_CLOSING = (
    "\n\n【收尾要求】事情做完后，把结果写成一个 JSON 对象存到 {result}，例如 "
    "{{\"summary\": \"看到了什么\", \"screenshots\": [\"截图文件的绝对路径\"]}}；写完之后只回复 DONE。"
)
# 交给 ZCode 的那一轮用的是 bot 自己的模型：它的服务商、模型、密钥按 ZCode 服务商配置的写法现写成一份文件，
# 由 ZCODE_PERSONAL_PROVIDER_CONFIG_FILE 指给这一轮，跑完就删。不沿用 ZCode 自己那一份，那里面是别的模型。
ZCODE_PROVIDER = "hlj-bot"
ZCODE_CONFIG_ENV = "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"
# 不经包装脚本、直接跑桌面版自带的命令行时，ZCode 自己找不到内置服务商配置，会立刻退出：把这个位置补给它。
ZCODE_BUILTIN_ENV = "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"
ZCODE_BUILTIN_CONFIG = "/Applications/ZCode.app/Contents/Resources/config/provider/zcode-builtin.json"
_zcode_probed: dict[tuple[str, ...], bool] = {}


def vendor_for(provider: str = "", providers: Mapping[str, Any] | None = None) -> str:
    """Whose program looks at the screen for a model's provider: "zcode" for Zhipu's GLM, "mcode" for MiniMax's;
    "" for any other — no program is registered for it, so there is nothing to drive."""
    name = str(provider or "").strip().lower()
    spec = providers.get(name) if isinstance(providers, dict) else None
    url = str(spec.get("base_url") or "").lower() if isinstance(spec, dict) else ""
    for vendor in VENDORS:
        if name in vendor["providers"] or any(host in url for host in vendor["hosts"]):
            return str(vendor["id"])
    return ""


def _zcode_argv(program: str, node_bin: str = "") -> list[str]:
    """How the ZCode command line is started: the program itself, or — when it is a script — that script run by a Node."""
    program = str(program or "").strip()
    if not program:
        return []
    if not program.lower().endswith(ZCODE_SCRIPTS):
        return [program]
    for node in (str(node_bin or "").strip(), shutil.which("node") or ""):
        if node and Path(node).expanduser().is_file():
            return [node, program]
    return []


def _zcode_nodes(node_bin: str) -> list[str]:
    """Every Node that might start the ZCode CLI, the one named first: then the one on PATH, then where a Node is usually installed."""
    roots = (Path.home() / ".local" / "share" / "zcode-node", Path("/opt/homebrew"), Path("/usr/local"))
    return [str(node_bin or "").strip(), shutil.which("node") or "", *(str(root / "bin" / "node") for root in roots)]


def _zcode_starts(how: Sequence[str]) -> bool:
    """Whether this way of running a script can start the ZCode CLI, asked of each way once: zcode.cjs uses built-ins of its
    own era (node:sqlite). `how` is a Node, or the desktop app's program with what makes it a Node in front of it."""
    known = _zcode_probed.get(tuple(how))
    if known is None:
        try:
            known = subprocess.run([*how, ZCODE_CJS, "--version"], stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            known = False
        _zcode_probed[tuple(how)] = known
    return known


def _zcode_ways(node_bin: str) -> list[list[str]]:
    """Every way the command line inside the desktop app may be run, the one named first: by a Node on this machine, then by
    the desktop app's own program."""
    return [[node] for node in _zcode_nodes(node_bin)] + [["/usr/bin/env", "ELECTRON_RUN_AS_NODE=1", ZCODE_BINARY]]


def _zcode_pinned(program: str) -> bool:
    """Whether a launcher script brings its own provider settings and would set aside the ones a run is started with:
    a shell wrapper that assigns ZCODE_PERSONAL_PROVIDER_CONFIG_FILE does. A turn that is to think with a bot's own
    model must not go through it."""
    try:
        with Path(program).open("rb") as handle:
            head = handle.read(65536)
    except OSError:
        return False
    first = head.split(b"\n", 1)[0]
    if not (first.startswith(b"#!") and b"sh" in first):
        return False
    return f"{ZCODE_CONFIG_ENV}=".encode() in head


def zcode_command(zcode_bin: str = "", node_bin: str = "", bound: bool = False) -> list[str]:
    """The command that starts the ZCode CLI: what was named (HLJ_ZCODE_BIN), then PATH, then the command line inside the
    desktop app, run by the first way that can start it. Empty when there is none on this machine. With `bound` — the
    run is given a model of its own — a launcher that pins its own provider settings is passed over."""
    named = str(zcode_bin or "").strip() or str(os.environ.get("HLJ_ZCODE_BIN") or "").strip()
    if named:
        place = Path(named).expanduser()
        program = str(place) if place.is_file() else shutil.which(named) or ""
        if not program or not (bound and _zcode_pinned(program)):
            return _zcode_argv(program, node_bin)
    found = shutil.which("zcode")
    if found and not (bound and _zcode_pinned(found)):
        return [found]
    if not Path(ZCODE_CJS).is_file():
        return []
    for how in _zcode_ways(node_bin):
        # What is not an assignment ("NAME=value") is a program, and has to be there.
        if all(part and Path(part).expanduser().is_file() for part in how if "=" not in part) and _zcode_starts(how):
            return [*how, ZCODE_CJS]
    return []


def _end(process: "subprocess.Popen[str]") -> None:
    """End a run that has run out of time, with everything it started: its process group first, then the process itself."""
    try:
        if _posix() and hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except OSError:
        pass
    try:
        process.communicate(timeout=10)
    except Exception:  # noqa: BLE001 - a run being ended must not take the turn down with it whatever it leaves behind
        pass


def zcode_model_config(model: str, base_url: str, key: str, name: str = "HLJ bot model") -> dict[str, Any]:
    """ZCode's provider settings for a turn that thinks with a bot's own `model`: answering as an OpenAI-compatible chat
    completion at `base_url`, with the bot's `key`, selected by default. The model is declared able to take pictures:
    ZCode's own rules take them from every glm-5 model, and would drop each screenshot before it reached the model."""
    return {
        "schemaVersion": 1,
        "config": {
            "providerConfigRules": {"providerRules": [{
                "providerId": ZCODE_PROVIDER, "providerName": name,
                "config": {
                    "group": "standard-personal",
                    "access": {"type": "api-key", "apiKey": key},
                    "api": {"type": "openai-chat-completions", "baseUrl": base_url},
                    "personalModelIds": [model],
                },
            }]},
            "modelConfigRules": {
                "providerModelRules": [{
                    "providerId": ZCODE_PROVIDER, "modelId": model,
                    "config": {"enabled": True, "properties": {"inputFormat": {"supportsImage": True}}},
                }],
                "manualProviderModelRules": [],
            },
            "defaultModelSelection": {"providerId": ZCODE_PROVIDER, "modelId": model},
        },
    }


@contextlib.contextmanager
def _zcode_config_file(config: Mapping[str, Any] | None) -> Iterator[str | None]:
    """The file a run reads ZCode's provider settings from: `config` as written for this run alone, in a private place
    — it holds a key. The path; "" when no model is bound; None when the file could not be written. The file is gone
    when the run is over, however it ended."""
    if not config:
        yield ""
        return
    path = ""
    try:
        handle, path = tempfile.mkstemp(prefix="hlj-zcode-", suffix=".json")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(config, stream, ensure_ascii=False)
    except (OSError, TypeError, ValueError):
        # A file that was made but not filled is not left behind either.
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
        yield None
        return
    try:
        yield path
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _zcode_start_env(env: Mapping[str, str] | None, config_file: str) -> dict[str, str] | None:
    """What the ZCode CLI is started with: `env` as given — the parent's own settings when None — and, for a run bound
    to a model, that model's provider settings in place of whatever the CLI would otherwise read, beside the desktop
    app's built-in providers, which it cannot find by itself when it is run without its wrapper."""
    if not config_file:
        return dict(env) if env is not None else None
    start = dict(os.environ if env is None else env)
    start[ZCODE_CONFIG_ENV] = config_file
    if not str(start.get(ZCODE_BUILTIN_ENV) or "").strip() and Path(ZCODE_BUILTIN_CONFIG).is_file():
        start[ZCODE_BUILTIN_ENV] = ZCODE_BUILTIN_CONFIG
    return start


def _zcode_turn(argv: Sequence[str], env: Mapping[str, str] | None, seconds: int, result_file: Path,
                closing: bool) -> dict[str, Any]:
    """The run itself: the ZCode CLI started with `argv` and `env`, waited on for `seconds`, and what it left behind."""
    try:
        process = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=dict(env) if env is not None else None, start_new_session=_posix(),
        )
    except OSError as exc:
        return {"ok": False, "error": f"ZCode 没能启动：{type(exc).__name__}。", "state": ""}
    start = _clock()
    try:
        out, err = process.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        _end(process)
        return {"ok": False, "error": f"ZCode 超过 {seconds} 秒没有返回。", "state": "timeout", "seconds": round(_clock() - start, 1)}
    except Exception as exc:  # a run that breaks must not take the turn down with it
        _end(process)
        return {"ok": False, "error": f"ZCode 运行出错：{type(exc).__name__}。", "state": ""}
    elapsed = round(_clock() - start, 1)
    answer = str(out or "").strip()
    if process.returncode != 0:
        failed: dict[str, Any] = {"ok": False, "error": f"ZCode 退出码为 {process.returncode}，没有跑出结果。", "state": "exited", "seconds": elapsed}
        if str(err or "").strip():
            failed["stderr"] = _tail(err)
        return failed
    value: Any = None
    if closing and result_file.exists():
        try:
            value = json.loads(result_file.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return {"ok": False, "error": "result.json 写出来了，但读不出有效的 JSON。", "state": "done", "seconds": elapsed}
    elif not answer:
        return {"ok": False, "error": "ZCode 没有写出 result.json，也没有回答。" if closing else "ZCode 没有回答。", "state": "exited", "seconds": elapsed}
    return {"ok": True, "state": "done", "result": value, "text": answer, "seconds": elapsed}


def run_zcode(task: str, workdir: str | Path, timeout: int = DEFAULT_TUI_TIMEOUT, command: Sequence[str] = (),
              env: Mapping[str, str] | None = None, closing: bool = True,
              model_config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run one headless ZCode turn in workdir and bring back what it wrote to result.json, and its last words.

    The turn is one prompt with computer use at its disposal; the run is over when the program exits, or when time
    runs out — then it is ended with everything it started, so no helper of its own is left behind. What comes
    back is the content of result.json (`result`, None when it wrote none) beside the answer it printed (`text`).
    With `closing` off — a task that is answered in words — nothing is asked of the end of the turn, and only the
    answer comes back. A run that exits with anything but zero, or writes a result.json that is not JSON, comes
    back as ok False with the reason in Chinese. `env`, when given, is the whole of what the program is started with.
    `model_config`, when given, is ZCode's provider settings for this turn alone (see `zcode_model_config`): they
    are written to a private file and named to the CLI in place of whatever provider settings it would otherwise read.
    """
    argv = [str(part) for part in command if str(part).strip()]
    if not argv:
        return {"ok": False, "error": ZCODE_MISSING, "state": "missing"}
    seconds = _clamp(timeout, DEFAULT_TUI_TIMEOUT)
    work = Path(workdir).expanduser()
    try:
        work.mkdir(parents=True, exist_ok=True)
        result_file = work / "result.json"
        # A result left from an earlier run in the same folder must not be read as this run's answer.
        if result_file.exists():
            result_file.unlink()
    except OSError as exc:
        return {"ok": False, "error": f"工作目录建不了：{type(exc).__name__}。", "state": "error"}
    prompt = str(task or "") + (ZCODE_CLOSING.format(result=str(result_file)) if closing else "")
    argv += ["--cwd", str(work), "--mode", "yolo", "--prompt", prompt]
    with _zcode_config_file(model_config) as config_file:
        if config_file is None:
            return {"ok": False, "error": "ZCode 的模型配置写不出来，这一轮没有跑。", "state": "error"}
        return _zcode_turn(argv, _zcode_start_env(env, config_file), seconds, result_file, closing)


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
