#!/usr/bin/env python3
"""The panel serves the overview, takes a question, and lets nothing else start a Worker."""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import socket
import stat
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import suppress
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(relative: str) -> types.ModuleType:
    """Import a script from this repository under a throwaway module name."""
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_test_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


launcher = load("plugins/hlj-team/launcher.py")
store = load("plugins/hlj-team/store.py")
dashboard = load("plugins/hlj-team/dashboard.py")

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

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
IDENTITY = {"platform": "panel", "chat_id": "panel", "chat_type": "dm", "user_id": "测试"}
QUESTION = {"question": "订单 C33012184nODXv2 付款失败", "task_type": "debug", "environment": "prod", "service": "order", "keyword": "C33012184nODXv2", "minutes": 60, "limit": 20}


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
        dashboard.HOME, dashboard.DEMO = home, demo
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        self.port = self.server.server_address[1]
        dashboard.PORT = self.port
        self.origin = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def call(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
        request = urllib.request.Request(self.origin + urllib.parse.quote(path, safe="/?=&"), data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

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
        dashboard.DEMO = False


class Home:
    """A home directory with a stub Worker in place of the real one, and nothing configured."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="hlj-panel-")
        self.root = Path(self._tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.stub = self.root / "stub_worker.py"
        self.stub.write_text(STUB_WORKER, encoding="utf-8")
        self.config = launcher.worker_config(self.home)
        launcher.ensure_dirs(self.config)

    def task(self, status: str = "queued", question: str = "订单 C33012184nODXv2 付款失败") -> str:
        created = store.create_task(self.config["db"], IDENTITY, {**QUESTION, "question": question}, "op-" + status)
        task_id = created["id"]
        if status != "queued":
            store.claim_task(self.config["db"], task_id, "op-" + status)
            store.update_progress(self.config["db"], task_id, "op-" + status, "zcode_result", "ZCode 已生成结果，进入后台校验")
            if status == "succeeded":
                store.set_codex_session(self.config["db"], task_id, "op-" + status, "session-1")
                store.complete_task(self.config["db"], task_id, "op-" + status, "===FEEDBACK===\n给顾问看的话\n===REPORT===\n研发报告", "给顾问看的话", "session-1")
            elif status == "failed":
                store.fail_task(self.config["db"], task_id, "op-" + status, "PROVIDER_UPSTREAM_UNAVAILABLE", "模型中转站返回 HTTP 502")
        return task_id

    def close(self) -> None:
        # A test that leaves a Worker hanging must not leave its processes behind.
        for pid_file in sorted((self.home / "hlj-team" / "logs").glob("*.pid")):
            pid = launcher._supervisor_pid(self.config, pid_file.stem)
            if pid and launcher.alive(pid):
                with suppress(OSError):
                    os.killpg(pid, signal.SIGKILL)
        time.sleep(0.2)
        self._tmp.cleanup()


class PanelCase(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = (dashboard.HOME, dashboard.DEMO, dashboard.PORT)
        self.addCleanup(self._restore)
        self.home = Home()
        self.addCleanup(self.home.close)

    def _restore(self) -> None:
        dashboard.HOME, dashboard.DEMO, dashboard.PORT = self._saved

    def use_stub_worker(self) -> None:
        patcher = mock.patch.dict(os.environ, {"HLJ_WORKER_SCRIPT": str(self.home.stub), "HLJ_MAX_RESTARTS": "0", "HLJ_RESTART_DELAY": "0.2"})
        patcher.start()
        self.addCleanup(patcher.stop)


class PageTest(PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.panel = Panel(self.home.home)
        self.addCleanup(self.panel.close)

    def test_the_page_is_one_file_that_loads_nothing_from_elsewhere(self) -> None:
        with urllib.request.urlopen(self.panel.origin + "/", timeout=10) as response:
            page = response.read().decode("utf-8")
            policy = response.headers.get("Content-Security-Policy") or ""
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIn("connect-src 'self'", policy)
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertNotIn("<script src=", page)
        self.assertNotIn("<link ", page)
        self.assertNotIn("https://", page)
        self.assertNotIn("http://", page)
        self.assertIn(dashboard.MARKER, page)
        self.assertIn("不发到任何群", page)

    def test_the_api_answers_json_that_is_never_cached(self) -> None:
        with urllib.request.urlopen(self.panel.origin + "/api/state", timeout=10) as response:
            self.assertTrue(response.headers.get_content_type().startswith("application/json"))
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(self.panel.get("/api/nothing")[0], 404)


class StateTest(PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.panel = Panel(self.home.home)
        self.addCleanup(self.panel.close)

    def test_an_empty_home_is_empty_not_an_error(self) -> None:
        code, state = self.panel.get("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual((state["runs"], state["counts"]), ([], {"running": 0, "queued": 0, "succeeded": 0, "failed": 0}))
        self.assertEqual(state["source"], {"kind": "live", "home": str(self.home.home)})
        self.assertEqual(set(state["ready"]), {"engine", "ready", "problems", "warnings"})
        code, health = self.panel.get("/api/health")
        self.assertEqual((code, health["ok"], health["source"]), (200, True, "live"))

    def test_every_task_is_listed_with_its_steps_and_how_it_ended(self) -> None:
        done = self.home.task("succeeded", "第一个问题")
        failed = self.home.task("failed", "第二个问题")
        queued = self.home.task("queued", "第三个问题")
        listed = self.panel.get("/api/state")[1]["runs"]
        self.assertEqual([run["id"] for run in listed], [queued, failed, done])
        runs = {run["id"]: run for run in listed}
        self.assertEqual((runs[done]["status"], runs[done]["summary"], runs[done]["current"]), ("succeeded", "给顾问看的话", None))
        self.assertEqual([step["state"] for step in runs[done]["steps"]], ["done", "skipped", "done", "done", "skipped", "skipped", "skipped", "done"])
        self.assertEqual((runs[failed]["status"], runs[failed]["summary"]), ("failed", "PROVIDER_UPSTREAM_UNAVAILABLE：模型中转站返回 HTTP 502"))
        self.assertEqual(runs[queued]["status_label"], "排队中")
        self.assertEqual((runs[done]["question"], runs[done]["type"], runs[done]["source"]), ("第一个问题", "Bug 排障", "面板"))

    def test_a_running_task_whose_process_is_gone_is_shown_as_stalled(self) -> None:
        task_id = self.home.task("running")
        with store._session(self.home.config["db"]) as conn:
            conn.execute("UPDATE tasks SET worker_pid = ? WHERE id = ?", (999_999_999, task_id))
        run = {run["id"]: run for run in self.panel.get("/api/state")[1]["runs"]}[task_id]
        self.assertTrue(run["stale"])
        self.assertEqual((run["current"]["key"], run["current"]["stalled"]), ("check", True))
        self.assertEqual(next(step for step in run["steps"] if step["key"] == "check")["state"], "stalled")
        with store._session(self.home.config["db"]) as conn:
            conn.execute("UPDATE tasks SET worker_pid = ? WHERE id = ?", (os.getpid(), task_id))
        run = {run["id"]: run for run in self.panel.get("/api/state")[1]["runs"]}[task_id]
        self.assertFalse(run["stale"])
        self.assertEqual(next(step for step in run["steps"] if step["key"] == "check")["state"], "running")

    def test_the_detail_is_the_conversation_and_the_end_of_the_log(self) -> None:
        task_id = self.home.task("succeeded")
        workdir = self.home.config["work_root"] / task_id
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "final-result.json").write_text(json.dumps({"valid": True, "supervisor": {"status": "passed", "confidence": 0.8, "triage": {"status": "agreed"}}}), encoding="utf-8")
        log = self.home.config["data_dir"] / "logs" / f"{task_id}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("\n".join(f"第 {number} 行" for number in range(60)), encoding="utf-8")
        code, detail = self.panel.get(f"/api/tasks/{task_id}")
        self.assertEqual(code, 200)
        self.assertEqual([(block["kind"], block.get("step")) for block in detail["blocks"]], [("question", None), ("agent", "analysis"), ("result", None)])
        self.assertEqual((detail["blocks"][-1]["summary"], detail["blocks"][-1]["report"]), ("给顾问看的话", "研发报告"))
        self.assertEqual((detail["log"][0], detail["log"][-1]), ("第 20 行", "第 59 行"))
        self.assertTrue(detail["can_followup"])
        self.assertFalse(detail["demo"])

    def test_a_follow_up_needs_an_ended_task_with_a_session(self) -> None:
        failed = self.home.task("failed")
        running = self.home.task("running")
        self.assertFalse(self.panel.get(f"/api/tasks/{failed}")[1]["can_followup"])
        self.assertFalse(self.panel.get(f"/api/tasks/{running}")[1]["can_followup"])
        code, missing = self.panel.get("/api/tasks/HLJ-没有这个任务")
        self.assertEqual((code, missing["error"]), (404, "没有找到该任务。"))


class GuardTest(PanelCase):
    """The page can start processes, so nothing but the page may post to it."""

    def setUp(self) -> None:
        super().setUp()
        self.panel = Panel(self.home.home)
        self.addCleanup(self.panel.close)

    def rows(self) -> int:
        with store._session(self.home.config["db"]) as conn:
            return conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]

    def test_a_post_without_the_marker_is_refused(self) -> None:
        code, answer = self.panel.post("/api/tasks", QUESTION, marker=False)
        self.assertEqual((code, answer["ok"]), (403, False))
        self.assertEqual(self.rows(), 0)

    def test_a_post_from_another_site_is_refused(self) -> None:
        code, answer = self.panel.post("/api/tasks", QUESTION, origin="https://example.com")
        self.assertEqual((code, answer["ok"]), (403, False))
        self.assertEqual(self.panel.post("/api/tasks", QUESTION, origin="http://127.0.0.1:1")[0], 403)
        self.assertEqual(self.rows(), 0)

    def test_a_request_that_is_not_understood_is_refused(self) -> None:
        self.assertEqual(self.panel.post("/api/tasks", raw=b"not json")[0], 400)
        self.assertEqual(self.panel.post("/api/tasks", raw=b"[1, 2, 3]")[1]["error"], "question 不能为空。")
        self.assertEqual(self.panel.post("/api/tasks/X/launch", {})[0], 404)

    def test_an_oversized_body_is_refused_before_it_is_read(self) -> None:
        with socket.create_connection(("127.0.0.1", self.panel.port), timeout=10) as peer:
            peer.sendall(f"POST /api/attachments HTTP/1.0\r\nHost: 127.0.0.1:{self.panel.port}\r\n{dashboard.MARKER}: 1\r\nContent-Length: {dashboard.MAX_BODY + 1}\r\n\r\n".encode("ascii"))
            status = peer.recv(64).decode("latin-1").splitlines()[0]
        self.assertIn(" 413 ", status)

    def test_an_empty_question_creates_no_task(self) -> None:
        code, answer = self.panel.post("/api/tasks", {**QUESTION, "question": "   "})
        self.assertEqual((code, answer), (200, {"ok": False, "error": "question 不能为空。"}))
        code, answer = self.panel.post("/api/tasks", {**QUESTION, "minutes": 0})
        self.assertEqual(answer["error"], "minutes 必须在 1 到 10080（7 天）之间。")
        self.assertEqual(self.rows(), 0)


class UploadTest(PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.panel = Panel(self.home.home)
        self.addCleanup(self.panel.close)

    def upload(self, name: str, payload: bytes = PNG) -> tuple[int, dict[str, Any]]:
        body, content_type = multipart([("files", name, payload)])
        return self.panel.post("/api/attachments", raw=body, content_type=content_type)

    def test_an_image_is_stored_under_the_home_for_the_next_task(self) -> None:
        code, answer = self.upload("截图 1.png")
        self.assertEqual((code, answer["ok"]), (200, True))
        saved = Path(answer["paths"][0])
        self.assertEqual(saved.parent.parent, (self.home.home / "hlj-team" / "attachments").resolve())
        self.assertEqual(saved.name, "截图_1.png")
        self.assertEqual(saved.read_bytes(), PNG)
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(saved.parent.stat().st_mode), 0o700)

    def test_anything_that_is_not_an_image_is_not_kept(self) -> None:
        body, content_type = multipart([("files", "说明.txt", b"read me"), ("files", "code.py", b"print(1)")])
        code, answer = self.panel.post("/api/attachments", raw=body, content_type=content_type)
        self.assertEqual((code, answer["ok"], answer["paths"]), (200, False, []))
        self.assertIn("png / jpg", answer["error"])
        self.assertFalse((self.home.home / "hlj-team" / "attachments").exists())

    def test_the_same_name_twice_does_not_overwrite_the_first(self) -> None:
        first = Path(self.upload("a.png")[1]["paths"][0])
        second = Path(self.upload("a.png")[1]["paths"][0])
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), PNG)


class RunTest(PanelCase):
    """A question posted the way the page posts it starts a Worker: a stub stands in for the real one."""

    def setUp(self) -> None:
        super().setUp()
        self.use_stub_worker()
        self.panel = Panel(self.home.home)
        self.addCleanup(self.panel.close)

    def test_a_question_from_the_page_becomes_a_task_that_runs_and_shows_its_result(self) -> None:
        body, content_type = multipart([("files", "截图.png", PNG)])
        uploaded = Path(self.panel.post("/api/attachments", raw=body, content_type=content_type)[1]["paths"][0])
        code, answer = self.panel.post("/api/tasks", {**QUESTION, "image_paths": [str(uploaded), "/etc/hosts"]})
        self.assertEqual((code, answer["ok"], answer["status"]), (200, True, "queued"))
        task_id = answer["task_id"]
        finished = wait_until(lambda: store.get_task(self.home.config["db"], task_id)["status"] == "succeeded")
        self.assertTrue(finished, "the stub Worker did not finish")
        row = store.get_task(self.home.config["db"], task_id)
        # Only what the page uploaded travels with the task, and the Worker is told to keep its result here.
        self.assertEqual(row["request"]["image_paths"], [str(uploaded)])
        self.assertEqual((row["platform"], row["chat_id"]), ("panel", "panel"))
        argv = json.loads((self.home.config["work_root"] / task_id / "argv.json").read_text(encoding="utf-8"))
        self.assertNotIn("--deep-report-target", argv)
        runs = {run["id"]: run for run in self.panel.get("/api/state")[1]["runs"]}
        self.assertEqual((runs[task_id]["status"], runs[task_id]["summary"]), ("succeeded", "桩结论"))
        detail = self.panel.get(f"/api/tasks/{task_id}")[1]
        self.assertEqual([block["kind"] for block in detail["blocks"]], ["question", "agent", "agent", "result"])
        self.assertTrue(detail["can_followup"])
        self.assertTrue(any(line.startswith("=====") for line in detail["log"]))

    def test_a_follow_up_runs_the_worker_again_in_the_same_task(self) -> None:
        task_id = self.panel.post("/api/tasks", QUESTION)[1]["task_id"]
        self.assertTrue(wait_until(lambda: store.get_task(self.home.config["db"], task_id)["status"] == "succeeded"))
        code, answer = self.panel.post(f"/api/tasks/{task_id}/followup", {"question": "这个订单后来补单成功了吗"})
        self.assertEqual((code, answer["ok"], answer["task_id"]), (200, True, task_id))
        self.assertTrue(wait_until(lambda: store.get_task(self.home.config["db"], task_id)["operation"] == "followup" and store.get_task(self.home.config["db"], task_id)["status"] == "succeeded"))
        blocks = self.panel.get(f"/api/tasks/{task_id}")[1]["blocks"]
        self.assertEqual([block["kind"] for block in blocks][:2], ["question", "followup"])
        self.assertEqual(blocks[1]["text"], "这个订单后来补单成功了吗")

    def test_a_running_task_can_be_stopped_from_the_page(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": "hang"}):
            task_id = self.panel.post("/api/tasks", QUESTION)[1]["task_id"]
            self.assertTrue(wait_until(lambda: store.get_task(self.home.config["db"], task_id)["status"] == "running"))
            code, answer = self.panel.post(f"/api/tasks/{task_id}/stop", {})
        self.assertEqual((code, answer["ok"]), (200, True))
        row = store.get_task(self.home.config["db"], task_id)
        self.assertEqual((row["status"], row["failure_code"]), ("failed", "CANCELLED"))
        self.assertEqual(self.panel.post(f"/api/tasks/{task_id}/stop", {})[1]["ok"], False)

    def test_a_bad_request_never_starts_a_worker(self) -> None:
        self.assertEqual(self.panel.post("/api/tasks", {"question": ""})[1]["ok"], False)
        self.assertEqual(self.panel.post("/api/tasks/HLJ-没有/followup", {"question": "继续"})[1]["ok"], False)
        self.assertEqual(list((self.home.home / "hlj-team" / "logs").glob("*.pid")), [])


class DemoTest(PanelCase):
    def test_the_demo_shows_scripted_tasks_and_says_so(self) -> None:
        self.panel = Panel(self.home.home, demo=True)
        self.addCleanup(self.panel.close)
        code, state = self.panel.get("/api/state")
        self.assertEqual(code, 200)
        # Eight scripted tasks and one whose process is gone.
        self.assertEqual((state["source"], len(state["runs"])), ({"kind": "demo", "home": None}, len(dashboard.runview.DEMO_SCRIPTS) + 1))
        self.assertEqual({run["id"] for run in state["runs"]}, {f"DEMO-{number:02d}" for number in range(1, 10)})
        self.assertEqual([len(run["steps"]) for run in state["runs"]], [8] * 9)
        self.assertTrue(self.panel.get("/api/health")[1]["ok"])
        self.assertEqual(self.panel.get("/api/health")[1]["source"], "demo")

    def test_the_demo_refuses_to_start_anything(self) -> None:
        self.panel = Panel(self.home.home, demo=True)
        self.addCleanup(self.panel.close)
        for path, payload in (("/api/tasks", QUESTION), ("/api/tasks/DEMO-01/followup", {"question": "继续"}), ("/api/tasks/DEMO-01/stop", {})):
            code, answer = self.panel.post(path, payload)
            self.assertEqual((code, answer["ok"]), (409, False))
            self.assertIn("--demo", answer["error"])

    def test_the_snapshot_holds_the_whole_demo_in_one_file(self) -> None:
        self.panel = Panel(self.home.home, demo=True)
        self.addCleanup(self.panel.close)
        target = self.home.root / "demo.html"
        dashboard.snapshot(target)
        page = target.read_text(encoding="utf-8")
        self.assertIn("window.__HLJ_ANSWERS__=", page)
        self.assertIn('"/api/tasks/DEMO-09":{', page.replace(" ", ""))
        self.assertNotIn("<script src=", page)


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
