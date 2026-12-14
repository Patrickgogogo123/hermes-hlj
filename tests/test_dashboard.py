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
TEAM = ["m4", "qwen", "ds", "glm", "glm54"]
# What this machine has configured must not colour a test: a home of the test's own is all it sees.
SETTINGS = ("ZHIPU_API_KEY", "MINIMAX_API_KEY", "DASHSCOPE_API_KEY", "HLJ_BOT_PUSH", "HLJ_FEEDBACK_WEBHOOK_URL", "HLJ_DEEP_WEBHOOK_URL")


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
        self.assertEqual([bot["id"] for bot in state["bots"]], TEAM)
        self.assertTrue(all((bot["status"], bot["place"], bot["needs_you"], bot["line"]) == ("idle", None, 0, bot["purpose"]) for bot in state["bots"]))
        self.assertEqual((state["items"], state["counts"]), ([], {"needs_you": 0, "working": 0, "waiting": 0, "planned": 0}))
        self.assertEqual(state["source"], {"kind": "live", "home": str(self.home.home)})
        self.assertEqual(state["bots"][0]["avatar_src"], "/api/avatars/m4")
        # Nothing is configured here: the page says so by name, and a push waits for the owner's word.
        self.assertEqual(set(state["ready"]), {"ready", "problems", "warnings", "push"})
        self.assertEqual((state["ready"]["ready"], state["ready"]["problems"], state["ready"]["push"]), (False, ["五个 bot 都没有配置模型密钥"], "ask"))
        self.assertTrue(any("代码快照" in warning for warning in state["ready"]["warnings"]))
        self.assertTrue(any("群机器人地址" in warning for warning in state["ready"]["warnings"]))
        # A bot's chat opens empty before anything was ever said in it.
        code, chat = self.panel.get("/api/chats/home-m4")
        self.assertEqual((code, chat["blocks"], chat["live_turn"]), (200, [], None))
        self.assertEqual((chat["chat"]["id"], chat["chat"]["unread"], chat["bot"]["name"], chat["avatar_src"]), ("home-m4", 0, "M4", "/api/avatars/m4"))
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
        self.assertEqual((code, view["bot"]["name"], view["bot"]["role"], view["bot"]["model"]), (200, "M4", "intake", "MiniMax-M4"))
        # The key is named, and whether it is there; its value never leaves the process.
        self.assertEqual(set(view["bot"]), {"id", "name", "role", "model", "provider", "color", "avatar", "purpose", "soul", "home", "key_name", "has_key"})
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

    def test_a_bot_without_a_picture_has_its_initial_and_a_picture_is_served_as_itself(self) -> None:
        code, body, headers = self.panel.raw("GET", "/api/avatars/m4")
        self.assertEqual((code, headers.get("Content-Type")), (200, "image/svg+xml"))
        self.assertIn(b">M</text>", body)
        # A picture opened on its own must not be able to run anything there.
        self.assertEqual(headers.get("Content-Security-Policy"), "default-src 'none'; style-src 'unsafe-inline'")
        assets = Path(self.home.bot_config()["bots_root"]) / "assets"
        assets.mkdir(parents=True)
        (assets / "m4.png").write_bytes(PNG)
        code, body, headers = self.panel.raw("GET", "/api/avatars/m4")
        self.assertEqual((code, body, headers.get("Content-Type")), (200, PNG, "image/png"))
        self.assertEqual(self.panel.get("/api/avatars/nobody")[0], 404)

    def test_a_picture_named_in_a_bots_settings_is_taken_only_from_the_assets_folder(self) -> None:
        config = self.home.bot_config()
        (config["data_dir"] / "secret.png").write_bytes(PNG)
        (config["bots_root"] / "m4").mkdir(parents=True)
        (config["bots_root"] / "m4" / "bot.json").write_text(json.dumps({"name": "小蜜蜂", "avatar": "../secret.png"}), encoding="utf-8")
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
        self.assertEqual([line["line"] for line in view["timeline"]], ["M4 建了这件事", "DS：已计划 → 需要你", "你：需要你 → 已完成（你标记为已完成）"])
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
        self.assertEqual((view["reporter"], view["group_name"], view["happened_at"], view["owner_name"]), ("楼高", "门店新系统-反馈群", "11:20 左右", "M4"))
        self.assertEqual((view["reports"], view["judge"], view["verdict"], view["asks"]), ([], None, None, []))
        self.assertEqual([(line["who"], line["line"]) for line in view["timeline"]], [("M4", "M4 建了这件事")])
        listing = self.panel.get("/api/state")[1]["items"]
        self.assertEqual([(row["number"], row["stage"], row["group"]) for row in listing], [(1, "等 M4 派发", "planned")])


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
        self.assertEqual([warning for warning in ready["warnings"] if "日志查询密钥" not in warning], ["没有密钥、暂时不能干活的有：M4、Qwen、DS", "没有代码快照，定位 bot 只能依据日志", "没有配置群机器人地址，裁定结果推不回群"])
        logs = list((self.home.home / "hlj-team" / "logs").glob("bot-*.log"))
        self.assertEqual(len(logs), 1)
        self.assertNotIn(secret, logs[0].read_text(encoding="utf-8"))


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
        self.assertEqual({row["number"]: row["status"] for row in state["items"]}, {1: "done", 2: "canceled", 3: "needs_you", 4: "needs_you", 5: "needs_you", 6: "working"})
        self.assertEqual(state["counts"], {"needs_you": 3, "working": 1, "waiting": 0, "planned": 0, "closed": 2})
        bots = {bot["id"]: bot for bot in state["bots"]}
        self.assertEqual((bots["m4"]["status"], bots["m4"]["line"], bots["m4"]["place"]), ("working", "正在回复", None))
        self.assertEqual((bots["ds"]["status"], bots["ds"]["line"], bots["ds"]["place"]), ("working", "正在回复", "#6"))
        # GLM 5.4 ruled on #4 and its push is still to be confirmed: no bot waits for a person.
        self.assertEqual((bots["glm54"]["status"], bots["glm54"]["line"], bots["glm54"]["needs_you"]), ("ruled", "已裁定", 1))
        # Qwen handed in its report on #6 and waits for the ruling; DS and GLM are at work in #6.
        self.assertEqual((bots["qwen"]["status"], bots["qwen"]["line"], bots["glm"]["status"]), ("waiting", "等裁定", "working"))
        # One open question on DS's side and one push waiting for a word on GLM 5.4's.
        self.assertEqual([(bot["id"], bot["needs_you"]) for bot in state["bots"] if bot["needs_you"]], [("ds", 1), ("glm54", 1)])
        code, health = panel.get("/api/health")
        self.assertEqual((code, health["ok"], health["source"], health["home"]), (200, True, "demo", None))

    def test_the_demo_is_read_the_way_a_live_home_is(self) -> None:
        panel = self.use_panel(demo=True)
        chat = panel.get("/api/chats/item-4-glm54")[1]
        self.assertEqual([block["type"] for block in chat["blocks"]], ["message", "turn", "message", "card"])
        card = chat["blocks"][-1]
        self.assertEqual((card["ask_state"], card["question"], card["options"], card["recommended"]), ("open", "这两段稿子推到群里吗？", ["推送", "不推送"], 0))
        item = panel.get("/api/items/4")[1]
        self.assertEqual((item["title"], item["status"], item["reporter"], item["group_name"]), ("已推荐商家群内不弹消息", "needs_you", "书瑶", "新云犀-使用反馈群"))
        self.assertEqual([report["name"] for report in item["reports"]], ["Qwen", "DS", "GLM"])
        self.assertTrue(item["drafts"]["feedback"].startswith("书瑶，查到了"))
        self.assertEqual([(push["target"], push["status"]) for push in item["pushes"]], [("feedback", "draft"), ("deep", "draft")])
        self.assertEqual([(ask["kind"], ask["bot_id"]) for ask in item["asks"]], [("push_confirm", "glm54")])
        finished = panel.get("/api/items/1")[1]
        self.assertEqual((finished["status"], finished["verdict"]["decision"], [push["status"] for push in finished["pushes"]]), ("done", "adopt", ["sent", "sent"]))
        self.assertIsNotNone(panel.get("/api/chats/item-6-ds")[1]["live_turn"])
        m4 = panel.get("/api/bots/m4")[1]
        self.assertEqual((m4["home"]["headline"], m4["home"]["automations"][0]["label"], m4["home"]["automations"][0]["enabled"]), ("3 个需要你", "扫群", False))
        glm54 = panel.get("/api/bots/glm54")[1]
        # Its own chat first, then one chat per item it ruled on, the latest first.
        self.assertEqual([chat["id"] for chat in glm54["chats"]], ["home-glm54", "item-4-glm54", "item-3-glm54", "item-1-glm54"])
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
        self.assertEqual({key.split("/")[2] for key in answers}, {"state", "bots", "chats", "items"})
        self.assertEqual([key for key in answers if key.startswith("/api/state")], ["/api/state"])
        for bot_id in TEAM:
            self.assertIn(f"/api/bots/{bot_id}", answers)
            for chat in answers[f"/api/bots/{bot_id}"]["chats"]:
                self.assertIn(f"/api/chats/{chat['id']}", answers)
                self.assertTrue(answers[f"/api/chats/{chat['id']}"]["avatar_src"].startswith("data:image/svg+xml;base64,"))
        self.assertTrue(all(row["avatar_src"].startswith("data:image/svg+xml;base64,") for row in answers["/api/state"]["bots"]))
        for row in answers["/api/state"]["items"]:
            self.assertIn(f"/api/items/{row['number']}", answers)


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
