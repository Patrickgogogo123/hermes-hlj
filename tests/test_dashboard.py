#!/usr/bin/env python3
"""The panel shows the team and takes the owner's words to a bot; nothing else can start a turn."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing, suppress
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))


def load(relative: str) -> types.ModuleType:
    """Import a script from this repository under a throwaway module name."""
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_test_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


dashboard = load("plugins/hlj-team/dashboard.py")
launcher, botstore, bothost = dashboard.launcher, dashboard.botstore, dashboard.bothost
store = load("plugins/hlj-team/store.py")
# The flow engine is the one the panel reaches for, under its own name: a panel call and a test call must move the same item.
botflow = importlib.import_module("botflow")

# A Worker that behaves like the real one as far as the task record goes, and does nothing else.
STUB_WORKER = r'''import json, os, sys, time
from pathlib import Path

def arg(name):
    return sys.argv[sys.argv.index(name) + 1]

sys.path.insert(0, arg("--plugin-dir"))
import store

db, task_id, op = arg("--db"), arg("--task-id"), arg("--operation-id")
task = store.claim_task(db, task_id, op)
if task is None:
    raise SystemExit(1)
workdir = Path(arg("--work-root")) / task_id
workdir.mkdir(parents=True, exist_ok=True)
(workdir / "argv.json").write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
store.update_progress(db, task_id, op, "sls_query", "桩 Worker 正在查询日志")
if os.environ.get("STUB_MODE") == "hang":
    time.sleep(120)
store.update_progress(db, task_id, op, "validating", "正在校验 Worker 的结论、证据和发布格式")
store.complete_task(db, task_id, op, "===FEEDBACK===\n桩结论\n===REPORT===\n桩报告", "桩结论", "stub-session")
'''

# A turn runner that behaves like the real one as far as the store goes, and does nothing else.
STUB_RUNNER = r'''import os, sys, time
from pathlib import Path

def arg(name):
    return sys.argv[sys.argv.index(name) + 1]

sys.path.insert(0, os.environ["HLJ_TEST_PLUGIN_DIR"])
import bothost, botstore

config = bothost.bot_config(Path(arg("--home")))
db, turn_id = config["bots_db"], arg("--turn")
turn = botstore.claim_turn(db, turn_id, os.getpid())
if turn is None:
    raise SystemExit(1)
botstore.count_step(db, turn_id)
botstore.append(db, turn["chat_id"], "tool_call", None, {"name": "stub", "label": "桩回合正在干活", "state": "completed", "ms": 5}, turn_id)
mode = os.environ.get("STUB_MODE")
if mode == "hang":
    time.sleep(120)
if mode == "crash":
    os._exit(3)
botstore.append(db, turn["chat_id"], "message", "bot", {"text": "桩回合答复"}, turn_id)
botstore.finish_turn(db, turn_id, "done")
'''

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
IDENTITY = {"platform": "panel", "chat_id": "panel", "chat_type": "dm", "user_id": "测试"}
QUESTION = {"question": "订单 C33012184nODXv2 付款失败", "task_type": "debug", "environment": "prod", "service": "order", "keyword": "C33012184nODXv2", "minutes": 60, "limit": 20}
# The five bots that were the whole team before there was a fixer; the team and the flow as they ship now.
TEAM = ["m4", "qwen", "ds", "glm", "glm54"]
SHIPPED = [*TEAM, "fixer", "outwebhook", "outgitlab", "outspec"]
SHIPPED_ROLES = ["intake", "locator", "locator", "locator", "judge", "fixer", "outlet", "outlet", "outlet"]
SHIPPED_LINES = [("m4", "qwen"), ("m4", "ds"), ("m4", "glm"), ("qwen", "glm54"), ("ds", "glm54"), ("glm", "glm54")]
DRAWN_LINES = [*SHIPPED_LINES, ("glm54", "fixer"), ("glm54", "outwebhook"), ("glm54", "outspec"), ("glm54", "outgitlab"), ("fixer", "outgitlab")]
STARTED = lambda config, turn_id: {"ok": True, "turn_id": turn_id}  # noqa: E731 - what starting a turn answers when it starts
# What this machine has configured must not colour a test: a home of the test's own is all it sees.
SETTINGS = (
    "ZHIPU_API_KEY", "MINIMAX_API_KEY", "DASHSCOPE_API_KEY", "HLJ_BOT_PUSH", "HLJ_FEEDBACK_WEBHOOK_URL", "HLJ_DEEP_WEBHOOK_URL",
    "GITLAB_TOKEN", "HLJ_GITLAB_HOST", "HLJ_GITLAB_API",
)


def multipart(files: list[tuple[str, str, bytes]]) -> tuple[bytes, str]:
    boundary = "hlj-panel-7d1a4c9e5b3f"
    body = bytearray()
    for name, filename, payload in files:
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode("utf-8") + payload + b"\r\n"
    body += f"--{boundary}--\r\n".encode("utf-8")
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def wait_until(condition: Callable[[], Any], timeout: float = 20.0) -> Any:
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.1)
    return condition()


class Panel:
    """The panel served from a home directory of the test's own, on a port of its own."""

    def __init__(self, home: Path, demo: bool = False) -> None:
        self.home = home
        dashboard.HOME, dashboard.DEMO, dashboard.DEMO_DB = home, demo, None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        self.port = self.server.server_address[1]
        dashboard.PORT = self.port
        self.origin = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def raw(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, Any]:
        request = urllib.request.Request(self.origin + urllib.parse.quote(path, safe="/?=&%"), data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            return error.code, error.read(), error.headers

    def call(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
        status, payload, _ = self.raw(method, path, body, headers)
        return status, json.loads(payload.decode("utf-8"))

    def get(self, path: str) -> tuple[int, Any]:
        return self.call("GET", path)

    def post(self, path: str, payload: Any = None, marker: bool = True, origin: str | None = "", raw: bytes | None = None, content_type: str = "application/json") -> tuple[int, Any]:
        headers = {"Content-Type": content_type}
        if marker:
            headers[dashboard.MARKER] = "1"
        if origin is not None:
            headers["Origin"] = origin or self.origin
        body = raw if raw is not None else json.dumps(payload).encode("utf-8")
        return self.call("POST", path, body, headers)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        dashboard.DEMO, dashboard.SNAPSHOT = False, False
        if dashboard.DEMO_DB is not None:
            shutil.rmtree(dashboard.DEMO_DB.parent, ignore_errors=True)
            dashboard.DEMO_DB = None


class Home:
    """A home directory with a stub Worker and a stub turn runner in place of the real ones, and nothing configured."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="hlj-panel-")
        self.root = Path(self._tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.stub = self.root / "stub_worker.py"
        self.stub.write_text(STUB_WORKER, encoding="utf-8")
        self.runner = self.root / "stub_runner.py"
        self.runner.write_text(STUB_RUNNER, encoding="utf-8")
        self.config = launcher.worker_config(self.home)
        launcher.ensure_dirs(self.config)

    @property
    def bots_db(self) -> Path:
        return bothost.bot_config(self.home)["bots_db"]

    def bot_config(self) -> dict[str, Any]:
        return bothost.bot_config(self.home)

    def item(self, title: str, description: str = "", **context: Any) -> dict[str, Any]:
        return botstore.create_item(self.bots_db, "m4", "home-m4", title, description=description, made_by="bot", context=context)

    def turn(self, turn_id: str) -> dict[str, Any] | None:
        return botstore.turn(self.bots_db, turn_id)

    def close(self) -> None:
        # A test that leaves something hanging must not leave its processes behind.
        bots_db = self.bots_db
        if bots_db.exists():
            for row in botstore.turns(bots_db):
                pid = row.get("pid")
                if pid and launcher.alive(pid):
                    with suppress(OSError):
                        os.killpg(int(pid), signal.SIGKILL)
        for pid_file in sorted((self.home / "hlj-team" / "logs").glob("*.pid")):
            pid = launcher._supervisor_pid(self.config, pid_file.stem)
            if pid and launcher.alive(pid):
                with suppress(OSError):
                    os.killpg(pid, signal.SIGKILL)
        for child in list(dashboard.launcher._CHILDREN.values()):
            with suppress(OSError):
                child.kill()
            with suppress(subprocess.TimeoutExpired):
                child.wait(timeout=5)
        dashboard.launcher._CHILDREN.clear()
        time.sleep(0.2)
        self._tmp.cleanup()


def count(path: Path, sql: str) -> int:
    """Rows a query finds, with the connection shut behind it."""
    if not path.exists():
        return 0
    with closing(sqlite3.connect(str(path))) as conn:
        return conn.execute(sql).fetchone()[0]


class PanelCase(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = (dashboard.HOME, dashboard.DEMO, dashboard.PORT, dashboard.DEMO_DB, dashboard.SNAPSHOT)
        self.addCleanup(self._restore)
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in SETTINGS:
            os.environ.pop(name, None)
        self.home = Home()
        self.addCleanup(self.home.close)

    def _restore(self) -> None:
        dashboard.HOME, dashboard.DEMO, dashboard.PORT, dashboard.DEMO_DB, dashboard.SNAPSHOT = self._saved

    def use_panel(self, demo: bool = False) -> Panel:
        panel = Panel(self.home.home, demo)
        self.addCleanup(panel.close)
        return panel

    def use_stub_worker(self) -> None:
        patcher = mock.patch.dict(os.environ, {"HLJ_WORKER_SCRIPT": str(self.home.stub), "HLJ_MAX_RESTARTS": "0", "HLJ_RESTART_DELAY": "0.2"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def use_stub_runner(self, mode: str = "") -> None:
        patcher = mock.patch.dict(os.environ, {"HLJ_BOT_RUNNER_SCRIPT": str(self.home.runner), "HLJ_TEST_PLUGIN_DIR": str(ROOT / "plugins" / "hlj-team"), "STUB_MODE": mode})
        patcher.start()
        self.addCleanup(patcher.stop)


class PageTest(PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def page(self) -> str:
        with urllib.request.urlopen(self.panel.origin + "/", timeout=10) as response:
            page = response.read().decode("utf-8")
            policy = response.headers.get("Content-Security-Policy") or ""
            self.nosniff = response.headers.get("X-Content-Type-Options")
        self.policy = policy
        return page

    def test_the_page_is_one_file_that_loads_nothing_from_elsewhere(self) -> None:
        page = self.page()
        self.assertIn("frame-ancestors 'none'", self.policy)
        self.assertIn("connect-src 'self'", self.policy)
        self.assertIn("img-src 'self' data:", self.policy)
        self.assertEqual(self.nosniff, "nosniff")
        self.assertIn(dashboard.MARKER, page)
        self.assertIn("data-zcode-design", page)
        # One script, no picture, no font, no address, nothing that names this machine.
        self.assertEqual(page.count("<script"), 1)
        for absent in ("<script src=", "<link ", "https://", "http://", "/Users/", "/home/", str(Path.home()), "/api/tasks"):
            self.assertNotIn(absent, page)
        # Icons are drawn, never taken from the emoji set.
        self.assertEqual(re.findall(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]", page), [])

    def test_the_page_script_parses(self) -> None:
        # One stray bracket and the whole page sits still on 「连接中」.
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        script = re.search(r"<script>(.*?)</script>", self.page(), re.S).group(1)
        checked = subprocess.run(["node", "--check", "-"], input=script, text=True, capture_output=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_every_call_carries_the_panels_marker_even_with_headers_of_its_own(self) -> None:
        # A call that brought its own headers once replaced the marker with them, and every button on
        # the page that changed anything was refused with 403.
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        script = re.search(r"<script>(.*?)</script>", self.page(), re.S).group(1)
        api = re.search(r"^const api=.*$", script, re.M).group(0)
        check = (
            "let seen = null;"
            "global.fetch = async (url, options) => { seen = options; return { ok: true, json: async () => ({ ok: true }) }; };\n"
            + api
            + "\n(async () => {"
            "  await api('/api/state');"
            "  if (seen.headers['X-HLJ-Panel'] !== '1' || seen.cache !== 'no-store') throw new Error('a read lost its marker');"
            "  await api('/api/x', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });"
            "  if (seen.headers['X-HLJ-Panel'] !== '1' || seen.headers['Content-Type'] !== 'application/json' || seen.method !== 'POST') throw new Error('a write lost its marker');"
            "})().catch((error) => { console.error(error.message); process.exit(1); });\n"
        )
        checked = subprocess.run(["node", "-"], input=check, text=True, capture_output=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_the_api_answers_json_that_is_never_cached(self) -> None:
        with urllib.request.urlopen(self.panel.origin + "/api/state", timeout=10) as response:
            self.assertTrue(response.headers.get_content_type().startswith("application/json"))
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(self.panel.get("/api/nothing")[0], 404)


class SideTest(PanelCase):
    """The side of the page: the team, what needs the owner, and one bot's own panel."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def test_an_empty_home_is_empty_not_an_error(self) -> None:
        code, state = self.panel.get("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual([bot["id"] for bot in state["bots"]], [*TEAM, "fixer"])
        self.assertTrue(all((bot["status"], bot["place"], bot["needs_you"], bot["line"]) == ("idle", None, 0, bot["purpose"]) for bot in state["bots"]))
        self.assertEqual((state["items"], state["counts"]), ([], {"needs_you": 0, "working": 0, "waiting": 0, "planned": 0}))
        self.assertEqual(state["source"], {"kind": "live", "home": str(self.home.home)})
        self.assertEqual(state["bots"][0]["avatar_src"], "/api/avatars/m4")
        # Nothing is configured here: the page says so by name, and a push waits for the owner's word.
        self.assertEqual(set(state["ready"]), {"ready", "problems", "warnings", "push"})
        self.assertEqual((state["ready"]["ready"], state["ready"]["problems"], state["ready"]["push"]), (False, ["六个 bot 都没有配置模型密钥"], "ask"))
        self.assertTrue(any("代码快照" in warning for warning in state["ready"]["warnings"]))
        self.assertTrue(any("群机器人地址" in warning for warning in state["ready"]["warnings"]))
        # A bot's chat opens empty before anything was ever said in it.
        code, chat = self.panel.get("/api/chats/home-m4")
        self.assertEqual((code, chat["blocks"], chat["live_turn"]), (200, [], None))
        self.assertEqual((chat["chat"]["id"], chat["chat"]["unread"], chat["bot"]["name"], chat["avatar_src"]), ("home-m4", 0, "采集", "/api/avatars/m4"))
        code, health = self.panel.get("/api/health")
        self.assertEqual((code, health["ok"], health["source"], health["home"]), (200, True, "live", str(self.home.home)))

    def test_a_turn_whose_process_is_gone_is_closed_on_the_next_read(self) -> None:
        self.panel.get("/api/state")
        turn = botstore.create_turn(self.home.bots_db, "home-ds", "ds", "talk")
        botstore.claim_turn(self.home.bots_db, turn["id"], 999_999_999)
        botstore.count_step(self.home.bots_db, turn["id"])
        # A chat on its own only reports what is alive; the overview is what closes the rest.
        self.assertIsNone(self.panel.get("/api/chats/home-ds")[1]["live_turn"])
        state = self.panel.get("/api/state")[1]
        self.assertEqual((self.home.turn(turn["id"])["status"], self.home.turn(turn["id"])["error_code"]), ("interrupted", "BOT_CRASHED"))
        ds = next(bot for bot in state["bots"] if bot["id"] == "ds")
        self.assertEqual((ds["status"], ds["line"]), ("failed", "上一轮没有完成"))
        last = self.panel.get("/api/chats/home-ds")[1]["blocks"][-1]
        self.assertEqual((last["label"], last["status"], last["error_message"]), ("0 秒后中断", "interrupted", "进程中途退出"))

    def test_one_bots_side_panel_and_nothing_more_than_the_page_may_know(self) -> None:
        bothost.ensure(self.home.bot_config())
        self.home.item("付款页提示开户行不存在")
        botstore.put_automation(self.home.bots_db, "scan", "m4", "扫群", 120, "09:00", "21:00", "扫一下两个群", enabled=False)
        code, view = self.panel.get("/api/bots/m4")
        self.assertEqual((code, view["bot"]["name"], view["bot"]["role"], view["bot"]["model"]), (200, "采集", "intake", "MiniMax-M4"))
        # The key is named, and whether it is there; its value never leaves the process.
        self.assertEqual(set(view["bot"]), {"id", "name", "role", "model", "provider", "color", "avatar", "purpose", "soul", "home", "key_name", "has_key", "types"})
        # Which kinds of item it takes is said too: nothing for a bot that takes them all, the kinds for one that takes some.
        self.assertEqual((view["bot"]["types"], self.panel.get("/api/bots/fixer")[1]["bot"]["types"]), ([], ["debug"]))
        self.assertEqual((view["bot"]["key_name"], view["bot"]["has_key"], view["bot"]["home"]), ("MINIMAX_API_KEY", False, str(Path(self.home.bot_config()["bots_root"]) / "m4")))
        self.assertIn("## How I work", view["bot"]["soul"])
        self.assertEqual([(chat["id"], chat["kind"]) for chat in view["chats"]], [("home-m4", "home")])
        self.assertEqual((view["home"]["headline"], [section["key"] for section in view["home"]["sections"]]), ("空闲", ["needs_you", "working", "waiting", "planned"]))
        self.assertEqual([row["number"] for section in view["home"]["sections"] for row in section["items"]], [1])
        automation = view["home"]["automations"][0]
        self.assertEqual((automation["label"], automation["every_minutes"], automation["enabled"], automation["next_clock"]), ("扫群", 120, False, ""))
        for path in ("/api/bots/nobody", "/api/chats/nobody", "/api/items/99", "/api/items/x"):
            code, missing = self.panel.get(path)
            self.assertEqual(code, 404, path)
            self.assertIn("error", missing)


class AvatarTest(PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def test_a_bot_wears_its_models_vendors_mark_and_a_picture_is_served_as_itself(self) -> None:
        code, body, headers = self.panel.raw("GET", "/api/avatars/m4")
        self.assertEqual((code, headers.get("Content-Type")), (200, "image/svg+xml"))
        # M4 runs MiniMax-M4: it wears MiniMax's mark on a white tile, and no initial any more.
        self.assertIn(b"hlj-minimax-0", body)
        self.assertIn(b'fill="#ffffff"', body)
        self.assertNotIn(b"<text", body)
        # A picture opened on its own must not be able to run anything there.
        self.assertEqual(headers.get("Content-Security-Policy"), "default-src 'none'; style-src 'unsafe-inline'")
        assets = Path(self.home.bot_config()["bots_root"]) / "assets"
        assets.mkdir(parents=True)
        (assets / "m4.png").write_bytes(PNG)
        code, body, headers = self.panel.raw("GET", "/api/avatars/m4")
        self.assertEqual((code, body, headers.get("Content-Type")), (200, PNG, "image/png"))
        self.assertEqual(self.panel.get("/api/avatars/nobody")[0], 404)

    def test_a_bot_whose_models_maker_is_not_known_keeps_its_initial(self) -> None:
        self.panel.post("/api/bots/qwen/settings", {"model": "mystery-7"})
        body = self.panel.raw("GET", "/api/avatars/qwen")[1]
        self.assertIn(b">M</text>", body)
        # Whichever vendor made the model, the mark follows the model and not the name its owner gave.
        self.panel.post("/api/bots/qwen/settings", {"model": "gpt-6.3-astra", "name": "小 Q"})
        body = self.panel.raw("GET", "/api/avatars/qwen")[1]
        self.assertNotIn(b"<text", body)
        self.assertIn(b'fill="#ffffff"', body)

    def test_a_picture_named_in_a_bots_settings_is_taken_only_from_the_assets_folder(self) -> None:
        config = self.home.bot_config()
        (config["data_dir"] / "secret.png").write_bytes(PNG)
        (config["bots_root"] / "m4").mkdir(parents=True)
        (config["bots_root"] / "m4" / "bot.json").write_text(json.dumps({"name": "小蜜蜂", "avatar": "../secret.png", "model": "mystery-7"}), encoding="utf-8")
        bots = {bot["id"]: bot for bot in self.panel.get("/api/state")[1]["bots"]}
        self.assertEqual(bots["m4"]["name"], "小蜜蜂")
        code, body, _ = self.panel.raw("GET", "/api/avatars/m4")
        self.assertEqual((code, body[:5], ">小</text>".encode("utf-8") in body), (200, b"<svg ", True))
        self.assertEqual(self.panel.raw("GET", "/api/avatars/../.env")[0], 404)


class ChatTest(PanelCase):
    """Words posted the way the page posts them start a bot's turn: a stub stands in for the real runner."""

    def setUp(self) -> None:
        super().setUp()
        self.use_stub_runner()
        self.panel = self.use_panel()

    def say(self, bot_id: str = "qwen", text: str = "订单列表为空，帮我看看", **extra: Any) -> dict[str, Any]:
        code, answer = self.panel.post("/api/chats", {"bot_id": bot_id, "text": text, **extra})
        self.assertEqual(code, 200)
        return answer

    def test_words_from_the_page_start_a_turn_that_answers_in_the_same_chat(self) -> None:
        answer = self.say()
        turn_id = answer["turn_id"]
        self.assertEqual((answer["ok"], answer["started"], answer["chat_id"], answer["bot_id"]), (True, True, "home-qwen", "qwen"))
        self.assertTrue(wait_until(lambda: (self.home.turn(turn_id) or {}).get("status") == "done"), "the stub runner did not finish")
        self.assertEqual(self.home.turn(turn_id)["origin"], "owner")
        chat = self.panel.get("/api/chats/home-qwen")[1]
        self.assertEqual([block["type"] for block in chat["blocks"]], ["message", "turn", "message"])
        self.assertEqual((chat["blocks"][0]["role"], chat["blocks"][0]["text"]), ("owner", "订单列表为空，帮我看看"))
        self.assertEqual((chat["blocks"][1]["status"], chat["blocks"][1]["steps"][0]["label"]), ("done", "桩回合正在干活"))
        self.assertEqual((chat["blocks"][2]["role"], chat["blocks"][2]["text"]), ("bot", "桩回合答复"))
        self.assertIsNone(chat["live_turn"])
        # What a bot said is unread until the owner has seen the chat; unread words are no status.
        qwen = next(bot for bot in self.panel.get("/api/state")[1]["bots"] if bot["id"] == "qwen")
        self.assertEqual((qwen["status"], qwen["unread"]), ("idle", 1))
        self.assertEqual(self.panel.post("/api/chats/home-qwen/read", {})[1], {"ok": True})
        self.assertEqual(self.panel.get("/api/chats/home-qwen")[1]["chat"]["unread"], 0)
        self.assertEqual(self.panel.post("/api/chats/nobody/read", {})[0], 404)

    def test_a_picture_from_the_page_travels_with_the_words_and_only_from_the_page(self) -> None:
        body, content_type = multipart([("files", "截图.png", PNG)])
        uploaded = self.panel.post("/api/attachments", raw=body, content_type=content_type)[1]["files"][0]
        answer = self.say("m4", "这个页面报错了", paths=[uploaded["path"], "/etc/hosts"])
        self.assertEqual(answer["ok"], True)
        message = self.panel.get("/api/chats/home-m4")[1]["blocks"][0]
        self.assertEqual(message["attachments"], [uploaded])
        served = self.panel.raw("GET", uploaded["url"])
        self.assertEqual((served[0], served[1], served[2].get("Content-Type")), (200, PNG, "image/png"))
        # Only a picture kept under the home is shown: by the page's own addresses, never by a path.
        folder = uploaded["url"].split("/")[4]
        for path in ("/api/files/etc/passwd", f"/api/files/uploads/{folder}/..%2F..%2F.env", f"/api/files/items/1/shots/..%2F..%2F..%2Fuploads%2F{folder}%2F截图_1.png", "/api/files/items/1/shots/x.png"):
            self.assertEqual(self.panel.raw("GET", path)[0], 404, path)
        shots = Path(self.home.bot_config()["items_root"]) / "1" / "shots"
        shots.mkdir(parents=True)
        (shots / "001.png").write_bytes(PNG)
        (shots / "notes.txt").write_text("not a picture", encoding="utf-8")
        outside = Path(self.home.root) / "outside.png"
        outside.write_bytes(PNG)
        (shots / "002.png").symlink_to(outside)
        self.assertEqual(self.panel.raw("GET", "/api/files/items/1/shots/001.png")[1], PNG)
        self.assertEqual(self.panel.raw("GET", "/api/files/items/1/shots/notes.txt")[0], 404)
        self.assertEqual(self.panel.raw("GET", "/api/files/items/1/shots/002.png")[0], 404)

    def test_words_arriving_while_the_bot_is_at_work_are_refused(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": "hang"}):
            first = self.say()["turn_id"]
            self.assertTrue(wait_until(lambda: (self.home.turn(first) or {}).get("status") == "running"), "the stub runner did not start")
            again = self.say(text="再看一眼")
            self.assertEqual((again["ok"], again["error"]), (False, "它正在回复。等这一轮结束，或者先停止它。"))
            self.assertEqual((count(self.home.bots_db, "SELECT COUNT(*) FROM journal WHERE kind = 'message'"), len(botstore.turns(self.home.bots_db))), (1, 1))
            self.assertEqual(self.panel.get("/api/chats/home-qwen")[1]["live_turn"], first)
            self.assertEqual(self.panel.post(f"/api/turns/{first}/stop", {})[1]["ok"], True)

    def test_a_running_turn_can_be_stopped_from_the_page(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": "hang"}):
            turn_id = self.say("glm", "看一眼")["turn_id"]
            self.assertTrue(wait_until(lambda: (self.home.turn(turn_id) or {}).get("status") == "running"), "the stub runner did not start")
            pid = self.home.turn(turn_id)["pid"]
            code, stopped = self.panel.post(f"/api/turns/{turn_id}/stop", {})
        self.assertEqual((code, stopped["ok"], stopped["status"]), (200, True, "interrupted"))
        self.assertEqual((self.home.turn(turn_id)["error_code"], self.home.turn(turn_id)["error_message"]), ("BOT_STOPPED", "被你停止"))
        self.assertFalse(launcher.alive(pid))
        last = self.panel.get("/api/chats/home-glm")[1]["blocks"][-1]
        self.assertEqual((last["label"], last["error_code"]), ("3 秒后中断", "BOT_STOPPED"))
        self.assertEqual(self.panel.post(f"/api/turns/{turn_id}/stop", {})[1], {"ok": False, "error": "这一轮已经结束了。"})
        self.assertEqual(self.panel.post("/api/turns/没有这一回合/stop", {})[1], {"ok": False, "error": "没有找到这个回合。"})

    def test_a_runner_that_dies_leaves_a_closed_turn_not_one_waiting_for_ever(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": "crash"}):
            turn_id = self.say("ds")["turn_id"]
            self.assertTrue(wait_until(lambda: (self.home.turn(turn_id) or {}).get("pid") and not launcher.alive(self.home.turn(turn_id)["pid"])), "the stub runner did not start")
        self.assertIsNone(self.panel.get("/api/chats/home-ds")[1]["live_turn"])
        self.assertEqual(self.panel.get("/api/state")[0], 200)
        self.assertEqual((self.home.turn(turn_id)["status"], self.home.turn(turn_id)["error_code"]), ("interrupted", "BOT_CRASHED"))

    def test_a_runner_that_dies_before_it_claims_its_turn_does_not_leave_it_waiting(self) -> None:
        # The interpreter starts; the script it is pointed at is not there, so it exits at once.
        with mock.patch.dict(os.environ, {"HLJ_BOT_RUNNER_SCRIPT": str(self.home.root / "no_such_runner.py")}):
            answer = self.say("m4")
        turn_id = answer["turn_id"]
        self.assertEqual((answer["ok"], answer["started"]), (True, True))
        self.assertTrue(wait_until(lambda: (self.home.turn(turn_id) or {}).get("pid") and not launcher.alive(self.home.turn(turn_id)["pid"])), "the process did not start")
        # The chat is not held by a turn nobody is running, and the overview closes it.
        chat = self.panel.get("/api/chats/home-m4")[1]
        self.assertEqual((chat["live_turn"], chat["blocks"][1]["label"], chat["blocks"][1]["error_code"]), (None, "已中断", "BOT_CRASHED"))
        self.assertEqual(self.panel.get("/api/state")[0], 200)
        self.assertEqual((self.home.turn(turn_id)["status"], self.home.turn(turn_id)["error_code"], self.home.turn(turn_id)["error_message"]), ("interrupted", "BOT_CRASHED", "回合没有启动"))
        # The owner's words stay where they were said.
        self.assertEqual(chat["blocks"][0]["text"], "订单列表为空，帮我看看")
        self.assertEqual(self.say("m4")["ok"], True)

    def test_an_answer_reaches_the_bot_that_asked_and_it_goes_on(self) -> None:
        item = self.home.item("订单 tab 显示为空")
        chat = botstore.item_chat(self.home.bots_db, "ds", item["number"])
        ask = botstore.create_ask(self.home.bots_db, item["number"], "ds", chat["id"], "是在这个账号下的，还是另一个账号？", ["这个账号", "另一个账号"], 1)
        botstore.set_status(self.home.bots_db, item["number"], "needs_you", {"kind": "bot", "bot": "ds"})
        code, answer = self.panel.post(f"/api/asks/{ask['id']}", {"choice": 0})
        self.assertEqual((code, answer["ok"], answer["started"], answer["chat_id"]), (200, True, True, chat["id"]))
        self.assertEqual(botstore.ask(self.home.bots_db, ask["id"])["answer"], {"option": 0, "text": "这个账号"})
        turn = self.home.turn(answer["turn_id"])
        self.assertEqual((turn["chat_id"], turn["bot_id"], turn["role"], turn["item_number"]), (chat["id"], "ds", "locator", item["number"]))
        self.assertTrue(wait_until(lambda: (self.home.turn(answer["turn_id"]) or {}).get("status") == "done"), "the stub runner did not finish")
        blocks = self.panel.get(f"/api/chats/{chat['id']}")[1]["blocks"]
        self.assertEqual([(block["type"], block.get("role")) for block in blocks][-2:], [("message", "owner"), ("message", "bot")])
        self.assertEqual((blocks[-2]["text"], blocks[-2]["ask_id"] if "ask_id" in blocks[-2] else blocks[-2]["text"], blocks[-1]["text"]), ("回答：这个账号", "回答：这个账号", "桩回合答复"))

    def test_an_answer_that_is_not_one_starts_nothing(self) -> None:
        item = self.home.item("订单 tab 显示为空")
        chat = botstore.item_chat(self.home.bots_db, "ds", item["number"])
        ask = botstore.create_ask(self.home.bots_db, item["number"], "ds", chat["id"], "哪个页面？", ["A", "B"], 0)
        for payload, error in (({"choice": 2}, "没有这个选项。"), ({}, "选一个选项，或者写下你的回答。")):
            code, answer = self.panel.post(f"/api/asks/{ask['id']}", payload)
            self.assertEqual((code, answer["ok"], answer["error"]), (200, False, error))
        code, answer = self.panel.post(f"/api/asks/{ask['id']}", {"text": "客户档案那一页"})
        self.assertEqual((code, answer["started"]), (200, True))
        self.assertEqual(botstore.ask(self.home.bots_db, ask["id"])["answer"], {"option": None, "text": "客户档案那一页"})
        wait_until(lambda: (self.home.turn(answer["turn_id"]) or {}).get("status") == "done")
        code, again = self.panel.post(f"/api/asks/{ask['id']}", {"choice": 0})
        self.assertEqual((code, again["ok"], again["error"]), (200, False, "这个问题已经答过了，或者已被新的问题替代。"))
        self.assertEqual(len(botstore.turns(self.home.bots_db, statuses=botstore.TURN_STATES)), 1)

    def test_a_request_that_is_not_a_message_starts_nothing(self) -> None:
        self.assertEqual(self.panel.post("/api/chats", {"bot_id": "nobody", "text": "扫一下"})[0], 404)
        for payload, error in (
            ({"bot_id": "qwen", "text": "   "}, "先写点什么，或者附一张图。"),
            ({"bot_id": "qwen", "text": "长" * 4001}, "一次最多 4000 个字符。"),
            ({"bot_id": "qwen", "chat_id": "home-ds", "text": "走错门了"}, "这段聊天不是这个 bot 的。"),
        ):
            code, answer = self.panel.post("/api/chats", payload)
            self.assertEqual((code, answer["ok"], answer["error"]), (200, False, error), payload)
        self.assertEqual(botstore.turns(self.home.bots_db), [])
        self.assertEqual(list((self.home.home / "hlj-team" / "logs").glob("bot-*.log")), [])


class ItemTest(PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.use_stub_runner()
        self.panel = self.use_panel()

    def test_a_comment_is_kept_with_the_item(self) -> None:
        item = self.home.item("付款页提示开户行不存在")
        code, answer = self.panel.post(f"/api/items/{item['number']}/comment", {"text": "  这个客户昨天才建的号  "})
        self.assertEqual((code, answer), (200, {"ok": True, "number": item["number"]}))
        self.assertEqual(self.panel.post(f"/api/items/{item['number']}/comment", {"text": "   "})[1], {"ok": False, "error": "评论不能为空。"})
        comment = self.panel.get(f"/api/items/{item['number']}")[1]["comments"][0]
        self.assertEqual((comment["who"], comment["text"], len(comment["clock"])), ("你", "这个客户昨天才建的号", 5))
        self.assertEqual(self.panel.get("/api/items/99")[0], 404)
        self.assertEqual(self.panel.post("/api/items/99/comment", {"text": "好"})[1], {"ok": False, "error": "没有找到这件事。"})

    def test_closing_an_item_ends_what_works_on_it_and_its_open_questions(self) -> None:
        item = self.home.item("付款页提示开户行不存在")
        chat = botstore.item_chat(self.home.bots_db, "ds", item["number"])
        ask = botstore.create_ask(self.home.bots_db, item["number"], "ds", chat["id"], "哪个页面？", ["A", "B"], 0)
        botstore.set_status(self.home.bots_db, item["number"], "needs_you", {"kind": "bot", "bot": "ds"})
        with mock.patch.dict(os.environ, {"STUB_MODE": "hang"}):
            waiting = botstore.create_turn(self.home.bots_db, chat["id"], "ds", "locator", item_number=item["number"])
            self.assertEqual(self.panel.post(f"/api/items/{item['number']}/done", {})[1], {"ok": True, "number": item["number"], "status": "done"})
            self.assertEqual(self.home.turn(waiting["id"])["status"], "interrupted")
        self.assertEqual((botstore.ask(self.home.bots_db, ask["id"])["status"], botstore.item(self.home.bots_db, item["number"])["status"]), ("superseded", "done"))
        view = self.panel.get(f"/api/items/{item['number']}")[1]
        self.assertEqual((view["status_label"], view["close_note"], view["asks"]), ("已完成", "你标记为已完成", []))
        self.assertEqual([line["line"] for line in view["timeline"]], ["采集建了这件事", "DS：已计划 → 需要你", "你：需要你 → 已完成（你标记为已完成）"])
        # Nothing runs for a turn that was cancelled before it started.
        self.assertEqual(list((self.home.home / "hlj-team" / "logs").glob("bot-*.log")), [])
        other = self.home.item("重复的反馈")
        self.assertEqual(self.panel.post(f"/api/items/{other['number']}/cancel", {"reason": "重复了"})[1], {"ok": True, "number": other["number"], "status": "canceled"})
        self.assertEqual((botstore.item(self.home.bots_db, other["number"])["close_note"], self.panel.get(f"/api/items/{other['number']}")[1]["timeline"][-1]["line"]), ("重复了", "你：已计划 → 已取消（重复了）"))
        self.assertEqual(self.panel.post(f"/api/items/{other['number']}/cancel", {})[1], {"ok": False, "error": "这件事已经结束了。"})
        self.assertEqual(self.panel.post(f"/api/items/{other['number']}/reopen", {})[0], 404)

    def test_an_item_shows_what_is_known_about_it(self) -> None:
        item = self.home.item("订单 tab 显示为空", "楼高：订单 tab 是空的", group="门店新系统-反馈群", reporter="楼高", happened_at="11:20 左右")
        view = self.panel.get(f"/api/items/{item['number']}")[1]
        self.assertEqual((view["number"], view["title"], view["description"], view["status_label"]), (1, "订单 tab 显示为空", "楼高：订单 tab 是空的", "已计划"))
        self.assertEqual((view["reporter"], view["group_name"], view["happened_at"], view["owner_name"]), ("楼高", "门店新系统-反馈群", "11:20 左右", "采集"))
        self.assertEqual((view["reports"], view["judge"], view["verdict"], view["asks"]), ([], None, None, []))
        self.assertEqual([(line["who"], line["line"]) for line in view["timeline"]], [("采集", "采集建了这件事")])
        listing = self.panel.get("/api/state")[1]["items"]
        self.assertEqual([(row["number"], row["stage"], row["group"]) for row in listing], [(1, "等采集派发", "planned")])


class GuardTest(PanelCase):
    """The page can start processes, so nothing but the page may post to it."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def rows(self) -> tuple[int, int]:
        bots_db = self.home.bots_db
        return count(self.home.config["db"], "SELECT COUNT(*) FROM tasks"), count(bots_db, "SELECT COUNT(*) FROM turns") if bots_db.exists() else 0

    def test_a_post_without_the_marker_is_refused(self) -> None:
        for path, payload in (("/api/chats", {"bot_id": "m4", "text": "扫一下"}), ("/api/tasks", QUESTION)):
            code, answer = self.panel.post(path, payload, marker=False)
            self.assertEqual((code, answer["ok"]), (403, False), path)
        self.assertEqual(self.rows(), (0, 0))

    def test_a_post_from_another_site_is_refused(self) -> None:
        for origin in ("https://example.com", "http://127.0.0.1:1", "null"):
            code, answer = self.panel.post("/api/chats", {"bot_id": "m4", "text": "扫一下"}, origin=origin)
            self.assertEqual((code, answer["ok"]), (403, False), origin)
        self.assertEqual(self.panel.post("/api/tasks", QUESTION, origin="https://example.com")[0], 403)
        self.assertEqual(self.rows(), (0, 0))

    def test_a_request_that_is_not_understood_is_refused(self) -> None:
        self.assertEqual(self.panel.post("/api/chats", raw=b"not json")[0], 400)
        self.assertEqual(self.panel.post("/api/tasks", raw=b"[1, 2, 3]")[1]["error"], "question 不能为空。")
        self.assertEqual(self.panel.post("/api/tasks/X/launch", {})[0], 404)
        self.assertEqual(self.panel.post("/api/items/x/cancel", {})[0], 404)
        self.assertEqual(self.panel.post("/api/nothing", {})[0], 404)

    def test_an_oversized_body_is_refused_before_it_is_read(self) -> None:
        with socket.create_connection(("127.0.0.1", self.panel.port), timeout=10) as peer:
            peer.sendall(f"POST /api/attachments HTTP/1.0\r\nHost: 127.0.0.1:{self.panel.port}\r\n{dashboard.MARKER}: 1\r\nContent-Length: {dashboard.MAX_BODY + 1}\r\n\r\n".encode("ascii"))
            status = peer.recv(64).decode("latin-1").splitlines()[0]
        self.assertIn(" 413 ", status)

    def test_an_empty_message_creates_no_turn(self) -> None:
        code, answer = self.panel.post("/api/chats", {"bot_id": "m4", "text": "   "})
        self.assertEqual((code, answer), (200, {"ok": False, "error": "先写点什么，或者附一张图。"}))
        self.assertEqual(self.rows(), (0, 0))


class UploadTest(PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def upload(self, name: str, payload: bytes = PNG) -> tuple[int, dict[str, Any]]:
        body, content_type = multipart([("files", name, payload)])
        return self.panel.post("/api/attachments", raw=body, content_type=content_type)

    def test_an_image_is_stored_under_the_home_with_the_address_the_page_shows_it_at(self) -> None:
        code, answer = self.upload("截图 1.png")
        self.assertEqual((code, answer["ok"], answer["error"]), (200, True, None))
        saved = Path(answer["paths"][0])
        self.assertEqual(saved.parent.parent, (self.home.home / "hlj-team" / "attachments").resolve())
        self.assertEqual((saved.name, saved.read_bytes()), ("截图_1.png", PNG))
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(saved.parent.stat().st_mode), 0o700)
        self.assertEqual(answer["files"], [{"path": str(saved.resolve()), "url": f"/api/files/uploads/{saved.parent.name}/截图_1.png"}])
        self.assertEqual(self.panel.raw("GET", answer["files"][0]["url"])[1], PNG)

    def test_anything_that_is_not_an_image_is_not_kept(self) -> None:
        body, content_type = multipart([("files", "说明.txt", b"read me"), ("files", "code.py", b"print(1)")])
        code, answer = self.panel.post("/api/attachments", raw=body, content_type=content_type)
        self.assertEqual((code, answer["ok"], answer["paths"], answer["files"]), (200, False, [], []))
        self.assertIn("png / jpg", answer["error"])
        self.assertFalse((self.home.home / "hlj-team" / "attachments").exists())

    def test_the_same_name_twice_does_not_overwrite_the_first(self) -> None:
        first = Path(self.upload("a.png")[1]["paths"][0])
        second = Path(self.upload("a.png")[1]["paths"][0])
        self.assertNotEqual(first.parent, second.parent)
        self.assertEqual((first.read_bytes(), second.read_bytes()), (PNG, PNG))


class SecretTest(PanelCase):
    def test_a_key_is_named_where_it_is_used_and_never_shown(self) -> None:
        secret = "sk-only-for-this-test-0f3a9c"
        (self.home.home / ".env").write_text(f"ZHIPU_API_KEY={secret}\nHLJ_BOT_PUSH=auto\n", encoding="utf-8")
        self.use_stub_runner()
        panel = self.use_panel()
        turn_id = panel.post("/api/chats", {"bot_id": "glm", "text": "你好"})[1]["turn_id"]
        self.assertTrue(wait_until(lambda: (self.home.turn(turn_id) or {}).get("status") == "done"), "the stub runner did not finish")
        answers = [panel.get(path)[1] for path in ("/api/state", "/api/health", "/api/bots/glm", "/api/bots/glm54", "/api/bots/m4", "/api/chats/home-glm")]
        self.assertNotIn(secret, json.dumps(answers, ensure_ascii=False))
        self.assertNotIn(secret, panel.raw("GET", "/")[1].decode("utf-8"))
        self.assertEqual([(answer["bot"]["key_name"], answer["bot"]["has_key"]) for answer in answers[2:5]], [("ZHIPU_API_KEY", True)] * 2 + [("MINIMAX_API_KEY", False)])
        ready = answers[0]["ready"]
        # The bot whose key is missing is named; whether this machine can query logs is not this test's to say.
        self.assertEqual((ready["ready"], ready["problems"], ready["push"]), (True, [], "auto"))
        # The ways out on the flow each say what they still need, by the name of the variable, never its value.
        self.assertEqual([warning for warning in ready["warnings"] if "日志查询密钥" not in warning], ["没有密钥、暂时不能干活的有：采集、Qwen、DS", "没有代码快照，定位 bot 只能依据日志", "没有配置群机器人地址（HLJ_FEEDBACK_WEBHOOK_URL），出口「群消息」送不出去", "没有配置 GITLAB_TOKEN，出口「GitLab MR」建不了合并请求"])
        logs = list((self.home.home / "hlj-team" / "logs").glob("bot-*.log"))
        self.assertEqual(len(logs), 1)
        self.assertNotIn(secret, logs[0].read_text(encoding="utf-8"))


class KeyTest(PanelCase):
    """A key typed on the page goes under its variable's name, and nothing ever hands it back."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()
        self.env_file = self.home.home / ".env"
        self.env_file.write_text("HLJ_PANEL_PORT=9120\nDASHSCOPE_API_KEY=\n# a comment stays\nZHIPU_API_KEY=old-zhipu-value\n", encoding="utf-8")

    def lines(self) -> list[str]:
        return self.env_file.read_text(encoding="utf-8").splitlines()

    def test_the_page_is_told_the_name_and_whether_it_is_there_never_the_value(self) -> None:
        code, status = self.panel.get("/api/bots/glm/key")
        self.assertEqual(
            (code, status["ok"], status["key_name"], status["has_key"], status["shared_with"], status["from_shell"]),
            (200, True, "ZHIPU_API_KEY", True, ["GLM 5.4", "Fixer"], False),
        )
        self.assertNotIn("old-zhipu-value", json.dumps(status))
        self.assertEqual(self.panel.get("/api/bots/nobody/key")[0], 404)
        # The list the cards are drawn from says the same of every bot.
        state = self.panel.get("/api/state")[1]
        self.assertEqual(
            [(bot["id"], bot["has_key"], bot["key_name"]) for bot in state["bots"]],
            [("m4", False, "MINIMAX_API_KEY"), ("qwen", False, "MINIMAX_API_KEY"), ("ds", False, "DASHSCOPE_API_KEY"),
             ("glm", True, "ZHIPU_API_KEY"), ("glm54", True, "ZHIPU_API_KEY"), ("fixer", True, "ZHIPU_API_KEY")],
        )

    def test_a_key_typed_on_the_page_replaces_the_line_that_defines_its_name(self) -> None:
        secret = "sk-typed-on-the-page-7b1c4e"
        code, saved = self.panel.post("/api/bots/glm/key", {"value": "  " + secret + "  "})
        self.assertEqual((code, saved["ok"], saved["key_name"], saved["has_key"], saved["shared_with"]), (200, True, "ZHIPU_API_KEY", True, ["GLM 5.4", "Fixer"]))
        self.assertEqual(self.lines(), ["HLJ_PANEL_PORT=9120", "DASHSCOPE_API_KEY=", "# a comment stays", f"ZHIPU_API_KEY={secret}"])
        self.assertEqual(self.env_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual([entry.name for entry in self.env_file.parent.iterdir() if entry.name.startswith(".env.")], [])
        # Of two lines that define a name the first is the one that counts, so it is the one replaced.
        self.env_file.write_text("ZHIPU_API_KEY=first\nOTHER=1\nZHIPU_API_KEY=second\n", encoding="utf-8")
        self.panel.post("/api/bots/glm/key", {"value": "new-first-value"})
        self.assertEqual(self.lines(), ["ZHIPU_API_KEY=new-first-value", "OTHER=1", "ZHIPU_API_KEY=second"])
        self.assertEqual(launcher.load_env(self.env_file)["ZHIPU_API_KEY"], "new-first-value")
        # A name the file has never heard of is added at the end; every other line stays.
        self.panel.post("/api/bots/m4/key", {"value": "minimax-typed-value"})
        self.assertEqual(self.lines()[-1], "MINIMAX_API_KEY=minimax-typed-value")

    def test_a_new_key_reaches_the_team_without_a_restart_and_no_answer_carries_it(self) -> None:
        secret = "sk-typed-on-the-page-9d2a6f"
        answers = [self.panel.post("/api/bots/ds/key", {"value": secret})[1]]
        answers += [self.panel.get(path)[1] for path in ("/api/state", "/api/bots/ds", "/api/bots/ds/key", "/api/health")]
        self.assertNotIn(secret, json.dumps(answers, ensure_ascii=False))
        self.assertNotIn(secret, self.panel.raw("GET", "/")[1].decode("utf-8"))
        # The panel started with the file's values in its environment, and those stand over the file: the saved
        # one takes their place, so the bot can work now and not after a restart.
        self.assertEqual(os.environ.get("DASHSCOPE_API_KEY"), secret)
        ds = next(bot for bot in answers[1]["bots"] if bot["id"] == "ds")
        self.assertEqual((ds["has_key"], ds["key_name"]), (True, "DASHSCOPE_API_KEY"))

    def test_what_is_not_a_key_is_refused_and_the_file_stays_as_it_was(self) -> None:
        before = self.lines()
        for bad in ("", "   ", "has space inside", "line\nbreak", '"quoted"', "x" * 600, 42, None):
            code, answer = self.panel.post("/api/bots/glm/key", {"value": bad})
            self.assertEqual((code, answer["ok"]), (200, False), bad)
        self.assertEqual(self.lines(), before)
        self.assertEqual(self.panel.post("/api/bots/nobody/key", {"value": "anything"})[0], 404)
        # The page never names the variable: the bot's provider does, whatever else the request carries.
        code, answer = self.panel.post("/api/bots/glm/key", {"value": "fine-value", "name": "PATH", "key_name": "HOME"})
        self.assertEqual((code, answer["ok"], answer["key_name"]), (200, True, "ZHIPU_API_KEY"))
        self.assertNotIn("PATH=", "\n".join(self.lines()))
        # Only the panel's own page may ask, and the demo changes nothing.
        self.assertEqual(self.panel.post("/api/bots/glm/key", {"value": "x"}, marker=False)[0], 403)
        demo = self.use_panel(demo=True)
        self.assertEqual(demo.post("/api/bots/glm/key", {"value": "x"})[0], 409)
        self.assertEqual(demo.get("/api/bots/glm/key")[0], 409)

    def test_a_key_may_be_tried_before_it_is_kept_and_the_try_writes_nothing(self) -> None:
        before = self.lines()
        trial = "sk-trial-key-3f8b21"
        probe = mock.Mock(return_value={"role": "assistant", "content": ""})
        with mock.patch.object(dashboard.botmodel, "complete", probe):
            code, answer = self.panel.post("/api/bots/glm/key/check", {"value": trial})
        self.assertEqual((code, answer), (200, {"ok": True}))
        # One call, of a single token, to the bot's own model, with the key under its variable's name.
        config, bot = probe.call_args.args[0], probe.call_args.args[1]
        self.assertEqual((probe.call_count, probe.call_args.kwargs, bot["model"], bot["params"]), (1, {"timeout": 20}, "glm-5.3-flash", {"max_tokens": 1}))
        self.assertEqual(config["values"]["ZHIPU_API_KEY"], trial)
        self.assertEqual(self.lines(), before)
        probe = mock.Mock(side_effect=dashboard.botmodel.ModelError("MODEL_AUTH_FAILED", "whatever the gateway said"))
        with mock.patch.object(dashboard.botmodel, "complete", probe):
            code, answer = self.panel.post("/api/bots/glm/key/check", {"value": "sk-wrong-key-5c1d77"})
        self.assertEqual((code, answer), (200, {"ok": False, "code": "MODEL_AUTH_FAILED", "label": "密钥无效"}))
        self.assertEqual(self.lines(), before)
        # A gateway that fails in a way of its own is a word to the owner, never a traceback.
        with mock.patch.object(dashboard.botmodel, "complete", side_effect=RuntimeError("boom")):
            code, answer = self.panel.post("/api/bots/glm/key/check", {"value": "sk-odd-key-0a4c92"})
        self.assertEqual((code, answer), (200, {"ok": False, "code": "CHECK_FAILED", "label": "没能验证"}))

    def test_a_variable_the_shell_set_is_said_to_outlive_the_file(self) -> None:
        with mock.patch.object(launcher, "SHELL_ENV", frozenset({"ZHIPU_API_KEY"})):
            status = self.panel.get("/api/bots/glm/key")[1]
        self.assertTrue(status["from_shell"])


class BotSettingsTest(PanelCase):
    """A bot changed from the page: the model that answers for it, the provider, the name it goes by."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def bot_json(self, bot_id: str) -> Any:
        return json.loads((Path(self.home.bot_config()["bots_root"]) / bot_id / "bot.json").read_text(encoding="utf-8"))

    def test_a_model_chosen_on_the_page_renames_the_bot_and_outlives_the_panel(self) -> None:
        code, answer = self.panel.post("/api/bots/qwen/settings", {"model": "qwen3.8-flash"})
        self.assertEqual((code, answer["ok"], answer["bot"]["name"], answer["bot"]["model"]), (200, True, "Qwen 3.8 Flash", "qwen3.8-flash"))
        self.assertEqual(self.bot_json("qwen"), {"model": "qwen3.8-flash"})
        qwen = next(bot for bot in self.panel.get("/api/state")[1]["bots"] if bot["id"] == "qwen")
        self.assertEqual((qwen["name"], qwen["model"]), ("Qwen 3.8 Flash", "qwen3.8-flash"))
        # A model named in .env would have stood over the one chosen here, now and after a restart.
        env_file = self.home.home / ".env"
        env_file.write_text("HLJ_BOT_QWEN_MODEL=old-model\nOTHER=1\n", encoding="utf-8")
        os.environ["HLJ_BOT_QWEN_MODEL"] = "old-model"
        self.assertEqual(self.panel.post("/api/bots/qwen/settings", {"model": "qwen-max"})[1]["ok"], True)
        self.assertEqual((env_file.read_text(encoding="utf-8"), os.environ.get("HLJ_BOT_QWEN_MODEL")), ("OTHER=1\n", None))
        self.assertEqual(self.panel.get("/api/bots/qwen")[1]["bot"]["name"], "Qwen Max")
        # A name the owner gives is the bot's for good; an empty one hands it back to its model.
        self.panel.post("/api/bots/qwen/settings", {"name": "小 Q"})
        self.assertEqual(self.bot_json("qwen"), {"model": "qwen-max", "name": "小 Q"})
        self.assertEqual(self.panel.get("/api/bots/qwen")[1]["bot"]["name"], "小 Q")
        self.panel.post("/api/bots/qwen/settings", {"name": "  "})
        self.assertEqual(self.bot_json("qwen"), {"model": "qwen-max"})
        self.assertEqual(self.panel.get("/api/bots/qwen")[1]["bot"]["name"], "Qwen Max")

    def test_a_bot_may_change_the_part_it_plays_and_with_it_the_band_it_sits_in(self) -> None:
        # A shipped bot moved to another part: the flow hands it that part's work, and its own words stay its own.
        code, answer = self.panel.post("/api/bots/ds/settings", {"role": "judge"})
        self.assertEqual((code, answer["ok"], answer["bot"]["role"]), (200, True, "judge"))
        self.assertNotIn("dropped", answer)  # 裁定接裁定是同一层，原来连去 GLM 5.4 的线仍然走得通
        self.assertEqual(self.bot_json("ds"), {"role": "judge"})
        state = {bot["id"]: bot for bot in self.panel.get("/api/state")[1]["bots"]}
        self.assertEqual(state["ds"]["role"], "judge")
        bots = {bot["id"]: bot for bot in dashboard.catalog.definitions(self.home.bot_config())}
        self.assertEqual((bots["ds"]["role"], bots["ds"]["soul"]), ("judge", dashboard.catalog.soul("ds")))
        # A bot made on the page takes up the words of the part it now plays, under its own name.
        made = self.panel.post("/api/bots", {"role": "locator", "model": "minimax-m6.5", "provider": "minimax"})[1]
        self.assertEqual(made["ok"], True)
        moved = self.panel.post(f"/api/bots/{made['id']}/settings", {"role": "fixer"})[1]
        self.assertEqual(moved["bot"]["role"], "fixer")
        bots = {bot["id"]: bot for bot in dashboard.catalog.definitions(self.home.bot_config())}
        self.assertEqual(bots[made["id"]]["soul"], dashboard.catalog._titled(dashboard.catalog.soul("fixer"), moved["bot"]["name"]))
        # A bot moved below its own lines takes those lines out of the flow with it, and names them.
        fallen = self.panel.post("/api/bots/ds/settings", {"role": "fixer"})[1]
        self.assertEqual(fallen["dropped"], ["DS → GLM 5.4"])
        shape = self.panel.get("/api/workflow")[1]
        self.assertNotIn(("ds", "glm54"), [(edge["from"], edge["to"]) for edge in shape["edges"]])
        # The entry itself does not move, and nothing but the three parts may be chosen; a refusal writes nothing.
        for bot_id, payload in (("m4", {"role": "judge"}), ("ds", {"role": "intake"}), ("ds", {"role": "outlet"}), ("ds", {"role": "bogus"}), ("nobody", {"role": "judge"})):
            answer = self.panel.post(f"/api/bots/{bot_id}/settings", payload)[1]
            self.assertEqual(answer["ok"], False, payload)
        self.assertEqual(self.bot_json("ds"), {"role": "fixer"})

    def test_settings_of_tells_the_part_the_parameters_and_the_part_defaults(self) -> None:
        cfg = self.panel.get("/api/bots/glm54/settings")[1]
        self.assertEqual(cfg["role"], "judge")
        self.assertEqual(cfg["params"], {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000})
        self.assertEqual(cfg["defaults"], {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000})
        # The parameters set on the page come back round, and what the model is sent is what was set.
        saved = self.panel.post("/api/bots/glm54/settings", {"params": {"reasoning_effort": "medium", "max_tokens": 8000, "seed": 7}})[1]
        self.assertEqual(saved["ok"], True)
        self.assertEqual(self.panel.get("/api/bots/glm54/settings")[1]["params"], {"reasoning_effort": "medium", "max_tokens": 8000, "seed": 7})
        self.panel.post("/api/bots/glm54/settings", {"params": {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000}})

    def test_the_page_is_told_what_a_model_would_be_called(self) -> None:
        code, answer = self.panel.get("/api/model-name?model=deepseek-v4.1-flash-1017")
        self.assertEqual((code, answer), (200, {"ok": True, "valid": True, "name": "DeepSeek V4.1 Flash", "vendor": "deepseek", "logo": "/api/logos/deepseek"}))
        # A model made by nobody known here has a name and no mark.
        answer = self.panel.get("/api/model-name?model=mystery-7")[1]
        self.assertEqual((answer["name"], answer["vendor"], answer["logo"]), ("mystery-7", "", ""))
        answer = self.panel.get("/api/model-name?model=bad%20model")[1]
        self.assertEqual((answer["ok"], answer["valid"], answer["name"], answer["logo"]), (True, False, "", ""))
        # A shipped bot keeps its shipped name for as long as it runs its shipped model.
        self.assertEqual(self.panel.get("/api/model-name?model=MiniMax-M3.1-Flash&bot=qwen")[1]["name"], "Qwen")
        self.assertEqual(self.panel.get("/api/model-name?model=qwen3.8-flash&bot=qwen")[1]["name"], "Qwen 3.8 Flash")

    def test_what_cannot_be_set_is_refused_and_nothing_is_written(self) -> None:
        (self.home.home / ".env").write_text("HLJ_PANEL_PORT=9120\n", encoding="utf-8")
        for payload in ({"model": "bad model; rm -rf"}, {"provider": "nowhere"}, {"provider": 7}, {"params": [1, 2]}):
            code, answer = self.panel.post("/api/bots/glm/settings", payload)
            self.assertEqual((code, answer["ok"]), (200, False), payload)
        self.assertFalse((Path(self.home.bot_config()["bots_root"]) / "glm" / "bot.json").exists())
        self.assertEqual((self.home.home / ".env").read_text(encoding="utf-8"), "HLJ_PANEL_PORT=9120\n")
        self.assertEqual(self.panel.post("/api/bots/nobody/settings", {"model": "glm-5.4"})[0], 404)
        self.assertEqual(self.panel.post("/api/bots/glm/settings", {"model": "glm-5.4"}, marker=False)[0], 403)

    def test_a_bot_made_on_the_page_stands_with_the_others_and_keeps_its_own_folder(self) -> None:
        # A provider the home knows beyond the three that ship.
        data = self.home.home / "hlj-team"
        data.mkdir(parents=True, exist_ok=True)
        (data / "triage-providers.json").write_text(json.dumps({"moonshot": {"base_url": "https://api.moonshot.cn/v1", "auth_env": "MOONSHOT_API_KEY"}}), encoding="utf-8")
        code, answer = self.panel.post("/api/bots", {"role": "locator", "model": "kimi-k2.9-flash", "provider": "moonshot"})
        self.assertEqual((code, answer["ok"], answer["id"], answer["bot"]["name"]), (200, True, "kimik29flash", "Kimi K2.9 Flash"))
        self.assertEqual([bot["id"] for bot in self.panel.get("/api/state")[1]["bots"]], ["m4", "qwen", "ds", "glm", "glm54", "fixer", "kimik29flash"])
        self.assertEqual(self.bot_json("kimik29flash"), {"role": "locator", "model": "kimi-k2.9-flash", "provider": "moonshot", "params": {"reasoning_effort": "low"}})
        # Its own chat is there before anything is said in it, and its key is asked for by its provider's name.
        self.assertEqual(self.panel.get("/api/chats/home-kimik29flash")[0], 200)
        self.assertEqual(self.panel.get("/api/bots/kimik29flash/key")[1]["key_name"], "MOONSHOT_API_KEY")
        # A second bot off the same model gets a number of its own, not the first one's folder.
        second = self.panel.post("/api/bots", {"role": "judge", "model": "kimi-k2.9-flash", "provider": "moonshot", "name": "老 K"})[1]
        self.assertEqual((second["id"], second["bot"]["name"]), ("kimik29flash2", "老 K"))
        for payload in (
            {"role": "jedi", "model": "kimi-k2.9-flash", "provider": "moonshot"},
            {"role": "judge", "model": "bad model", "provider": "moonshot"},
            {"role": "judge", "model": "kimi-k2.9-flash", "provider": "nowhere"},
        ):
            self.assertEqual(self.panel.post("/api/bots", payload)[1]["ok"], False, payload)
        self.assertEqual(len(list(Path(self.home.bot_config()["bots_root"]).glob("kimi*"))), 2)

    def test_the_providers_are_listed_by_name_with_whether_their_key_is_there(self) -> None:
        (self.home.home / ".env").write_text("MINIMAX_API_KEY=minimax-value\n", encoding="utf-8")
        code, answer = self.panel.get("/api/providers")
        self.assertEqual(code, 200)
        self.assertEqual(
            [(entry["alias"], entry["key_name"], entry["has_key"]) for entry in answer["providers"]],
            [
                ("dashscope", "DASHSCOPE_API_KEY", False), ("zhipu", "ZHIPU_API_KEY", False), ("minimax", "MINIMAX_API_KEY", True),
                ("moonshot", "MOONSHOT_API_KEY", False), ("deepseek", "DEEPSEEK_API_KEY", False), ("openai", "OPENAI_API_KEY", False),
                ("anthropic", "ANTHROPIC_API_KEY", False), ("google", "GEMINI_API_KEY", False), ("xai", "XAI_API_KEY", False),
            ],
        )
        # Each is named after the vendor that answers on it, and the three the team ships with are not all there are.
        self.assertEqual([entry["name"] for entry in answer["providers"]][:5], ["通义千问 Qwen", "智谱 GLM", "MiniMax", "Kimi", "DeepSeek"])
        self.assertNotIn("minimax-value", json.dumps(answer))
        self.assertEqual(self.use_panel(demo=True).get("/api/providers")[0], 409)


def flow(nodes: list[str], lines: list[tuple[str, str]] = SHIPPED_LINES) -> dict[str, Any]:
    return {"nodes": [{"id": bot_id} for bot_id in nodes], "edges": [{"from": start, "to": end} for start, end in lines]}


class ModelPresetsTest(PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def test_the_page_is_given_the_vendors_with_their_models_and_whether_each_can_be_called(self) -> None:
        (self.home.home / ".env").write_text("ZHIPU_API_KEY=zhipu-value\n", encoding="utf-8")
        code, answer = self.panel.get("/api/models")
        self.assertEqual(code, 200)
        self.assertEqual(answer["vendors"][0]["id"], "zhipu")
        glm = answer["vendors"][0]
        self.assertEqual((glm["name"], glm["provider"], glm["ready"], glm["key_name"], glm["has_key"], glm["logo"]), ("智谱 GLM", "zhipu", True, "ZHIPU_API_KEY", True, "/api/logos/zhipu"))
        self.assertEqual([(m["model"], m["name"]) for m in glm["models"]], [("glm-5.4", "GLM 5.4"), ("glm-5.3-flash", "GLM 5.3 Flash"), ("glm-5.3", "GLM 5.3")])
        # A model is sent the parameters of the part the bot plays, and a switch to think only where one is taken.
        self.assertEqual(
            glm["models"][0]["params"],
            {"intake": {}, "locator": {"reasoning_effort": "low"}, "judge": {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000},
             # The fixer writes code after thinking it over: it is sent what the judge is.
             "fixer": {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000}},
        )
        openai = next(vendor for vendor in answer["vendors"] if vendor["id"] == "openai")
        self.assertEqual(openai["models"][0]["params"]["judge"], {"reasoning_effort": "high", "max_tokens": 16000})
        self.assertEqual((openai["ready"], openai["key_name"], openai["has_key"]), (True, "OPENAI_API_KEY", False))
        # Every model offered is one a provider here can be asked for, under the name it is typed as.
        for vendor in answer["vendors"]:
            self.assertIn(vendor["provider"], launcher.DEFAULT_TRIAGE_PROVIDERS)
            self.assertTrue(all(dashboard.catalog.MODEL_NAME.fullmatch(m["model"]) for m in vendor["models"]), vendor["id"])
        self.assertNotIn("zhipu-value", json.dumps(answer))
        self.assertIn("2026 年 12 月", answer["note"])

    def test_a_vendors_mark_is_served_as_a_picture_that_can_do_nothing(self) -> None:
        for vendor, drawn in (("anthropic", b"#D97757"), ("google", b"hlj-google-0"), ("moonshot", b"#1783FF")):
            code, body, headers = self.panel.raw("GET", "/api/logos/" + vendor)
            self.assertEqual((code, headers.get("Content-Type")), (200, "image/svg+xml"), vendor)
            self.assertIn(drawn, body)
            self.assertIn(b'fill="#ffffff"', body)
            self.assertEqual(headers.get("Content-Security-Policy"), "default-src 'none'; style-src 'unsafe-inline'")
        for path in ("/api/logos/nobody", "/api/logos/claude/x", "/api/logos/../.env"):
            self.assertEqual(self.panel.get(path)[0], 404, path)

    def test_the_demo_shows_what_there_is_to_choose_and_says_nothing_about_keys(self) -> None:
        answer = self.use_panel(demo=True).get("/api/models")[1]
        self.assertTrue(answer["vendors"])
        self.assertEqual({vendor["has_key"] for vendor in answer["vendors"]}, {None})
        self.assertTrue(all(vendor["ready"] and not vendor["key_name"] for vendor in answer["vendors"]))


class WorkflowTest(PanelCase):
    """The shape of the flow: what the page is given, what it may keep, and who stands on the team because of it."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def file(self) -> Path:
        return self.home.home / "hlj-team" / "workflow.json"

    def test_the_page_is_given_the_flow_with_the_part_each_node_plays(self) -> None:
        code, answer = self.panel.get("/api/workflow")
        self.assertEqual(code, 200)
        self.assertEqual([node["id"] for node in answer["nodes"]], SHIPPED)
        self.assertEqual([node["role"] for node in answer["nodes"]], SHIPPED_ROLES)
        # Each way out says which kind it is, and what it takes: a question to the group, a bug to GitLab, a wish to a file.
        self.assertEqual([(node["id"], node["outlet"], node["types"]) for node in answer["nodes"] if node["role"] == "outlet"],
                         [("outwebhook", "webhook", ["consultation"]), ("outgitlab", "gitlab", ["debug"]), ("outspec", "spec", ["requirement"])])
        self.assertEqual([(edge["from"], edge["to"]) for edge in answer["edges"]], DRAWN_LINES)
        self.assertEqual((answer["version"], answer["library"]), (0, []))
        self.assertEqual([entry["alias"] for entry in answer["providers"]], list(launcher.DEFAULT_TRIAGE_PROVIDERS))
        # The overview carries it too, so the page need not ask twice to draw it.
        self.assertEqual(self.panel.get("/api/state")[1]["workflow"]["nodes"][0]["id"], "m4")
        # The shape the team ships with is not a file until the owner changes it.
        self.assertFalse(self.file().exists())

    def test_a_flow_drawn_on_the_page_is_kept_and_the_team_follows_it(self) -> None:
        drawn = {
            "nodes": [{"id": "m4", "x": 40, "y": 60}, {"id": "qwen", "x": 60, "y": 220}, {"id": "glm54", "x": 80, "y": 400}],
            "edges": [{"from": "m4", "to": "qwen"}, {"from": "qwen", "to": "glm54"}],
        }
        code, answer = self.panel.post("/api/workflow", drawn)
        self.assertEqual((code, answer["ok"], answer["version"]), (200, True, 1))
        self.assertEqual([node["id"] for node in answer["nodes"]], ["m4", "qwen", "glm54"])
        # The two taken off wait in the library with their key status, and nothing of theirs is gone.
        self.assertEqual([(bot["id"], bot["role"], bot["has_key"]) for bot in answer["library"]], [("ds", "locator", False), ("glm", "locator", False), ("fixer", "fixer", False)])
        self.assertEqual(json.loads(self.file().read_text(encoding="utf-8")), {"version": 1, **drawn})
        state = self.panel.get("/api/state")[1]
        self.assertEqual([bot["id"] for bot in state["bots"]], ["m4", "qwen", "glm54"])
        self.assertEqual((self.panel.get("/api/bots/ds")[0], self.panel.get("/api/chats/home-ds")[0]), (200, 200))
        # A card moved is not a flow changed; a line drawn is.
        moved = {**drawn, "nodes": [{"id": "m4", "x": 400, "y": 60}, *drawn["nodes"][1:]]}
        self.assertEqual(self.panel.post("/api/workflow", moved)[1]["version"], 1)
        joined = self.panel.post("/api/workflow", {**moved, "edges": [*moved["edges"], {"from": "m4", "to": "glm54"}]})[1]
        self.assertEqual(joined["version"], 2)
        self.assertEqual(len(joined["edges"]), 3)

    def test_what_cannot_run_is_refused_in_words_and_nothing_is_kept(self) -> None:
        for payload, words in (
            (flow(["m4", "nobody"], []), "没有叫 nobody 的 bot"),
            (flow(["m4", "glm"], [("glm", "m4")]), "连线只能往下走"),
            (flow([], []), "至少要留一个节点"),
            ({"nodes": "m4", "edges": []}, "格式不对"),
        ):
            code, answer = self.panel.post("/api/workflow", payload)
            self.assertEqual((code, answer["ok"]), (200, False), payload)
            self.assertIn(words, answer["error"])
        self.assertFalse(self.file().exists())
        self.assertEqual([bot["id"] for bot in self.panel.get("/api/state")[1]["bots"]], [*TEAM, "fixer"])
        self.assertEqual(self.panel.post("/api/workflow", flow(["m4"], []), marker=False)[0], 403)
        demo = self.use_panel(demo=True)
        self.assertEqual(demo.post("/api/workflow", flow(["m4"], []))[0], 409)
        self.assertEqual([node["id"] for node in demo.get("/api/workflow")[1]["nodes"]], SHIPPED)

    def test_a_bot_only_in_the_library_is_listed_and_joins_the_team_when_it_is_drawn_in(self) -> None:
        root = Path(self.home.bot_config()["bots_root"])
        dashboard.botkeys.write_json(root / "backup" / "bot.json", {"role": "judge", "model": "kimi-k2.9", "provider": "moonshot"})
        answer = self.panel.get("/api/workflow")[1]
        self.assertEqual([(bot["id"], bot["name"], bot["role"]) for bot in answer["library"]], [("backup", "Kimi K2.9", "judge")])
        self.assertNotIn("backup", [bot["id"] for bot in self.panel.get("/api/state")[1]["bots"]])
        # On a page drawn as the team shipped before there was a fixer, the fixer is the one waiting in the library.
        drawn = flow([*TEAM, "backup"], [*SHIPPED_LINES, ("qwen", "backup")])
        self.assertEqual([(bot["id"], bot["name"], bot["role"]) for bot in self.panel.post("/api/workflow", drawn)[1]["library"]], [("fixer", "Fixer", "fixer")])
        self.assertEqual(self.panel.get("/api/chats/home-backup")[0], 200)
        self.assertEqual(self.panel.get("/api/state")[1]["bots"][-1]["name"], "Kimi K2.9")


class OutletTest(PanelCase):
    """The ways out on the page: whether each has what it needs, what its settings keep, and that nothing else may be called one."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def test_what_is_still_missing_is_said_of_the_ways_out_that_are_on_the_flow(self) -> None:
        def warnings() -> list[str]:
            return [line for line in self.panel.get("/api/state")[1]["ready"]["warnings"] if "密钥" not in line and "快照" not in line]

        self.assertEqual(warnings(), ["没有配置群机器人地址（HLJ_FEEDBACK_WEBHOOK_URL），出口「群消息」送不出去", "没有配置 GITLAB_TOKEN，出口「GitLab MR」建不了合并请求"])
        (self.home.home / ".env").write_text("HLJ_DEEP_WEBHOOK_URL=https://example.invalid/deep\nGITLAB_TOKEN=glpat-test-value-000\n", encoding="utf-8")
        self.assertEqual(warnings(), [])
        # A way out taken off the flow is not asked for; a flow with none of them pushes the two drafts to the two groups.
        shape = self.panel.get("/api/workflow")[1]
        without = [node["id"] for node in shape["nodes"] if node["role"] != "outlet"] + ["outspec"]
        kept = self.panel.post("/api/workflow", {"nodes": [{"id": bot_id} for bot_id in without], "edges": [edge for edge in shape["edges"] if edge["to"] not in ("outwebhook", "outgitlab")]})[1]
        self.assertEqual((kept["ok"], warnings()), (True, []))
        legacy = self.panel.post("/api/workflow", {"nodes": [{"id": bot_id} for bot_id in TEAM], "edges": [{"from": a, "to": b} for a, b in SHIPPED_LINES]})[1]
        self.assertEqual((legacy["ok"], warnings()), (True, ["没有配置群机器人地址，裁定结果推不回群"]))

    def test_the_page_is_told_whether_each_way_out_has_what_it_needs_never_what_it_is(self) -> None:
        self.assertEqual(
            self.panel.get("/api/workflow")[1]["outlets"],
            [
                {"id": "outwebhook", "way": "webhook", "name": "群消息", "types": ["consultation"], "configured": False, "detail": "群机器人地址（HLJ_FEEDBACK_WEBHOOK_URL）", "from_shell": False},
                {"id": "outgitlab", "way": "gitlab", "name": "GitLab MR", "types": ["debug"], "configured": False, "detail": "GITLAB_TOKEN", "from_shell": False},
                {"id": "outspec", "way": "spec", "name": "spec.md", "types": ["requirement"], "configured": True, "detail": "事项目录下的 spec.md", "from_shell": False},
            ],
        )
        # With a robot's address and a token in the home, each is ready; only the names of the variables travel.
        (self.home.home / ".env").write_text("HLJ_DEEP_WEBHOOK_URL=https://example.invalid/deep\nGITLAB_TOKEN=glpat-test-value-000\n", encoding="utf-8")
        answer = self.panel.get("/api/workflow")[1]
        self.assertEqual([outlet["configured"] for outlet in answer["outlets"]], [True, True, True])
        self.assertNotIn("glpat-test-value-000", json.dumps(answer))
        self.assertNotIn("example.invalid", json.dumps(answer))
        # Pasting into the page goes through as well: the file is rewritten privately, and the panel answers with the name only.
        code, saved = self.panel.post("/api/outlets/gitlab/key", {"value": "glpat-pasted-value-123"})
        self.assertEqual((code, saved), (200, {"ok": True, "name": "GITLAB_TOKEN", "from_shell": False}))
        path = self.home.home / ".env"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn("GITLAB_TOKEN=glpat-pasted-value-123", path.read_text(encoding="utf-8"))
        self.assertNotIn("glpat-pasted-value-123", json.dumps(self.panel.get("/api/workflow")[1]))
        # The group robot's address goes to the variable the dialog named; a name that is not one of the two is refused.
        self.assertEqual(self.panel.post("/api/outlets/webhook/key", {"value": "https://example.invalid/robot", "env": "HLJ_DEEP_WEBHOOK_URL"})[1], {"ok": True, "name": "HLJ_DEEP_WEBHOOK_URL", "from_shell": False})
        self.assertIn("HLJ_DEEP_WEBHOOK_URL=https://example.invalid/robot", path.read_text(encoding="utf-8"))
        self.assertIn("要用反馈群或研发群的地址变量", self.panel.post("/api/outlets/webhook/key", {"value": "https://example.invalid/robot", "env": "HLJ_OTHER"})[1]["error"])
        self.assertIn("要以 http 或 https 开头", self.panel.post("/api/outlets/webhook/key", {"value": "不是地址", "env": "HLJ_FEEDBACK_WEBHOOK_URL"})[1]["error"])
        self.assertEqual(self.panel.post("/api/outlets/spec/key", {"value": "x"})[1], {"ok": False, "error": "这个出口不用配密钥。"})
        self.assertEqual(self.panel.post("/api/outlets/nobody/key", {"value": "x"})[0], 404)
        # 验证 asks GitLab without writing anything anywhere. This home's GitLab is a port nothing listens on,
        # so the check is answered locally, in words, and the token is not repeated nor the file touched.
        with socket.socket() as held:
            held.bind(("127.0.0.1", 0))
            closed = held.getsockname()[1]
        (self.home.home / ".env").write_text(f"GITLAB_TOKEN=glpat-pasted-value-123\nHLJ_GITLAB_API=http://127.0.0.1:{closed}/api/v4\n", encoding="utf-8")
        before = (self.home.home / ".env").read_text(encoding="utf-8")
        checked = self.panel.post("/api/outlets/gitlab/key/check", {"value": "glpat-check-me"})
        self.assertEqual((checked[0], checked[1]["ok"]), (200, False))
        self.assertEqual(checked[1]["error"], "连不上 GitLab。")
        self.assertNotIn("glpat-check-me", json.dumps(checked[1]))
        self.assertEqual((self.home.home / ".env").read_text(encoding="utf-8"), before)
        # A call without the page's own marker is refused, as every write is.
        self.assertEqual(self.panel.post("/api/outlets/gitlab/key", {"value": "x"}, marker=False)[0], 403)

    def test_what_a_way_out_is_told_is_kept_and_it_may_be_taken_off_and_put_back(self) -> None:
        shape = self.panel.get("/api/workflow")[1]
        nodes = [{**node, **({"settings": {"branch": "release/2.0"}, "types": ["debug", "consultation"]} if node["id"] == "outgitlab" else {})} for node in shape["nodes"]]
        code, answer = self.panel.post("/api/workflow", {"nodes": nodes, "edges": shape["edges"]})
        self.assertEqual((code, answer["ok"], answer["version"]), (200, True, 1))
        gitlab = next(node for node in answer["nodes"] if node["id"] == "outgitlab")
        self.assertEqual((gitlab["types"], gitlab["settings"], gitlab["role"], gitlab["outlet"]), (["debug", "consultation"], {"branch": "release/2.0"}, "outlet", "gitlab"))
        # Taken off, the kinds are still there to be put back; the outlets listed are the ones the flow carries now.
        kept = self.panel.post("/api/workflow", {
            "nodes": [node for node in answer["nodes"] if node["id"] != "outgitlab"],
            "edges": [edge for edge in answer["edges"] if "outgitlab" not in (edge["from"], edge["to"])],
        })[1]
        self.assertEqual((kept["ok"], kept["library"], [outlet["id"] for outlet in kept["outlets"]]), (True, [], ["outwebhook", "outspec"]))
        self.assertEqual([kind["way"] for kind in kept["waykinds"]], ["webhook", "gitlab", "spec"])
        back = self.panel.post("/api/workflow", {"nodes": [*kept["nodes"], {"id": "outgitlab", "outlet": "gitlab", "types": ["debug"]}], "edges": [*kept["edges"], {"from": "glm54", "to": "outgitlab"}]})[1]
        self.assertEqual((back["ok"], back["version"], back["nodes"][-1]["id"], back["nodes"][-1]["types"]), (True, 3, "outgitlab", ["debug"]))
        self.assertNotIn("settings", back["nodes"][-1])
        # A second way out of a kind already there stands beside it, under a name of its own, told its own things.
        second = self.panel.post("/api/workflow", {
            "nodes": [*back["nodes"], {"id": "webhook-2", "outlet": "webhook", "types": ["debug"], "settings": {"env": "HLJ_DEEP_WEBHOOK_URL"}}],
            "edges": [*back["edges"], {"from": "glm54", "to": "webhook-2"}],
        })[1]
        self.assertEqual(second["ok"], True)
        self.assertEqual([(outlet["id"], outlet["way"], outlet["types"], outlet["detail"]) for outlet in second["outlets"]], [
            ("outwebhook", "webhook", ["consultation"], "群机器人地址（HLJ_FEEDBACK_WEBHOOK_URL）"),
            ("outspec", "spec", ["requirement"], "事项目录下的 spec.md"),
            ("outgitlab", "gitlab", ["debug"], "GITLAB_TOKEN"),
            ("webhook-2", "webhook", ["debug"], "群机器人地址（HLJ_DEEP_WEBHOOK_URL）"),
        ])
        # A node that claims a kind there is not is no way out at all — and neither bot nor way out, it is simply left out.
        dropped = self.panel.post("/api/workflow", {"nodes": back["nodes"] + [{"id": "email-1", "outlet": "email"}], "edges": back["edges"]})[1]
        self.assertEqual((dropped["ok"], "email-1" in [node["id"] for node in dropped["nodes"]]), (True, False))
        # A line from a locator to a way out is refused in words, and the flow is as it was.
        refused = self.panel.post("/api/workflow", {"nodes": back["nodes"], "edges": [*back["edges"], {"from": "qwen", "to": "outspec"}]})[1]
        self.assertEqual((refused["ok"], "version" in refused), (False, False))
        self.assertIn("只有裁定和修复能连到出口", refused["error"])
        # A way out said to take nothing takes what it was made for.
        empty = self.panel.post("/api/workflow", {"nodes": [{"id": "glm54"}, {"id": "outspec", "types": []}], "edges": [{"from": "glm54", "to": "outspec"}]})[1]
        self.assertEqual((empty["ok"], empty["nodes"][-1]["types"]), (True, ["requirement"]))

    def test_nothing_may_be_made_that_is_called_like_a_way_out(self) -> None:
        self.assertEqual(self.panel.post("/api/bots", {"role": "outlet", "model": "glm-5.3-flash", "provider": "zhipu"})[1], {"ok": False, "error": "节点只能是采集、定位、裁定或修复。"})
        # A fixer whose model would give it the name of a way out gets a name of its own, and stands on the flow like any bot.
        made = self.panel.post("/api/bots", {"role": "fixer", "model": "outspec", "provider": "zhipu"})[1]
        self.assertEqual((made["ok"], made["id"], made["bot"]["role"], made["placed"]), (True, "foutspec", "fixer", True))
        self.assertEqual(self.panel.get("/api/workflow")[1]["nodes"][-1]["id"], "foutspec")


class KindTest(PanelCase):
    """What kind of matter an item is: shown on the item, and changeable from the page until something has left for it."""

    def setUp(self) -> None:
        super().setUp()
        self.use_stub_runner()
        self.panel = self.use_panel()

    def test_the_kind_of_an_item_is_changed_and_the_change_is_on_its_record(self) -> None:
        number = self.home.item("怎么改价", "想改报价")["number"]
        before = self.panel.get(f"/api/items/{number}")[1]
        self.assertEqual((before["task_type"], before["task_label"]), ("debug", "排障"))
        code, answer = self.panel.post(f"/api/items/{number}/type", {"task_type": "consultation"})
        self.assertEqual((code, answer), (200, {"ok": True, "item": number, "task_type": "consultation", "state": {}}))
        view = self.panel.get(f"/api/items/{number}")[1]
        self.assertEqual((view["task_type"], view["task_label"]), ("consultation", "使用咨询"))
        self.assertEqual([line["line"] for line in view["timeline"]], ["采集建了这件事", "你：排障 → 使用咨询（改了类型）"])
        # Saying the kind it already is changes nothing; what is not a kind is refused.
        self.assertEqual(self.panel.post(f"/api/items/{number}/type", {"task_type": "consultation"})[1]["state"], {})
        self.assertEqual(len(self.panel.get(f"/api/items/{number}")[1]["timeline"]), 2)
        self.assertEqual(self.panel.post(f"/api/items/{number}/type", {"task_type": "wishes"})[1], {"ok": False, "error": "事项只能是排障、使用咨询或需求。"})
        self.assertEqual(self.panel.post("/api/items/99/type", {"task_type": "debug"})[0], 404)
        self.assertEqual(self.panel.post(f"/api/items/{number}/type", {"task_type": "debug"}, marker=False)[0], 403)

    def test_a_kind_is_not_changed_once_anything_has_left_for_the_item_or_it_is_closed(self) -> None:
        number = self.home.item("怎么改价")["number"]
        botstore.record_push(self.home.bots_db, number, "feedback", "已定位", "sent")
        self.assertEqual(self.panel.post(f"/api/items/{number}/type", {"task_type": "consultation"})[1], {"ok": False, "error": "这件事已经有东西送出去了，类型不能再改。"})
        self.assertTrue(self.panel.get(f"/api/items/{number}")[1]["delivered"])
        other = self.home.item("另一件")["number"]
        self.assertEqual(self.panel.post(f"/api/items/{other}/done", {})[0], 200)
        self.assertEqual(self.panel.post(f"/api/items/{other}/type", {"task_type": "requirement"})[1], {"ok": False, "error": "这件事已经关了，类型不能再改。"})

    def test_a_kind_changed_on_an_item_on_its_way_gives_whoever_stood_aside_its_turn(self) -> None:
        # A group robot is configured, so the message for the group waits to be confirmed rather than failing at once.
        (self.home.home / ".env").write_text("HLJ_FEEDBACK_WEBHOOK_URL=https://example.invalid/feedback\n", encoding="utf-8")
        config, db = self.home.bot_config(), self.home.bots_db
        number = self.home.item("咨询怎么改价")["number"]
        verdict = {"decision": "采信", "summary": "改价在设置里", "drafts": {"feedback": "在设置里改。", "report": "-", "errors": []}}
        with mock.patch.object(bothost, "start", STARTED):
            botstore.set_item(db, number, task_type="consultation")
            botstore.set_status(db, number, "working", {"kind": "bot", "bot": "m4"})
            botflow.dispatch(config, number)
            for bot_id in dashboard.catalog.LOCATORS:
                row = botstore.links(db, number=number, bot_id=bot_id)[0]
                botstore.set_link(db, number, bot_id, "locator", row["chat_id"], "done", {"root_cause": "-", "summary": "改价在设置里"})
            botflow.converge(config, number)
            judge = botstore.links(db, number=number, bot_id="glm54")[0]
            botstore.add_event(db, number, "verdict", {"kind": "bot", "bot": "glm54"}, verdict)
            botstore.set_link(db, number, "glm54", "judge", judge["chat_id"], "done", verdict)
            botstore.set_item(db, number, context={"drafts": verdict["drafts"], "verdict": verdict})
            botflow.decide_push(config, number, verdict, judge="glm54")
            # A question: the fixer and two ways out stand aside, and the group message waits for the owner.
            self.assertEqual(botflow.converge(config, number)["state"], "needs_you")

        def states() -> dict[str, str]:
            return {row["bot_id"]: row["state"] for row in botstore.links(db, number=number)}

        self.assertEqual({name: states()[name] for name in ("fixer", "outwebhook", "outspec", "outgitlab")}, {"fixer": "skipped", "outwebhook": "running", "outspec": "skipped", "outgitlab": "skipped"})
        # The owner sees it was a bug after all: who stood aside is forgotten, and the question still open is asked first.
        code, answer = self.panel.post(f"/api/items/{number}/type", {"task_type": "debug"})
        self.assertEqual((code, answer["ok"], answer["state"]["state"]), (200, True, "needs_you"))
        self.assertEqual(botstore.links(db, number=number, bot_id="fixer"), [])
        ask = botstore.asks(db, item_number=number)[0]
        with mock.patch.object(bothost, "start", STARTED):
            self.assertTrue(bothost.answer(config, ask["id"], 1)["ok"])
        # Then the bug's way is walked: with no repository in the ruling there is nothing to fix and nothing to merge.
        after = states()
        self.assertEqual({name: after[name] for name in ("outwebhook", "fixer", "outgitlab")}, {"outwebhook": "skipped", "fixer": "skipped", "outgitlab": "failed"})
        self.assertEqual(botstore.item(db, number)["wait_event"], "出口「GitLab MR」 没走通：裁定没有写 repo，没有指到代码仓库，没有东西可以提合并请求。")
        self.assertEqual([line["line"] for line in self.panel.get(f"/api/items/{number}")[1]["timeline"] if line["line"].startswith("你：使用咨询")], ["你：使用咨询 → 排障（改了类型）"])


class SoulTest(PanelCase):
    """A bot's words are two layers: the level's shared 定位词, and its own rules on top, written from the page."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()
        self.shipped = dashboard.catalog.soul("glm54")
        self.heading = dashboard.catalog.OWN_HEADING

    def test_a_bot_s_words_are_read_and_may_be_written_over_from_the_page(self) -> None:
        code, answer = self.panel.get("/api/bots/glm54/soul")
        self.assertEqual((code, answer["ok"], answer["overridden"]), (200, True, False))
        self.assertEqual((answer["soul"], answer["level"], answer["own"]), (self.shipped, self.shipped, ""))
        own = "# 只看支付域\n\n## How I work\n只管排障类事项，写清根因和位置。\n\n## Never\n- 不推送任何消息到群里。"
        code, answer = self.panel.post("/api/bots/glm54/soul", {"soul": own})
        self.assertEqual((code, answer["ok"], answer["overridden"], answer["own"]), (200, True, True, own))
        # What runs is the level's words with the own ones underneath, under the level's own heading.
        combined = self.shipped + "\n\n" + self.heading + "\n\n" + own
        self.assertEqual(answer["soul"], combined)
        path = Path(self.home.bot_config()["bots_root"]) / "glm54" / "SOUL.md"
        self.assertEqual((path.read_text(encoding="utf-8"), path.stat().st_mode & 0o777), (own + "\n", 0o600))
        # The page reads both layers back, and the definitions the engine runs on carry the same combination.
        read_back = self.panel.get("/api/bots/glm54/soul")[1]
        self.assertEqual((read_back["own"], read_back["soul"]), (own, combined))
        bots = {bot["id"]: bot for bot in dashboard.catalog.definitions(self.home.bot_config())}
        self.assertEqual(bots["glm54"]["soul"], combined)
        # An empty text takes the own layer away, and the level's words speak alone again.
        code, answer = self.panel.post("/api/bots/glm54/soul", {"soul": "  "})
        self.assertEqual((answer["ok"], answer["overridden"], answer["own"], answer["soul"]), (True, False, "", self.shipped))
        self.assertFalse(path.exists())
        # Copying the level's words verbatim writes nothing: it is the same as no own layer at all.
        code, answer = self.panel.post("/api/bots/glm54/soul", {"soul": self.shipped})
        self.assertEqual((answer["ok"], answer["overridden"], answer["soul"]), (True, False, self.shipped))
        self.assertFalse(path.exists())
        # What is refused: words with no heading at the top, a book, a bot that is not there, a call without the marker.
        self.assertEqual(self.panel.post("/api/bots/glm54/soul", {"soul": "没有标题的守则"})[1], {"ok": False, "error": "要用 Markdown 写，第一行起个标题，例如「# 只看支付域的日志」。"})
        self.assertIn("太长了", self.panel.post("/api/bots/glm54/soul", {"soul": "# 太长\n" + "长" * dashboard.SOUL_CHARS})[1]["error"])
        self.assertEqual(self.panel.get("/api/bots/nobody/soul")[0], 404)
        self.assertEqual(self.panel.post("/api/bots/nobody/soul", {"soul": own})[0], 404)
        self.assertEqual(self.panel.post("/api/bots/glm54/soul", {"soul": own}, marker=False)[0], 403)
        self.assertEqual(self.use_panel(demo=True).post("/api/bots/glm54/soul", {"soul": own})[0], 409)
        self.assertFalse(path.exists())

    def test_a_bot_made_on_the_page_has_words_of_its_own_once_written(self) -> None:
        self.panel.post("/api/bots", {"role": "judge", "model": "kimi-k2.9", "provider": "moonshot"})
        code, answer = self.panel.get("/api/bots/kimik29/soul")
        self.assertEqual((code, answer["overridden"]), (200, False))
        # With no own words, what it runs on is its part's words, under the name it goes by.
        level = dashboard.catalog.level_soul(self.home.bot_config(), "kimik29")
        self.assertTrue(answer["soul"].startswith("# Kimi K2.9\n"))
        self.assertEqual(answer["level"], level)
        own = "# 另一个裁判\n\n## How I work\n只看日志。"
        written = self.panel.post("/api/bots/kimik29/soul", {"soul": own})[1]
        self.assertEqual(written["soul"], level + "\n\n" + self.heading + "\n\n" + own)
        # Its first line is the only one that says who it is: it follows the name the bot goes by.
        made = {bot["id"]: bot for bot in dashboard.catalog.definitions(self.home.bot_config())}["kimik29"]
        self.assertEqual(made["soul"], level + "\n\n" + self.heading + "\n\n" + own)


class OldPipelineTest(PanelCase):
    """The task endpoints of the pipeline that ran before the team are kept; nothing on the page calls them."""

    def setUp(self) -> None:
        super().setUp()
        self.use_stub_worker()
        self.panel = self.use_panel()

    def test_a_task_still_runs_and_its_detail_still_answers(self) -> None:
        task_id = self.panel.post("/api/tasks", QUESTION)[1]["task_id"]
        self.assertTrue(wait_until(lambda: store.get_task(self.home.config["db"], task_id)["status"] == "succeeded"))
        (self.home.config["work_root"] / task_id / "final-result.json").write_text(json.dumps({"valid": True}), encoding="utf-8")
        code, detail = self.panel.get(f"/api/tasks/{task_id}")
        self.assertEqual((code, detail["status"], detail["stale"], detail["artifacts"]["final_result"]), (200, "succeeded", False, {"valid": True}))
        with store._session(self.home.config["db"]) as conn:
            conn.execute("UPDATE tasks SET status = 'running', worker_pid = ? WHERE id = ?", (999_999_999, task_id))
        self.assertTrue(self.panel.get(f"/api/tasks/{task_id}")[1]["stale"])
        code, missing = self.panel.get("/api/tasks/HLJ-没有这个任务")
        self.assertEqual((code, missing), (404, {"error": "没有找到该任务。"}))

    def test_a_follow_up_runs_the_worker_again_and_a_hanging_one_can_be_stopped(self) -> None:
        task_id = self.panel.post("/api/tasks", QUESTION)[1]["task_id"]
        self.assertTrue(wait_until(lambda: store.get_task(self.home.config["db"], task_id)["status"] == "succeeded"))
        code, answer = self.panel.post(f"/api/tasks/{task_id}/followup", {"question": "这个订单后来补单成功了吗"})
        self.assertEqual((code, answer["ok"], answer["task_id"]), (200, True, task_id))
        self.assertTrue(wait_until(lambda: store.get_task(self.home.config["db"], task_id)["operation"] == "followup" and store.get_task(self.home.config["db"], task_id)["status"] == "succeeded"))
        with mock.patch.dict(os.environ, {"STUB_MODE": "hang"}):
            hanging = self.panel.post("/api/tasks", QUESTION)[1]["task_id"]
            self.assertTrue(wait_until(lambda: store.get_task(self.home.config["db"], hanging)["status"] == "running"))
            self.assertEqual(self.panel.post(f"/api/tasks/{hanging}/stop", {})[1]["ok"], True)
        self.assertEqual((store.get_task(self.home.config["db"], hanging)["status"], store.get_task(self.home.config["db"], hanging)["failure_code"]), ("failed", "CANCELLED"))
        self.assertEqual(self.panel.post(f"/api/tasks/{hanging}/stop", {})[1]["ok"], False)

    def test_a_bad_request_never_starts_a_worker(self) -> None:
        self.assertEqual(self.panel.post("/api/tasks", {"question": ""})[1]["ok"], False)
        self.assertEqual(self.panel.post("/api/tasks", {**QUESTION, "minutes": 0})[1]["error"], "minutes 必须在 1 到 10080（7 天）之间。")
        self.assertEqual(self.panel.post("/api/tasks/HLJ-没有/followup", {"question": "继续"})[1]["ok"], False)
        self.assertEqual(list((self.home.home / "hlj-team" / "logs").glob("*.pid")), [])


class DemoTest(PanelCase):
    def test_the_demo_shows_a_scripted_day_of_the_team_and_claims_nothing_about_this_machine(self) -> None:
        panel = self.use_panel(demo=True)
        code, state = panel.get("/api/state")
        self.assertEqual((code, state["source"], state["ready"]), (200, {"kind": "demo", "home": None}, {"ready": True, "problems": [], "warnings": [], "push": "ask"}))
        self.assertEqual({row["number"]: row["status"] for row in state["items"]}, {1: "done", 2: "canceled", 3: "needs_you", 4: "needs_you", 5: "needs_you", 6: "working", 7: "done"})
        self.assertEqual(state["counts"], {"needs_you": 3, "working": 1, "waiting": 0, "planned": 0, "closed": 3})
        bots = {bot["id"]: bot for bot in state["bots"]}
        self.assertEqual((bots["m4"]["status"], bots["m4"]["line"], bots["m4"]["place"]), ("working", "正在回复", None))
        self.assertEqual((bots["ds"]["status"], bots["ds"]["line"], bots["ds"]["place"]), ("working", "正在回复", "#6"))
        # GLM 5.4 ruled on #4 and the merge request is still to be confirmed: no bot waits for a person. The fixer handed in its fix.
        self.assertEqual((bots["glm54"]["status"], bots["glm54"]["line"], bots["glm54"]["needs_you"]), ("ruled", "已裁定", 1))
        # Qwen handed in its report on #6 and waits for the ruling; DS and GLM are at work in #6.
        self.assertEqual((bots["qwen"]["status"], bots["qwen"]["line"], bots["glm"]["status"]), ("waiting", "等裁定", "working"))
        self.assertEqual((bots["fixer"]["status"], bots["fixer"]["line"], bots["fixer"]["needs_you"]), ("idle", bots["fixer"]["purpose"], 0))
        # One open question on DS's side and one push waiting for a word on GLM 5.4's.
        self.assertEqual([(bot["id"], bot["needs_you"]) for bot in state["bots"] if bot["needs_you"]], [("ds", 1), ("glm54", 1)])
        code, health = panel.get("/api/health")
        self.assertEqual((code, health["ok"], health["source"], health["home"]), (200, True, "demo", None))

    def test_the_demo_is_read_the_way_a_live_home_is(self) -> None:
        panel = self.use_panel(demo=True)
        chat = panel.get("/api/chats/item-4-glm54")[1]
        # The judge's chat: the request, its turn, its ruling, what the ways out said there, and the card one of them left.
        self.assertEqual([block["type"] for block in chat["blocks"]], ["message", "turn", "message", "message", "message", "message", "card"])
        self.assertEqual([block.get("text", "")[:22] for block in chat["blocks"][3:6]], ["这件事是排障类事项，这里不接，没有参与。", "这件事是排障类事项，这里不接，没有参与。", "这件事交给了出口「GitLab MR」。"])
        card = chat["blocks"][-1]
        self.assertEqual((card["ask_state"], card["question"], card["options"], card["recommended"]), ("open", "在 GitLab 上建合并请求吗？limao/recommend，2 个文件，目标分支 master", ["创建 MR", "不创建"], 0))
        item = panel.get("/api/items/4")[1]
        self.assertEqual((item["title"], item["status"], item["reporter"], item["group_name"], item["task_label"]), ("已推荐商家群内不弹消息", "needs_you", "书瑶", "新云犀-使用反馈群", "排障"))
        self.assertEqual([report["name"] for report in item["reports"]], ["Qwen", "DS", "GLM"])
        self.assertTrue(item["drafts"]["feedback"].startswith("书瑶，查到了"))
        self.assertEqual([(push["target"], push["status"]) for push in item["pushes"]], [("gitlab", "draft")])
        self.assertEqual([(ask["kind"], ask["bot_id"]) for ask in item["asks"]], [("push_confirm", "glm54")])
        # The fix as handed in, the copy it was made in, and how each way out stands.
        self.assertEqual((item["fixer"]["bot"], item["fixer"]["state"], item["work"]), ("fixer", "done", {"repo": "limao/recommend", "branch": "master", "commit": "a3f5c21d9e47b8"}))
        self.assertEqual([(outlet["id"], outlet["state"]) for outlet in item["outlets"]], [("outwebhook", "skipped"), ("outspec", "skipped"), ("outgitlab", "running")])
        fixer = panel.get("/api/chats/item-4-fixer")[1]
        self.assertEqual([step["name"] for block in fixer["blocks"] if block["type"] == "turn" for step in block["steps"]], ["fix_read", "fix_edit", "fix_write", "fix_diff", "submit_fix"])
        finished = panel.get("/api/items/1")[1]
        self.assertEqual((finished["status"], finished["verdict"]["decision"], finished["task_label"], [(push["target"], push["status"]) for push in finished["pushes"]]), ("done", "adopt", "使用咨询", [("webhook", "sent")]))
        self.assertEqual([(outlet["way"], outlet["state"]) for outlet in finished["outlets"]], [("webhook", "done"), ("spec", "skipped"), ("gitlab", "skipped")])
        wish = panel.get("/api/items/7")[1]
        self.assertEqual((wish["status"], wish["task_label"], wish["close_note"], [(outlet["way"], outlet["state"]) for outlet in wish["outlets"] if outlet["state"] == "done"]), ("done", "需求", "spec.md：已写入 spec.md", [("spec", "done")]))
        self.assertEqual(wish["verdict"]["spec"].splitlines()[0], "# 按客户标签筛选")
        self.assertIsNotNone(panel.get("/api/chats/item-6-ds")[1]["live_turn"])
        m4 = panel.get("/api/bots/m4")[1]
        self.assertEqual((m4["home"]["headline"], m4["home"]["automations"][0]["label"], m4["home"]["automations"][0]["enabled"]), ("3 个需要你", "扫群", False))
        glm54 = panel.get("/api/bots/glm54")[1]
        # Its own chat first, then one chat per item it ruled on, the latest first.
        self.assertEqual([chat["id"] for chat in glm54["chats"]], ["home-glm54", "item-4-glm54", "item-3-glm54", "item-1-glm54", "item-7-glm54"])
        self.assertEqual((glm54["home"]["headline"], glm54["home"]["needs_you"]), ("2 个需要你", 2))

    def test_the_demo_refuses_every_request_that_would_do_something(self) -> None:
        panel = self.use_panel(demo=True)
        for path, payload in (
            ("/api/chats", {"bot_id": "m4", "text": "扫一下"}), ("/api/chats/home-m4/read", {}), ("/api/turns/x/stop", {}), ("/api/asks/x", {"choice": 0}),
            ("/api/items/4/comment", {"text": "好"}), ("/api/items/4/cancel", {}), ("/api/items/4/done", {}), ("/api/tasks", QUESTION), ("/api/tasks/DEMO-01/stop", {}),
        ):
            code, answer = panel.post(path, payload)
            self.assertEqual((code, answer["ok"]), (409, False), path)
            self.assertIn("--demo", answer["error"])
        body, content_type = multipart([("files", "a.png", PNG)])
        self.assertEqual(panel.post("/api/attachments", raw=body, content_type=content_type)[0], 409)
        self.assertFalse((self.home.home / "hlj-team" / "attachments").exists())
        self.assertFalse(self.home.bots_db.exists())

    def test_the_snapshot_holds_the_whole_demo_in_one_file(self) -> None:
        self.use_panel(demo=True)
        target = self.home.root / "demo.html"
        dashboard.snapshot(target)
        page = target.read_text(encoding="utf-8")
        self.assertIn("window.__HLJ_ANSWERS__=", page)
        self.assertEqual(page.count("<script"), 2)
        for absent in ("<script src=", "<link ", "https://", "http://", "/Users/", str(Path.home())):
            self.assertNotIn(absent, page)
        answers = json.loads(re.search(r"window\.__HLJ_ANSWERS__=(.*?);\s*window\.fetch=", page, re.S).group(1))
        self.assertEqual({key.split("/")[2] for key in answers}, {"state", "bots", "chats", "items", "workflow", "models"})
        # The models to choose from travel with the page too, their marks inside the file, and nothing said about keys.
        vendors = answers["/api/models"]["vendors"]
        self.assertTrue(all(vendor["logo"].startswith("data:image/svg+xml;base64,") for vendor in vendors))
        self.assertEqual({vendor["has_key"] for vendor in vendors}, {None})
        # The flow travels with the page too: the demo shows the shipped shape, and nothing in it can be changed.
        flow = answers["/api/workflow"]
        self.assertEqual([node["id"] for node in flow["nodes"]], SHIPPED)
        self.assertEqual((len(flow["edges"]), flow["library"]), (len(DRAWN_LINES), []))
        # The demo says nothing about what this machine has: whether a way out is ready is left open.
        self.assertEqual([outlet["configured"] for outlet in flow["outlets"]], [None, None, None])
        self.assertEqual([node["id"] for node in answers["/api/state"]["workflow"]["nodes"]], SHIPPED)
        self.assertEqual([key for key in answers if key.startswith("/api/state")], ["/api/state"])
        for bot_id in TEAM:
            self.assertIn(f"/api/bots/{bot_id}", answers)
            for chat in answers[f"/api/bots/{bot_id}"]["chats"]:
                self.assertIn(f"/api/chats/{chat['id']}", answers)
                self.assertTrue(answers[f"/api/chats/{chat['id']}"]["avatar_src"].startswith("data:image/svg+xml;base64,"))
        self.assertTrue(all(row["avatar_src"].startswith("data:image/svg+xml;base64,") for row in answers["/api/state"]["bots"]))
        for row in answers["/api/state"]["items"]:
            self.assertIn(f"/api/items/{row['number']}", answers)


class AssistTest(PanelCase):
    """The assistant: the page talks to it at /api/assist, and it only ever acts through the panel's own doors."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def test_the_page_says_what_the_assistant_answers_with(self) -> None:
        status, answer = self.panel.get("/api/assist")
        self.assertEqual(status, 200)
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["provider"], "zhipu")
        self.assertEqual(answer["model"], "glm-5.3-flash")
        self.assertFalse(answer["has_key"])

    def test_the_assistant_changes_its_model_and_the_page_sees_the_change(self) -> None:
        status, answer = self.panel.post("/api/assist/settings", {"provider": "elsewhere", "model": "m"})
        self.assertFalse(answer["ok"])
        status, answer = self.panel.post("/api/assist/settings", {"provider": "dashscope", "model": "qwen3.8-flash"})
        self.assertTrue(answer["ok"], answer)
        _status, view = self.panel.get("/api/assist")
        self.assertEqual(view["model"], "qwen3.8-flash")
        self.assertEqual(view["provider"], "dashscope")

    def test_only_the_panels_page_may_talk_to_the_assistant(self) -> None:
        self.assertEqual(self.panel.post("/api/assist", {"text": "hi"}, marker=False)[0], 403)
        self.assertEqual(self.panel.post("/api/assist", {"text": "hi"}, origin="https://elsewhere.example")[0], 403)

    def test_an_empty_word_is_asked_back(self) -> None:
        _status, answer = self.panel.post("/api/assist", {"text": "  "})
        self.assertFalse(answer["ok"])

    def test_the_assistant_answers_and_its_deeds_come_back(self) -> None:
        scripted = {"role": "assistant", "content": "现在队里有谁，我念给你听。", "tool_calls": []}
        config = dashboard._config()
        dashboard.botassist.append(config, "user", "在吗")
        dashboard.botassist.append(config, "assistant", "在的")
        with mock.patch.object(dashboard.botmodel, "complete", return_value=scripted) as gate:
            status, answer = self.panel.post("/api/assist", {"text": "现在队里有什么？", "history": [{"role": "user", "text": "页面发来的"}]})
        self.assertEqual(status, 200)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["reply"], "现在队里有谁，我念给你听。")
        self.assertEqual(answer["actions"], [])
        # The talk kept under the home came in, not the history the page sent: system, the two kept lines, the word.
        messages = gate.call_args[0][2]
        self.assertEqual([message["role"] for message in messages], ["system", "user", "assistant", "user"])
        self.assertEqual([message["content"] for message in messages[1:3]], ["在吗", "在的"])
        self.assertEqual(messages[-1]["content"], "现在队里有什么？")
        # Both lines of this exchange are now kept under the home.
        self.assertEqual([entry["role"] for entry in dashboard.botassist.history(config)], ["user", "assistant", "user", "assistant"])

    def test_a_secret_goes_only_under_a_name_the_panel_reads(self) -> None:
        answer, _status = dashboard.save_secret("HLJ_MY_OWN_NOTE", "x")
        self.assertFalse(answer["ok"])
        self.addCleanup(os.environ.pop, "GITLAB_TOKEN", None)
        answer, _status = dashboard.save_secret("GITLAB_TOKEN", "glpat-unit")
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["name"], "GITLAB_TOKEN")
        self.assertEqual(os.environ.get("GITLAB_TOKEN"), "glpat-unit")
        kept = (self.home.home / ".env").read_text(encoding="utf-8")
        self.assertIn("GITLAB_TOKEN=glpat-unit", kept)
        self.assertNotIn("HLJ_MY_OWN_NOTE", kept)

    def test_a_webhook_address_is_judged_before_it_is_kept(self) -> None:
        answer, _status = dashboard.save_secret("HLJ_FEEDBACK_WEBHOOK_URL", "not an address")
        self.assertFalse(answer["ok"])

    def test_a_key_is_tried_without_being_kept(self) -> None:
        answer, _status = dashboard.try_provider_key("elsewhere", "x")
        self.assertFalse(answer["ok"])
        scripted = {"role": "assistant", "content": "", "tool_calls": []}
        with mock.patch.object(dashboard.botmodel, "complete", return_value=scripted):
            answer, _status = dashboard.try_provider_key("zhipu", "k-unit")
        self.assertTrue(answer["ok"], answer)
        kept = (self.home.home / ".env").read_text(encoding="utf-8") if (self.home.home / ".env").exists() else ""
        self.assertNotIn("k-unit", kept)

    def test_the_assistant_sees_the_team_and_the_items_it_may_speak_of(self) -> None:
        self.home.item("下单接口超时", "三秒就断")
        overview = dashboard._assist_overview()
        self.assertTrue(any(bot["id"] == "m4" for bot in overview["bots"]))
        self.assertTrue(any(node["id"] == "outgitlab" for node in overview["outlets"]))
        self.assertTrue(any(row["title"] == "下单接口超时" for row in overview["items"]))
        listed = dashboard._assist_items("all")
        self.assertTrue(any(row["number"] and row["title"] == "下单接口超时" for row in listed["items"]))


    def test_the_main_chat_keeps_its_talk_under_the_home(self) -> None:
        self.assertEqual(self.panel.get("/api/assist/history"), (200, {"ok": True, "history": []}))
        scripted = {"role": "assistant", "content": "好的。", "tool_calls": []}
        with mock.patch.object(dashboard.botmodel, "complete", return_value=scripted):
            self.panel.post("/api/assist", {"text": "看看队里"})
        status, answer = self.panel.get("/api/assist/history")
        self.assertEqual(status, 200)
        self.assertEqual([(entry["role"], entry["text"]) for entry in answer["history"]], [("user", "看看队里"), ("assistant", "好的。")])
        self.assertEqual(self.panel.post("/api/assist/clear", {}), (200, {"ok": True}))
        self.assertEqual(self.panel.get("/api/assist/history"), (200, {"ok": True, "history": []}))

    def test_only_the_panels_page_may_clear_the_main_chat(self) -> None:
        self.assertEqual(self.panel.post("/api/assist/clear", {}, marker=False)[0], 403)
        self.assertEqual(self.panel.post("/api/assist/clear", {}, origin="https://elsewhere.example")[0], 403)

    def test_the_demo_refuses_the_main_chat_and_gitlab_routes(self) -> None:
        demo = self.use_panel(demo=True)
        for path in ("/api/assist/history", "/api/gitlab/account", "/api/gitlab/pull"):
            code, answer = demo.get(path)
            self.assertEqual((code, answer["ok"]), (409, False), path)
            self.assertIn("演示模式", answer["error"])
        for path, payload in (("/api/assist", {"text": "hi"}), ("/api/assist/clear", {}), ("/api/gitlab/account", {"token": "placeholder"}), ("/api/gitlab/pull", {})):
            code, answer = demo.post(path, payload)
            self.assertEqual((code, answer["ok"]), (409, False), path)
            self.assertIn("--demo", answer["error"])

    def test_every_new_tool_is_wired_to_the_panels_own_doors(self) -> None:
        with mock.patch.object(dashboard.botassist, "run", return_value=({"ok": True, "reply": "", "actions": []}, 200)) as run:
            status, _answer = self.panel.post("/api/assist", {"text": "看看 #1", "history": [{"role": "user", "text": "旧的"}]})
        self.assertEqual(status, 200)
        config, text, history, ops = run.call_args[0]
        self.assertEqual((text, history), ("看看 #1", None))
        expected = {
            "item_progress", "create_item", "comment", "retry_item", "close_item", "set_type", "answer_ask", "stop_turn",
            "gitlab_account", "gitlab_pull_start", "gitlab_pull_status",
        }
        self.assertTrue(expected <= set(ops), expected - set(ops))
        self.assertTrue({"overview", "make_bot", "save_settings", "save_soul", "save_secret", "try_key", "list_items", "monitor_list", "monitor_change"} <= set(ops))
        for key, target in (
            ("item_progress", dashboard._assist_item_progress), ("create_item", dashboard._assist_create_item),
            ("comment", dashboard.comment), ("retry_item", dashboard.retry_item), ("close_item", dashboard.close_item),
            ("set_type", dashboard.set_type), ("answer_ask", dashboard._assist_answer_ask),
        ):
            self.assertIs(ops[key], target, key)

    def test_the_stop_and_gitlab_tools_reach_bothost_and_botgit(self) -> None:
        with mock.patch.object(dashboard.botassist, "run", return_value=({"ok": True, "reply": "", "actions": []}, 200)) as run:
            dashboard.assist_run({"text": "停一下"})
        ops = run.call_args[0][3]
        with mock.patch.object(dashboard.bothost, "stop", return_value={"ok": True, "turn_id": "t-1", "status": "interrupted"}) as stop:
            answer, status = ops["stop_turn"]("t-1")
        self.assertEqual((status, answer["status"]), (200, "interrupted"))
        self.assertEqual(stop.call_args[0][1], "t-1")
        with mock.patch.object(dashboard.botgit, "account", return_value={"ok": True, "host": "git.example"}) as account:
            answer = ops["gitlab_account"]("verify", "git.example", "placeholder-token")
        self.assertEqual(answer, {"ok": True, "host": "git.example"})
        self.assertEqual(account.call_args[0][1:], ("verify", "git.example", "placeholder-token", ""))
        with mock.patch.object(dashboard.botgit, "start_pull", return_value={"ok": True, "started": True, "job": "job-1"}) as start:
            self.assertEqual(ops["gitlab_pull_start"](), {"ok": True, "started": True, "job": "job-1"})
        start.assert_called_once()
        with mock.patch.object(dashboard.botgit, "pull_status", return_value={"ok": True, "running": False}) as pull:
            self.assertEqual(ops["gitlab_pull_status"](), {"ok": True, "running": False})
        pull.assert_called_once()


class AssistToolsTest(PanelCase):
    """The tools behind the main chat: item progress, starting an item, and answering what a bot asked."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def test_an_item_by_number_comes_back_with_its_progress_in_short(self) -> None:
        item = self.home.item("下单接口超时", "三秒就断")
        number = item["number"]
        botstore.add_event(self.home.bots_db, number, "handoff", {"kind": "flow"}, {"to": "qwen"})
        for index in range(7):
            botstore.add_event(self.home.bots_db, number, "commented", {"kind": "owner"}, {"text": f"评论 {index}"})
        for index in range(9):
            botstore.add_event(self.home.bots_db, number, "handoff", {"kind": "flow"}, {"to": "qwen"})
        answer = dashboard._assist_item_progress(str(number))
        self.assertTrue(answer["ok"])
        self.assertEqual([row["number"] for row in answer["items"]], [number])
        self.assertEqual((answer["items"][0]["title"], answer["items"][0]["status"], answer["items"][0]["stage"]), ("下单接口超时", "planned", "等采集派发"))
        detail = answer["detail"]
        full = dashboard.item_view(number)
        self.assertEqual((detail["number"], detail["title"], detail["status"]), (number, "下单接口超时", "planned"))
        self.assertEqual((detail["task_type"], detail["task_label"], detail["stage"]), ("debug", "排障", "等采集派发"))
        self.assertEqual(detail["owner"], full["owner_name"])
        self.assertEqual(detail["reports"], [])
        self.assertIsNone(detail["verdict"])
        self.assertEqual(detail["fix"], {})
        self.assertEqual(detail["outlets"], [])
        self.assertEqual(detail["asks"], [])
        # The five newest comments and the eight newest steps of the timeline, nothing older.
        self.assertEqual([entry["text"] for entry in detail["comments"]], [f"评论 {index}" for index in range(2, 7)])
        self.assertEqual(len(detail["timeline"]), 8)
        self.assertEqual([entry["line"] for entry in detail["timeline"]], [entry["line"] for entry in full["timeline"][-8:]])

    def test_the_detail_carries_reports_ruling_fix_outlets_and_asks(self) -> None:
        item = self.home.item("已推荐商家群内不弹消息", "书瑶反馈群里不弹消息")
        number, db = item["number"], self.home.bots_db
        botstore.set_item(db, number, context={
            "flow": {"nodes": ["outwebhook", "outgitlab"], "outlets": {"outwebhook": "webhook", "outgitlab": "gitlab"}},
            "fix": {"summary": "OfflinePushJob 补上漏推的商家", "tests": "没有跑测试", "files": [{"path": "a.java", "status": "modified"}]},
        })
        botstore.set_link(db, number, "qwen", "locator", f"item-{number}-qwen", "done", {"summary": "结论" * 300, "root_cause": "另一个说法"})
        botstore.set_link(db, number, "glm54", "judge", f"item-{number}-glm54", "done", {"decision": "fix"})
        botstore.set_link(db, number, "outwebhook", "outlet", f"item-{number}-outwebhook", "skipped", {"note": "这类事项不参与"})
        botstore.set_link(db, number, "outgitlab", "outlet", f"item-{number}-outgitlab", "running", {"note": "等主人确认"})
        botstore.add_event(db, number, "verdict", {"kind": "bot", "bot": "glm54"}, {"decision": "adopt", "summary": "三份一致：不是平台故障。", "insufficient": False, "missing": ["没拿到浏览器报错"]})
        botstore.create_ask(db, number, "glm54", f"item-{number}-glm54", "在 GitLab 上建合并请求吗？", options=("创建 MR", "不创建"), kind="push_confirm")
        detail = dashboard._assist_item_progress(str(number))["detail"]
        self.assertEqual((detail["number"], detail["status"], detail["task_type"]), (number, "planned", "debug"))
        self.assertEqual([(report["name"], report["state"]) for report in detail["reports"]], [("Qwen", "done")])
        self.assertEqual((len(detail["reports"][0]["summary"]), detail["reports"][0]["summary"][:2]), (400, "结论"))
        self.assertEqual(detail["verdict"], {"decision": "adopt", "summary": "三份一致：不是平台故障。", "insufficient": False, "missing": ["没拿到浏览器报错"]})
        self.assertEqual(detail["fix"]["summary"], "OfflinePushJob 补上漏推的商家")
        self.assertEqual([(outlet["name"], outlet["state"], outlet["label"]) for outlet in detail["outlets"]], [("群消息", "skipped", "未参与"), ("GitLab MR", "running", "待确认")])
        self.assertEqual([outlet["result"]["note"] for outlet in detail["outlets"]], ["这类事项不参与", "等主人确认"])
        self.assertEqual([(ask["kind"], ask["question"]) for ask in detail["asks"]], [("push_confirm", "在 GitLab 上建合并请求吗？")])
        self.assertTrue(detail["timeline"])

    def test_words_find_items_by_title_or_description_without_case(self) -> None:
        first = self.home.item("下单接口超时", "三秒就断")
        second = self.home.item("支付回调丢失", "订单付款后没到账")
        flagged = self.home.item("OrderList Empty", "userId 102 没有订单")
        by_title = dashboard._assist_item_progress("接口")
        self.assertEqual(([row["number"] for row in by_title["items"]], by_title["detail"]["number"]), ([first["number"]], first["number"]))
        by_description = dashboard._assist_item_progress("到账")
        self.assertEqual((by_description["detail"]["number"], by_description["detail"]["title"]), (second["number"], "支付回调丢失"))
        self.assertEqual(dashboard._assist_item_progress("orderlist")["detail"]["number"], flagged["number"])

    def test_several_matches_list_at_most_five_rows(self) -> None:
        for index in range(6):
            self.home.item(f"付款失败 {index}", "付款回调")
        answer = dashboard._assist_item_progress("付款")
        self.assertEqual((answer["ok"], len(answer["items"])), (True, 5))
        self.assertIsNone(answer["detail"])
        self.assertIn("6", answer["note"])
        for row in answer["items"]:
            self.assertEqual(set(row), {"number", "title", "status", "status_label", "stage"})

    def test_no_match_says_so_with_no_items(self) -> None:
        self.home.item("下单接口超时")
        for query in ("不存在的词", "99", "  "):
            answer = dashboard._assist_item_progress(query)
            self.assertEqual((answer["ok"], answer["items"], answer["detail"]), (True, [], None), query)
            self.assertTrue(answer.get("note"), query)

    def test_saying_something_to_the_team_goes_to_the_intake_bot(self) -> None:
        said = {"ok": True, "chat_id": "home-m4", "bot_id": "m4", "turn_id": "turn-1", "started": True}
        with mock.patch.object(dashboard.bothost, "say", return_value=said) as say:
            answer = dashboard._assist_create_item("客户说订单列表是空的")
        intake = dashboard.catalog.INTAKE
        self.assertEqual(answer, {"ok": True, "bot": intake, "turn_id": "turn-1", "started": True})
        self.assertEqual(say.call_args[0][1:], (intake, "客户说订单列表是空的"))
        with mock.patch.object(dashboard.bothost, "say", return_value={"ok": False, "error": "它正在回复。等这一轮结束，或者先停止它。"}):
            busy = dashboard._assist_create_item("再看一眼")
        self.assertEqual(busy["ok"], False)
        self.assertEqual(busy["error"], "它正在回复。等这一轮结束，或者先停止它。")

    def test_without_an_intake_on_the_flow_nothing_is_dispatched(self) -> None:
        shape, problems = dashboard.botgraph.save(dashboard._config(), {"nodes": [{"id": "qwen", "x": None, "y": None}], "edges": []})
        self.assertEqual(problems, [])
        with mock.patch.object(dashboard.bothost, "say") as say:
            answer = dashboard._assist_create_item("客户说订单列表是空的")
        self.assertEqual(answer, {"ok": False, "error": "流程图上没有采集 bot。"})
        say.assert_not_called()

    def test_a_question_is_answered_straight_through(self) -> None:
        row = botstore.create_ask(self.home.bots_db, None, "qwen", "home-qwen", "客户名是什么？", kind="question")
        with mock.patch.object(dashboard.bothost, "answer", return_value={"ok": True, "ask_id": row["id"], "started": False}) as answer:
            result, status = dashboard._assist_answer_ask(row["id"], None, "楼高", False)
        self.assertEqual((status, result["ok"]), (200, True))
        self.assertEqual(answer.call_args[0][1:], (row["id"], None, "楼高"))

    def test_a_push_confirmation_waits_for_the_owners_clear_word(self) -> None:
        db = self.home.bots_db
        row = botstore.create_ask(db, None, "glm54", "home-glm54", "在 GitLab 上建合并请求吗？", options=("创建 MR", "不创建"), kind="push_confirm")
        with mock.patch.object(dashboard.bothost, "answer", return_value={"ok": True}) as answer:
            refused, status = dashboard._assist_answer_ask(row["id"], 0, "", False)
            self.assertEqual((status, refused["ok"]), (200, False))
            self.assertEqual(refused["error"], "这是对外动作：先把要发出去的内容告诉主人，等主人明确确认后再试。")
            answer.assert_not_called()
            confirmed, status = dashboard._assist_answer_ask(row["id"], 0, "确认", True)
        self.assertEqual((status, confirmed["ok"]), (200, True))
        self.assertEqual(answer.call_args[0][1:], (row["id"], 0, "确认"))
        missing, status = dashboard._assist_answer_ask("no-such-ask", None, "", False)
        self.assertEqual((status, missing["ok"]), (200, False))
        self.assertTrue(missing["error"])


class GitlabRouteTest(PanelCase):
    """The GitLab account and pull routes hand the token straight to botgit and never echo it."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = self.use_panel()

    def test_the_account_route_checks_or_saves_with_what_the_page_sent(self) -> None:
        listed = {"ok": True, "host": "git.example", "default_host": "git.hunliji.com", "has_token": True, "from_shell": False, "account": "tester", "repo_root": "/tmp/repos", "repos": 0}
        with mock.patch.object(dashboard.botgit, "account", return_value=listed) as account:
            code, answer = self.panel.get("/api/gitlab/account")
        self.assertEqual((code, answer), (200, listed))
        self.assertEqual(account.call_args[0][1:], ("status",))
        saved = {"ok": True, "message": "存好了"}
        with mock.patch.object(dashboard.botgit, "account", return_value=saved) as account:
            code, answer = self.panel.post("/api/gitlab/account", {"host": "git.example", "token": "placeholder-token"})
        self.assertEqual((code, answer), (200, saved))
        self.assertEqual(account.call_args[0][1:], ("save", "git.example", "placeholder-token", ""))
        self.assertNotIn("placeholder-token", json.dumps(answer))
        # The page may change only where the snapshots go, with no token and no address in the request.
        with mock.patch.object(dashboard.botgit, "account", return_value=saved) as account:
            code, answer = self.panel.post("/api/gitlab/account", {"root": "/tmp/snapshots"})
        self.assertEqual((code, answer), (200, saved))
        self.assertEqual(account.call_args[0][1:], ("save", "", "", "/tmp/snapshots"))
        verified = {"ok": True, "username": "tester", "message": "能通"}
        with mock.patch.object(dashboard.botgit, "account", return_value=verified) as account:
            code, answer = self.panel.post("/api/gitlab/account", {"host": "git.example", "token": "placeholder-token", "verify_only": True})
        self.assertEqual((code, answer), (200, verified))
        self.assertEqual(account.call_args[0][1:], ("verify", "git.example", "placeholder-token", ""))

    def test_the_dirs_route_lists_the_folders_under_the_path_asked(self) -> None:
        listed = {"ok": True, "path": "/tmp", "parent": "/", "dirs": [{"name": "repos", "path": "/tmp/repos"}], "truncated": False}
        with mock.patch.object(dashboard.botgit, "list_dirs", return_value=listed) as dirs:
            code, answer = self.panel.get("/api/gitlab/dirs?path=%2Ftmp")
        self.assertEqual((code, answer), (200, listed))
        self.assertEqual(dirs.call_args[0][1:], ("/tmp",))
        with mock.patch.object(dashboard.botgit, "list_dirs", return_value=listed) as dirs:
            code, answer = self.panel.get("/api/gitlab/dirs")
        self.assertEqual((code, answer), (200, listed))
        self.assertEqual(dirs.call_args[0][1:], ("",))
        # A folder that cannot be read is said so, not shown as an empty one.
        refused = {"ok": False, "error": "没有权限读这个文件夹。"}
        with mock.patch.object(dashboard.botgit, "list_dirs", return_value=refused):
            code, answer = self.panel.get("/api/gitlab/dirs?path=%2Fprivate")
        self.assertEqual((code, answer), (200, refused))

    def test_only_the_panels_page_may_change_the_gitlab_account(self) -> None:
        self.assertEqual(self.panel.post("/api/gitlab/account", {"token": "x"}, marker=False)[0], 403)
        self.assertEqual(self.panel.post("/api/gitlab/pull", {}, marker=False)[0], 403)
        self.assertEqual(self.panel.post("/api/gitlab/account", {"token": "x"}, origin="https://elsewhere.example")[0], 403)

    def test_the_pull_routes_report_and_start_the_pull(self) -> None:
        listed = {"ok": True, "running": False, "job": "", "total": 0, "done": 0, "current": "", "cloned": 0, "updated": 0, "current_count": 0, "skipped": 0, "failed": 0, "problems": [], "started_at": "", "ended_at": "", "error": ""}
        with mock.patch.object(dashboard.botgit, "pull_status", return_value=listed) as pull:
            code, answer = self.panel.get("/api/gitlab/pull")
        self.assertEqual((code, answer), (200, listed))
        self.assertEqual(pull.call_args[0][1:], ())
        started = {"ok": True, "started": True, "job": "job-1"}
        with mock.patch.object(dashboard.botgit, "start_pull", return_value=started) as start:
            code, answer = self.panel.post("/api/gitlab/pull", {})
        self.assertEqual((code, answer), (200, started))
        self.assertEqual(start.call_args[0][1:], ())


class PanelScriptTest(unittest.TestCase):
    def test_the_panel_exports_nothing_for_an_empty_line(self) -> None:
        # A blank AGENT_SCOPE_SLS_API_KEY in the environment reads as a set key to the key helper,
        # which then never looks at the key file: every query from a panel-started Worker would fail.
        panel = load("scripts/run_dashboard.py")
        with tempfile.TemporaryDirectory(prefix="hlj-panel-env-") as tmp, mock.patch.dict(os.environ):
            home = Path(tmp).resolve()
            (home / ".env").write_text("AGENT_SCOPE_SLS_API_KEY=\nHLJ_PANEL_PORT=9121\n", encoding="utf-8")
            os.environ.pop("HLJ_PANEL_PORT", None)
            with mock.patch.object(panel.launcher, "default_home", return_value=home), mock.patch.object(panel, "runpy") as run:
                panel.main()
            run.run_path.assert_called_once()
            self.assertEqual(os.environ.get("HLJ_PANEL_PORT"), "9121")
            self.assertIsNone(os.environ.get("AGENT_SCOPE_SLS_API_KEY"))


if __name__ == "__main__":
    unittest.main()
