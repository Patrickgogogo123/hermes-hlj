#!/usr/bin/env python3
"""The panel: one local page that shows every task as a pipeline of agents and takes questions.

It reads the task database and the files in each task directory, and starts Workers
through launcher.py. It listens on 127.0.0.1 only: the page can start processes, so it
is never served to a network.

    python3 dashboard.py            # the home's own tasks
    python3 dashboard.py --demo     # scripted tasks that walk the same pipeline
    python3 dashboard.py --snapshot out.html   # the demo page as one file, for review
"""

from __future__ import annotations

import argparse
import email.parser
import email.policy
import json
import os
import re
import sqlite3
import sys
import urllib.parse
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import launcher  # noqa: E402
import runview  # noqa: E402

HOME = launcher.default_home()
HOST = os.environ.get("HLJ_PANEL_HOST", "127.0.0.1")
PORT = int(os.environ.get("HLJ_PANEL_PORT", "9120"))
DEMO = False
# A page on another site cannot set a custom header, so this one separates the panel's
# own requests from anything a visited page might post to 127.0.0.1.
MARKER = "X-HLJ-Panel"
ARTIFACTS = ("verification", "validation_error", "final_result", "provider_route", "triage", "signal_errors", "mcode_run")
MAX_BODY = 130 * 1024 * 1024  # six screenshots of twenty megabytes, with room for the multipart framing


def _config() -> dict:
    return launcher.worker_config(HOME)


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_config()["db"]), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


_ARTIFACT_CACHE: dict[str, tuple[tuple[int, int], object]] = {}


def _artifact(path: Path) -> object | None:
    """A task artifact, parsed once per (mtime, size).

    The page polls every second and lists a couple of hundred tasks, which meant
    re-reading and re-parsing several JSON files per task per poll.
    """
    try:
        stat = path.stat()
    except OSError:
        return None
    key = str(path)
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _ARTIFACT_CACHE.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        value = None
    if len(_ARTIFACT_CACHE) >= 1024:
        _ARTIFACT_CACHE.clear()
    _ARTIFACT_CACHE[key] = (stamp, value)
    return value


def _row_task(row: sqlite3.Row) -> tuple[dict, dict]:
    task = dict(row)
    try:
        task["request"] = json.loads(task.pop("request_json"))
    except (KeyError, json.JSONDecodeError):
        task["request"] = {}
    try:
        task["progress_history"] = json.loads(task.get("progress_history") or "[]")
    except (TypeError, json.JSONDecodeError):
        task["progress_history"] = []
    workdir = _config()["work_root"] / str(task.get("id") or "")
    files = {
        "verification": "verification-attempts.json", "validation_error": "validation-error.json", "final_result": "final-result.json",
        "provider_route": "provider-route.json", "triage": "triage-result.json", "signal_errors": "signal-errors.json", "mcode_run": "mcode-run.json",
    }
    return task, {name: _artifact(workdir / filename) for name, filename in files.items()}


def _entries() -> list[tuple[dict, dict]]:
    """Every task with its artifacts, newest first."""
    if DEMO:
        return runview.demo_tasks()
    db = _config()["db"]
    if not db.exists():
        return []
    try:
        with _connect() as conn:
            # Newest first; tasks created in the same second keep the order they were created in.
            rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC, rowid DESC LIMIT 200").fetchall()
    except sqlite3.Error:
        return []
    return [_row_task(row) for row in rows]


def _is_stale(task: dict) -> bool:
    # A scripted task says so itself; a real one is asked whether its process still exists. While
    # the supervisor is restarting a Worker that vanished, the task is not stalled.
    if DEMO:
        return bool(task.get("worker_stale"))
    return task.get("status") == "running" and not launcher.alive(task.get("worker_pid")) and not launcher.supervisor_alive(_config(), task.get("id"))


def _run(task: dict, artifacts: dict) -> dict:
    """One task as the overview lists it."""
    stale = _is_stale(task)
    view = runview.derive({**task, "worker_stale": stale}, artifacts)
    request = task.get("request") or {}
    status = view["status"]
    if status == "succeeded":
        summary = task.get("result_summary") or ""
    elif status == "failed":
        summary = f"{task.get('failure_code') or '失败'}：{task.get('failure_message') or ''}".strip("：")
    else:
        summary = ""
    return {
        "id": task.get("id"), "status": status, "status_label": view["status_label"],
        "question": request.get("question") or "未填写问题",
        "type": runview.TYPE_LABEL.get(str(request.get("task_type") or ""), "任务"),
        "service": request.get("service") or "", "environment": request.get("environment") or "",
        "source": runview.SOURCE_LABEL.get(str(task.get("platform") or ""), str(task.get("platform") or "")),
        "created_at": task.get("created_at"), "updated_at": task.get("progress_updated_at") or task.get("updated_at"),
        "stale": stale, "restart_count": task.get("worker_restart_count") or 0,
        "steps": view["steps"], "current": view["current"], "elapsed": view["elapsed"], "repairs": view["repairs"],
        "summary": summary, "session": bool(task.get("codex_session_id")), "images": len(request.get("image_paths") or []),
    }


def state() -> dict:
    """Everything the overview needs, in one answer."""
    entries = _entries()
    runs = [_run(task, artifacts) for task, artifacts in entries]
    counts = {status: sum(1 for run in runs if run["status"] == status) for status in ("running", "queued", "succeeded", "failed")}
    return {
        "now": datetime.now(timezone.utc).isoformat(),
        "source": {"kind": "demo" if DEMO else "live", "home": None if DEMO else str(HOME)},
        # The demo page shows the pipeline, not this machine: it claims nothing about the engine.
        "ready": {"engine": "zcode", "ready": True, "problems": [], "warnings": []} if DEMO else launcher.readiness(_config()),
        "counts": counts, "runs": runs,
    }


def detail(task_id: str) -> dict | None:
    for task, artifacts in _entries():
        if task.get("id") != task_id:
            continue
        blocks = runview.conversation(task, artifacts)
        log = _config()["data_dir"] / "logs" / f"{task_id}.log"
        tail: list[str] = []
        if log.is_file():
            try:
                tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
            except OSError:
                tail = []
        finished = task.get("status") in {"succeeded", "failed"}
        return {
            "id": task_id, "status": task.get("status"), "stale": _is_stale(task), "blocks": blocks, "log": tail,
            "can_followup": finished and bool(task.get("codex_session_id")), "demo": DEMO,
        }
    return None


def save_uploads(body: bytes, content_type: str) -> tuple[list[str], str | None]:
    """Screenshots sent from the page, stored under the home's upload directory for the next task."""
    message = email.parser.BytesParser(policy=email.policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    )
    root = _config()["data_dir"] / "attachments" / uuid.uuid4().hex[:12]
    saved: list[str] = []
    for part in message.iter_parts():
        filename = part.get_filename()
        payload = part.get_payload(decode=True)
        if not filename or payload is None:
            continue
        suffix = Path(filename).suffix.lower()
        if suffix not in launcher.IMAGE_EXTENSIONS or not 0 < len(payload) <= launcher.MAX_IMAGE_BYTES:
            continue
        if len(saved) >= launcher.MAX_IMAGES:
            break
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        safe = re.sub(r"[^\w.-]+", "_", Path(filename).name, flags=re.UNICODE)[:80] or "screenshot"
        target = root / safe
        target.write_bytes(payload)
        os.chmod(target, 0o600)
        saved.append(str(target))
    if not saved and root.exists():
        root.rmdir()
    return saved, None if saved or not body else "没有可用的图片：只收 png / jpg / jpeg / webp / gif / bmp，每张不超过 20MB，最多 6 张。"


def _json(handler: BaseHTTPRequestHandler, value: object, status: int = 200) -> None:
    body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(body)


def _origin_ok(handler: BaseHTTPRequestHandler) -> bool:
    origin = handler.headers.get("Origin")
    if not origin:
        return True
    try:
        host = urllib.parse.urlparse(origin).netloc
    except ValueError:
        return False
    return host == handler.headers.get("Host")


def _body(handler: BaseHTTPRequestHandler) -> bytes | None:
    try:
        length = int(handler.headers.get("Content-Length") or "0")
    except ValueError:
        return None
    if length < 0 or length > MAX_BODY:
        return None
    return handler.rfile.read(length) if length else b""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/state":
            _json(self, state())
            return
        if path == "/api/health":
            _json(self, {"ok": True, "source": "demo" if DEMO else "live", "home": None if DEMO else str(HOME), "port": PORT})
            return
        if path.startswith("/api/tasks/"):
            found = detail(urllib.parse.unquote(path[len("/api/tasks/"):]))
            _json(self, found if found else {"error": "没有找到该任务。"}, 200 if found else 404)
            return
        if path in {"/", "/index.html"}:
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
            return
        _json(self, {"error": "not found"}, 404)

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        # Only the panel's own page can post here: it sets a header no other page can,
        # and its origin always matches the host it was loaded from.
        if self.headers.get(MARKER) != "1" or not _origin_ok(self):
            _json(self, {"ok": False, "error": "只接受面板页面自己发出的请求。"}, 403)
            return
        body = _body(self)
        if body is None:
            _json(self, {"ok": False, "error": "请求体过大或格式不对。"}, 413)
            return
        if DEMO:
            _json(self, {"ok": False, "error": "演示模式只用来查看。去掉 --demo 启动面板，才能真的起任务。"}, 409)
            return
        if path == "/api/attachments":
            paths, error = save_uploads(body, self.headers.get("Content-Type") or "")
            _json(self, {"ok": not error, "paths": paths, "error": error})
            return
        try:
            payload = json.loads(body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            _json(self, {"ok": False, "error": "请求不是合法的 JSON。"}, 400)
            return
        if not isinstance(payload, dict):
            payload = {}
        try:
            if path == "/api/tasks":
                _json(self, launcher.dispatch(_config(), payload))
                return
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "tasks"]:
                task_id, action = urllib.parse.unquote(parts[2]), parts[3]
                if action == "followup":
                    _json(self, launcher.queue_followup(_config(), task_id, str(payload.get("question") or "")))
                    return
                if action == "stop":
                    _json(self, launcher.stop(_config(), task_id))
                    return
                if action == "restart":
                    _json(self, launcher.restart(_config(), task_id))
                    return
        except OSError as exc:
            _json(self, {"ok": False, "error": f"本机操作失败：{type(exc).__name__}"}, 500)
            return
        _json(self, {"error": "not found"}, 404)

    def log_message(self, format: str, *args: object) -> None:
        return


def snapshot(destination: Path) -> None:
    """The demo page as one file: the same HTML, with the demo answers embedded instead of fetched."""
    answers = {"/api/state": state()}
    for task_id in [task["id"] for task, _ in runview.demo_tasks()]:
        answers[f"/api/tasks/{task_id}"] = detail(task_id)
    shim = (
        "<script>window.__HLJ_ANSWERS__=" + json.dumps(answers, ensure_ascii=False).replace("</", "<\\/") + ";"
        "window.fetch=function(url,options){var a=window.__HLJ_ANSWERS__;var u=String(url).split('?')[0];"
        "return Promise.resolve({ok:u in a,status:u in a?200:404,json:function(){return Promise.resolve(a[u]||{error:'not found'});}});};</script>"
    )
    destination.write_text(PAGE.replace("<script>\nconst", shim + "\n<script>\nconst", 1), encoding="utf-8")


def main() -> int:
    global DEMO, HOME, HOST, PORT
    parser = argparse.ArgumentParser(description="HLJ 编排面板")
    parser.add_argument("--demo", action="store_true", help="scripted tasks instead of the home's own")
    parser.add_argument("--home", default=str(HOME), help="where tasks and settings live (default: $HLJ_HOME)")
    parser.add_argument("--host", help="address to listen on (default: HLJ_PANEL_HOST or 127.0.0.1)")
    parser.add_argument("--port", type=int, help="port to listen on (default: HLJ_PANEL_PORT or 9120)")
    parser.add_argument("--snapshot", metavar="FILE", help="write the demo page as one HTML file and exit")
    args = parser.parse_args()
    HOME = Path(args.home).expanduser().resolve()
    # The home's own settings come first, so its port is honoured unless the caller named one.
    # An empty line exports nothing: left in the environment it would read as a set, blank key.
    for key, value in launcher.load_env(HOME / ".env").items():
        if value.strip():
            os.environ.setdefault(key, value)
    HOST = args.host or os.environ.get("HLJ_PANEL_HOST", HOST)
    PORT = args.port or int(os.environ.get("HLJ_PANEL_PORT", PORT))
    if args.snapshot:
        DEMO = True
        snapshot(Path(args.snapshot).expanduser().resolve())
        print(f"wrote {args.snapshot}")
        return 0
    DEMO = args.demo
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        raise SystemExit(f"cannot listen on http://{HOST}:{PORT}: {exc}. Set HLJ_PANEL_PORT to a free port.")
    print(f"HLJ panel listening on http://{HOST}:{PORT} ({'demo' if DEMO else str(HOME)})", flush=True)
    server.serve_forever()
    return 0


PAGE = r'''<!doctype html>
<html lang="zh-CN" data-zcode-design data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HLJ 编排面板</title>
<style>
:root{
  color-scheme:dark;
  --font:"PingFang SC",-apple-system,BlinkMacSystemFont,"Hiragino Sans GB","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
  --mono:"SF Mono",SFMono-Regular,ui-monospace,Menlo,Consolas,monospace;
  --bg:#0a0a0a;--surface:#141414;--raised:#1c1c1c;--hover:#232323;
  --line:#262626;--line-strong:#525252;
  --text:#ededed;--muted:#a3a3a3;--faint:#8f8f8f;
  --accent:#1447e6;--accent-text:#9dbcff;--accent-soft:#101c45;
  --ok:#4ade80;--ok-soft:#0d2a18;--warn:#fbbf24;--warn-soft:#2b2109;--fail:#f87171;--fail-soft:#2d1414;
  --radius:10px;--radius-sm:6px;--shadow:0 12px 40px rgba(0,0,0,.5);--pulse:2s;
}
[data-theme="light"]{
  color-scheme:light;
  --bg:#fafafa;--surface:#ffffff;--raised:#f5f5f5;--hover:#ececec;
  --line:#e5e5e5;--line-strong:#a3a3a3;
  --text:#0a0a0a;--muted:#525252;--faint:#6b6b6b;
  --accent:#1447e6;--accent-text:#1447e6;--accent-soft:#e9eefc;
  --ok:#15803d;--ok-soft:#e6f5eb;--warn:#92580a;--warn-soft:#fbf1d5;--fail:#b91c1c;--fail-soft:#fdeaea;
  --shadow:0 12px 40px rgba(0,0,0,.16);
}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 var(--font);display:flex;flex-direction:column;overflow:hidden}
button,input,select,textarea{font:inherit;color:inherit}
button{cursor:pointer}
[hidden]{display:none!important}
.icon{flex:none;vertical-align:-3px}
.skip{position:absolute;left:-999px;top:8px;padding:8px 12px;background:var(--accent);color:#fff;border-radius:var(--radius-sm);z-index:20}
.skip:focus{left:8px}
.mono{font-family:var(--mono);font-size:12px}
.muted{color:var(--muted)}
.faint{color:var(--faint)}

.topbar{flex:none;height:56px;display:flex;align-items:center;gap:16px;padding:0 20px;background:var(--surface);border-bottom:1px solid var(--line)}
.topbar h1{margin:0;font-size:15px;font-weight:600;white-space:nowrap}
.topbar .lead{color:var(--muted);font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1;min-width:0}
.pill{display:inline-flex;align-items:center;gap:6px;padding:3px 9px;border:1px solid var(--line);border-radius:999px;font-size:12px;white-space:nowrap;background:var(--raised)}
.pill.ok{border-color:var(--ok);color:var(--ok)}
.pill.warn{border-color:var(--warn);color:var(--warn)}
.pill.demo{border-color:var(--accent-text);color:var(--accent-text)}
.dot{width:7px;height:7px;border-radius:50%;background:var(--faint);flex:none}
.dot.live{background:var(--accent-text);animation:pulse var(--pulse) ease-in-out infinite}
.dot.ok{background:var(--ok)}.dot.warn{background:var(--warn)}.dot.fail{background:var(--fail)}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
.button{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border:1px solid var(--line);border-radius:var(--radius-sm);background:var(--raised);color:var(--text)}
.button:hover{background:var(--hover);border-color:var(--line-strong)}
.button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.button.primary:hover{filter:brightness(1.12)}
.button.danger{color:var(--fail)}
.button:disabled{opacity:.55;cursor:not-allowed}
.icon-button{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;padding:0;border:1px solid transparent;border-radius:var(--radius-sm);background:transparent;color:var(--muted)}
.icon-button:hover{background:var(--hover);color:var(--text)}
#rail-toggle{display:none}
:focus-visible{outline:2px solid var(--accent-text);outline-offset:2px}
.banner{flex:none;padding:8px 20px;background:var(--fail-soft);color:var(--fail);border-bottom:1px solid var(--fail);font-size:13px}
.banner.info{background:var(--accent-soft);color:var(--accent-text);border-color:var(--accent-text)}
.banner button{margin-left:12px}

.layout{flex:1;min-height:0;display:grid;grid-template-columns:300px minmax(0,1fr) 470px}
.rail{display:flex;flex-direction:column;min-height:0;background:var(--surface);border-right:1px solid var(--line)}
.filters{display:flex;gap:2px;padding:8px;border-bottom:1px solid var(--line);overflow-x:auto;scrollbar-width:none}
.filters button{flex:1 0 auto;padding:5px 6px;border:0;border-radius:var(--radius-sm);background:transparent;color:var(--muted);font-size:12px;white-space:nowrap}
.filters button b{font-weight:600;margin-left:3px}
.filters button[aria-selected="true"]{background:var(--accent-soft);color:var(--accent-text)}
.list{flex:1;overflow:auto;padding:6px}
.item{display:block;width:100%;text-align:left;padding:10px 10px;border:0;border-radius:var(--radius-sm);background:transparent;color:var(--text)}
.item:hover{background:var(--hover)}
.item[aria-current="true"]{background:var(--raised);box-shadow:inset 0 0 0 1px var(--accent)}
.item .q{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.item .meta{margin-top:4px;font-size:12px;color:var(--muted);display:flex;gap:8px;flex-wrap:wrap}
.item .where{color:var(--text)}

.board{overflow:auto;padding:16px 20px 32px}
.board h2{margin:20px 0 8px;font-size:12px;font-weight:500;color:var(--muted);letter-spacing:.04em}
.board h2:first-child{margin-top:0}
.card{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);margin-bottom:10px;overflow:hidden}
.card.selected{border-color:var(--accent)}
.card-head{display:flex;align-items:center;gap:12px;width:100%;padding:10px 14px;border:0;background:transparent;color:var(--text);text-align:left}
.card-head:hover{background:var(--hover)}
.card-head .q{flex:1;min-width:0;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.card-head .q.offline{color:var(--fail)}
.tag{display:inline-flex;align-items:center;gap:5px;padding:1px 8px;border-radius:999px;border:1px solid var(--line);font-size:12px;color:var(--muted);white-space:nowrap}
.tag.ok{border-color:var(--ok);color:var(--ok)}.tag.warn{border-color:var(--warn);color:var(--warn)}.tag.fail{border-color:var(--fail);color:var(--fail)}.tag.run{border-color:var(--accent-text);color:var(--accent-text)}
.card-body{padding:0 14px 12px 46px}
.steps{display:flex;flex-wrap:wrap;gap:6px 0;list-style:none;margin:0;padding:0}
.steps li{display:inline-flex;align-items:center;gap:6px;padding:3px 10px 3px 8px;border:1px solid var(--line);border-radius:999px;font-size:12px;color:var(--faint);white-space:nowrap}
.steps li+li::before{content:"";width:12px;height:1px;background:var(--line-strong);margin:0 6px 0 -2px;order:-1}
.steps li.running{border-color:var(--accent-text);color:var(--accent-text)}
.steps li.done{border-color:var(--line-strong);color:var(--text)}
.steps li.done .icon{color:var(--ok)}
.steps li.skipped{border-style:dashed}
.steps li.kept,.steps li.doubt,.steps li.stalled{border-color:var(--warn);color:var(--warn)}
.steps li.failed{border-color:var(--fail);color:var(--fail)}
.steps li.failed .icon{color:var(--fail)}
.steps .state{font-size:11px;opacity:.85}
.now{margin-top:8px;font-size:13px;color:var(--muted);display:flex;gap:8px;align-items:baseline}
.now .text{color:var(--text)}
.now .since{margin-left:auto;font-variant-numeric:tabular-nums;white-space:nowrap}
.result-line{margin-top:8px;font-size:13px;color:var(--muted);overflow-wrap:anywhere}
.result-line b{font-weight:500;color:var(--text)}
.empty{padding:48px 20px;text-align:center;color:var(--muted);border:1px dashed var(--line);border-radius:var(--radius)}
.empty h3{margin:0 0 6px;font-size:15px;color:var(--text);font-weight:600}
.empty p{margin:0 auto 14px;max-width:420px}
.skeleton{height:52px;border-radius:var(--radius);background:linear-gradient(90deg,var(--surface),var(--raised),var(--surface));background-size:200% 100%;animation:shimmer 1.4s linear infinite;margin-bottom:10px}
@keyframes shimmer{to{background-position:-200% 0}}

.dialog{display:flex;flex-direction:column;min-height:0;background:var(--surface);border-left:1px solid var(--line)}
.dialog-head{flex:none;display:flex;align-items:center;gap:8px;padding:10px 12px 10px 20px;border-bottom:1px solid var(--line)}
.dialog-head .title{flex:1;min-width:0;display:flex;flex-direction:column}
.dialog-head .title .q{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dialog-head .title .sub{font-size:12px;color:var(--muted)}
.stream{flex:1;overflow:auto;padding:14px 20px 20px;overflow-wrap:anywhere}
.block{margin-bottom:16px}
.block h3{margin:0 0 4px;font-size:12px;font-weight:500;color:var(--muted);display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.say{margin:0;padding:10px 12px;border-radius:var(--radius);background:var(--raised);border:1px solid var(--line);white-space:pre-wrap}
.chips{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}
.chip{padding:1px 7px;border-radius:999px;border:1px solid var(--line);font-size:11px;color:var(--muted)}
.lines{list-style:none;margin:0;padding:0;border-left:2px solid var(--line);padding-left:12px;margin-left:4px}
.lines li{display:flex;gap:8px;padding:2px 0;font-size:13px;color:var(--muted)}
.lines li .when{font-family:var(--mono);font-size:11px;color:var(--faint);padding-top:2px;white-space:nowrap;font-variant-numeric:tabular-nums}
.lines li .what{color:var(--text);white-space:pre-wrap}
.block.live h3{color:var(--accent-text)}
.block.live .lines{border-color:var(--accent-text)}
.report{margin:8px 0 0;padding:10px 12px;border-radius:var(--radius);background:var(--bg);border:1px solid var(--line);white-space:pre-wrap;font:12px/1.55 var(--mono);max-height:320px;overflow:auto}
.failure{border-color:var(--fail);color:var(--fail);background:var(--fail-soft)}
details{margin-top:8px}
summary{cursor:pointer;color:var(--muted);font-size:12px;padding:4px 0}
summary:hover{color:var(--text)}

.composer{flex:none;border-top:1px solid var(--line);padding:12px 20px 14px;background:var(--surface)}
.composer h2{margin:0 0 8px;font-size:13px;font-weight:600}
.composer .title-row{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px}
.composer .title-row h2{margin:0}
.composer .foot.held{margin-top:0}
.composer .fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 12px}
.composer .fields .wide{grid-column:1/-1}
.field label{display:block;font-size:12px;color:var(--muted);margin-bottom:4px}
.field input,.field select,.field textarea{width:100%;padding:6px 9px;border:1px solid var(--line);border-radius:var(--radius-sm);background:var(--bg);color:var(--text)}
.field textarea{resize:vertical;min-height:44px}
.stream .fill{display:flex;min-height:100%}
.stream .empty{padding:20px 16px;margin:auto;width:100%}
.field [aria-invalid="true"]{border-color:var(--fail)}
.field .error{margin-top:3px;font-size:12px;color:var(--fail)}
.field .hint{margin-top:3px;font-size:12px;color:var(--faint)}
.files{font-size:12px;color:var(--muted);display:flex;gap:6px;flex-wrap:wrap}
.composer .foot{margin-top:10px;display:flex;align-items:center;gap:12px}
.composer .note{flex:1;margin:0;font-size:12px;color:var(--faint)}
.composer .status{font-size:12px;color:var(--muted);min-height:18px}
.composer .status.error{color:var(--fail)}
.composer fieldset{border:0;margin:0;padding:0;min-width:0}
.composer fieldset:disabled .field input,.composer fieldset:disabled .field select,.composer fieldset:disabled .field textarea{opacity:.6}
.dialog-close{display:none}

@media (max-width:1280px){.layout{grid-template-columns:270px minmax(0,1fr) 420px}}
@media (max-width:1040px){
  .layout{grid-template-columns:230px minmax(0,1fr)}
  .dialog{position:fixed;top:57px;right:0;bottom:0;width:min(480px,100vw);z-index:10;box-shadow:var(--shadow);transform:translateX(105%);transition:transform .2s ease-out}
  .dialog.open{transform:none}
  .dialog-close{display:inline-flex}
}
@media (max-width:680px){
  /* The form alone is taller than a phone screen: the whole column scrolls instead of the form being cut off. */
  .dialog{display:block;overflow-y:auto}
  .dialog.no-stream .stream{display:none}
}
@media (max-width:680px){
  .topbar{gap:8px;padding:0 12px}.topbar .lead,.topbar #ready,.topbar #updated,.topbar #notes{display:none}#rail-toggle{display:inline-flex}
  .topbar h1{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis}
  .button{white-space:nowrap}
  .layout{grid-template-columns:minmax(0,1fr)}
  .rail{position:fixed;top:57px;left:0;bottom:0;width:min(320px,86vw);z-index:10;box-shadow:var(--shadow);transform:translateX(-105%);transition:transform .2s ease-out}
  .rail.open{transform:none}
  .board{padding:12px}.stream{padding:12px;max-height:40vh}.composer{padding:12px}
  .composer .fields{grid-template-columns:minmax(0,1fr)}
  .card-head{flex-wrap:wrap}
  .card-head .q{flex-basis:100%;order:-1}
}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<a class="skip" href="#composer">跳到输入框</a>
<header class="topbar" data-od-id="topbar">
  <button id="rail-toggle" class="icon-button" aria-label="问题列表" aria-expanded="false" aria-controls="rail"></button>
  <h1>HLJ 编排面板</h1>
  <p class="lead">问题从这里进来，每个 agent 走到哪一步都看得见；结论只留在这里，不发到任何群。</p>
  <span id="source" class="pill">连接中</span>
  <span id="ready" class="pill"></span>
  <span id="notes" class="pill warn" role="status" hidden></span>
  <span id="updated" class="muted" role="status" aria-live="polite" style="font-size:12px"></span>
  <button id="theme" class="icon-button" aria-label="切换配色"></button>
  <button id="new" class="button primary" type="button"></button>
</header>
<div id="banner" class="banner" role="alert" hidden></div>
<main class="layout">
  <nav id="rail" class="rail" aria-label="问题列表" data-od-id="tasks">
    <div class="filters" role="tablist" aria-label="按状态筛选"></div>
    <div id="list" class="list"></div>
  </nav>
  <section class="board" aria-label="编排总览" data-od-id="board"><div id="board"></div></section>
  <aside id="dialog" class="dialog" aria-label="对话" data-od-id="dialog">
    <div id="dialog-head" class="dialog-head"></div>
    <div id="stream" class="stream" tabindex="0" aria-label="对话内容"></div>
    <form id="composer" class="composer" novalidate aria-labelledby="composer-title"></form>
  </aside>
</main>
<script>
const ICONS={
  check:'<path d="M3.5 8.5l3 3 6-7"/>',x:'<path d="M4 4l8 8M12 4l-8 8"/>',minus:'<path d="M3.5 8h9"/>',
  alert:'<path d="M8 2.5l6 11H2z"/><path d="M8 6.5v3M8 11.5v.4"/>',
  stop:'<path d="M4.5 4.5h7v7h-7z"/>',refresh:'<path d="M13 8a5 5 0 1 1-1.5-3.5"/><path d="M13 3.5V6h-2.5"/>',
  send:'<path d="M2.5 8h10M9 4.5L12.5 8 9 11.5"/>',plus:'<path d="M8 3v10M3 8h10"/>',
  sun:'<path d="M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"/><path d="M8 1.5V3M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M12.6 3.4l-1 1M4.4 11.6l-1 1"/>',
  moon:'<path d="M13 9.5A5.5 5.5 0 1 1 6.5 3a4.5 4.5 0 0 0 6.5 6.5z"/>',
  chevron:'<path d="M6 4l4 4-4 4"/>',clip:'<path d="M10.5 4.5l-5 5a2 2 0 0 0 2.8 2.8l5.2-5.2a3.2 3.2 0 0 0-4.5-4.5L3.8 7.8"/>',
  list:'<path d="M5.5 4h8M5.5 8h8M5.5 12h8M2.5 4h.01M2.5 8h.01M2.5 12h.01"/>',
  clock:'<path d="M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11z"/><path d="M8 5v3.2l2 1.3"/>'
};
const icon=(name,cls)=>'<svg class="icon'+(cls?' '+cls:'')+'" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+(ICONS[name]||'')+'</svg>';
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=(sel,root=document)=>root.querySelector(sel);
const api=async(url,options)=>{const r=await fetch(url,Object.assign({cache:'no-store',headers:{'X-HLJ-Panel':'1'}},options||{}));const data=await r.json().catch(()=>({ok:false,error:'面板返回了读不懂的内容'}));if(!r.ok&&data.ok===undefined)data.ok=false;return data;};
const clock=iso=>{if(!iso)return'';const d=new Date(iso);return isNaN(d)?'':d.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false,month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'});};
const span=seconds=>{if(seconds==null||seconds<0)return'--';seconds=Math.floor(seconds);return seconds<60?seconds+' 秒':seconds<3600?Math.floor(seconds/60)+' 分 '+(seconds%60)+' 秒':Math.floor(seconds/3600)+' 小时 '+Math.floor(seconds%3600/60)+' 分';};
const since=iso=>iso?span((Date.now()-new Date(iso))/1000):'';
const ORDER={running:0,queued:1,failed:2,succeeded:3};
const FILTERS=[['all','全部'],['running','进行中'],['queued','排队'],['succeeded','已完成'],['failed','失败']];
const STEP_ICON={done:'check',skipped:'minus',failed:'x',kept:'alert',doubt:'alert',stalled:'alert'};

const S={runs:[],counts:{},ready:null,source:null,selected:null,detail:null,mode:'new',compose:null,filter:'all',loading:true,failures:0,pauseUntil:0,busy:false,images:[]};

function currentRun(){return S.runs.find(r=>r.id===S.selected)||null;}
function visible(){return S.filter==='all'?S.runs:S.runs.filter(r=>r.status===S.filter);}
function sorted(runs){return runs.slice().sort((a,b)=>(ORDER[a.status]-ORDER[b.status])||(b.updated_at>a.updated_at?1:b.updated_at<a.updated_at?-1:0));}

function stepsHtml(steps){
  return '<ol class="steps">'+steps.map(s=>{
    const named={skipped:'未开启',kept:'未采纳',doubt:'有疑点',failed:'失败'};
    const extra=named[s.state]?'<span class="state">'+named[s.state]+'</span>':'';
    const mark=s.state==='running'?'<span class="dot live"></span>':STEP_ICON[s.state]?icon(STEP_ICON[s.state]):'';
    return '<li class="'+esc(s.state)+'" title="'+esc(s.label+'：'+s.state_label+(s.note?'，'+s.note:''))+'">'+mark+'<span>'+esc(s.label)+'</span>'+extra+'</li>';
  }).join('')+'</ol>';
}
function tag(r){
  if(r.stale)return'<span class="tag fail">'+icon('alert')+'进程已离线</span>';
  if(r.status==='running')return'<span class="tag run"><span class="dot live"></span>进行中 · '+esc(r.current?r.current.label:'')+'</span>';
  if(r.status==='queued')return'<span class="tag warn">'+icon('clock')+'排队中</span>';
  if(r.status==='failed')return'<span class="tag fail">'+icon('x')+'失败</span>';
  return'<span class="tag ok">'+icon('check')+'已完成</span>';
}
// A task's card and list item keep their elements for as long as the task exists; only the text
// inside them changes. Rebuilding them made the element under the pointer disappear mid-click.
const CARDS=new Map(),ITEMS=new Map();
function headHtml(r){
  return '<span class="mono faint">'+esc(r.id)+'</span><span class="q'+(r.stale?' offline':'')+'">'+esc(r.question)+'</span><span class="tag">'+esc(r.type)+'</span>'+tag(r)+'<span class="muted" style="font-size:12px;white-space:nowrap">'+esc(clock(r.created_at))+'</span>';
}
function bodyHtml(r){
  if(r.status==='running'||r.status==='queued')
    return stepsHtml(r.steps)+(r.current&&!r.current.stalled?'<p class="now"><span class="text">'+esc(r.current.note)+'</span><span class="since">'+icon('clock')+'<span data-since="'+esc(r.current.since)+'"></span></span></p>':'')+
      (r.current&&r.current.stalled?'<p class="now"><span class="text">中断在「'+esc(r.current.label)+'」，最后一句：'+esc(r.current.note)+'</span><span class="since">'+icon('alert')+'停于 '+esc(clock(r.updated_at))+'</span></p>':'')+
      (r.repairs?'<p class="now faint">结论没通过检查，分析重跑了 '+r.repairs+' 次</p>':'');
  return stepsHtml(r.steps)+(r.summary?'<p class="result-line">'+(r.status==='failed'?icon('x')+' ':icon('check')+' ')+'<b>'+esc(r.summary)+'</b></p>':'');
}
function section(key,title){
  let el=$('#board section[data-group="'+key+'"]');
  if(!el){el=document.createElement('section');el.dataset.group=key;el.innerHTML='<h2></h2><div class="cards"></div>';$('#board').appendChild(el);}
  el.querySelector('h2').textContent=title;el.hidden=false;
  return el.querySelector('.cards');
}
function place(runs,cards){
  for(const r of runs){
    let card=CARDS.get(r.id);
    if(!card){
      card=document.createElement('article');card.className='card';card.dataset.run=r.id;card.setAttribute('data-od-id','run-'+r.id);
      card.innerHTML='<button type="button" class="card-head" data-id="'+esc(r.id)+'"></button><div class="card-body"></div>';
      CARDS.set(r.id,card);
    }
    const head=card.firstElementChild,body=card.lastElementChild,h=headHtml(r),b=bodyHtml(r);
    if(head.innerHTML!==h)head.innerHTML=h;
    if(body.innerHTML!==b)body.innerHTML=b;
    head.setAttribute('aria-pressed',String(r.id===S.selected));
    card.classList.toggle('selected',r.id===S.selected);
    if(cards.lastElementChild!==card)cards.appendChild(card);
  }
}
function renderBoard(){
  const root=$('#board'),runs=sorted(S.runs);
  if(S.loading||!S.runs.length){
    CARDS.clear();
    root.innerHTML=S.loading
      ?'<h2>进行中</h2>'+Array.from({length:3},()=>'<div class="skeleton" aria-hidden="true"></div>').join('')+'<p class="muted" role="status">正在读取任务…</p>'
      :'<div class="empty">'+icon('list')+'<h3>还没有任务</h3><p>在右下角输入一个问题，它会从这里走完整条流水线：取证、主分析、校验，最后把结论写回这里。</p><button type="button" class="button primary" data-act="compose">'+icon('plus')+'输入第一个问题</button></div>';
    return;
  }
  // Whatever the loading or empty state left behind gives way to the sections.
  for(const el of [...root.children])if(!el.matches('section[data-group]'))el.remove();
  for(const el of root.querySelectorAll('section[data-group]'))el.hidden=true;
  const live=runs.filter(r=>r.status==='running'),queued=runs.filter(r=>r.status==='queued'),ended=runs.filter(r=>r.status==='succeeded'||r.status==='failed');
  const stale=live.filter(r=>r.stale).length;
  place(live,section('running','进行中 '+live.length+(stale?'，其中 '+stale+' 个进程已离线':'')));
  place(queued,section('queued','排队 '+queued.length));
  place(ended,section('ended','已结束 '+ended.length));
  for(const [id,card] of CARDS)if(!S.runs.some(r=>r.id===id)){card.remove();CARDS.delete(id);}
}
function renderRail(){
  $('.filters').innerHTML=FILTERS.map(([key,label])=>'<button type="button" role="tab" aria-selected="'+(S.filter===key)+'" data-filter="'+key+'">'+label+'<b>'+(key==='all'?S.runs.length:(S.counts[key]||0))+'</b></button>').join('');
  const list=$('#list'),runs=sorted(visible());
  if(!runs.length){
    ITEMS.clear();
    list.innerHTML=S.loading?'<p class="muted" role="status">正在读取任务…</p>':'<div class="empty" style="padding:24px 10px"><h3 style="font-size:13px">'+(S.filter==='all'?'还没有任务':'没有'+FILTERS.find(f=>f[0]===S.filter)[1]+'的任务')+'</h3><p style="font-size:12px">'+(S.filter==='all'?'在右下角输入第一个问题。':'换一个状态看看。')+'</p></div>';
    return;
  }
  for(const r of runs){
    let item=ITEMS.get(r.id);
    if(!item){item=document.createElement('button');item.type='button';item.className='item';item.dataset.id=r.id;ITEMS.set(r.id,item);}
    const h='<span class="dot '+(r.status==='running'?(r.stale?'fail':'live'):r.status==='queued'?'warn':r.status==='failed'?'fail':'ok')+'"></span><span class="q">'+esc(r.question)+'</span><span class="meta"><span class="where">'+(r.status==='running'?esc(r.stale?'进程已离线':r.current?r.current.label:'进行中'):esc(r.status_label))+'</span><span>'+esc(clock(r.created_at))+'</span></span>';
    if(item.innerHTML!==h)item.innerHTML=h;
    item.setAttribute('aria-current',String(r.id===S.selected));
    if(list.lastElementChild!==item)list.appendChild(item);
  }
  for(const [id,item] of ITEMS)if(!runs.some(r=>r.id===id)){item.remove();ITEMS.delete(id);}
  list.replaceChildren(...runs.map(r=>ITEMS.get(r.id)));
}
function renderTop(){
  const src=S.source;
  $('#source').className='pill'+(src&&src.kind==='demo'?' demo':src?' ok':'');
  $('#source').innerHTML=src?(src.kind==='demo'?'演示数据':'<span class="dot ok"></span>任务库'):'连接中';
  if(src&&src.kind==='demo')$('#source').title='按真实流程回放的演示任务，不是真实运行';
  const ready=$('#ready'),r=S.ready;
  if(!r){ready.innerHTML='';ready.hidden=true;}
  else{ready.hidden=false;ready.className='pill '+(r.ready?'ok':'warn');ready.innerHTML=(r.ready?icon('check')+'引擎 '+esc(r.engine)+' 就绪':icon('alert')+esc(r.problems[0]||'引擎未就绪'));ready.title=(r.problems.concat(r.warnings)).join('；');}
  // What is missing but not blocking (no code snapshots, no query key) stays in sight: it shapes every answer.
  const notes=$('#notes');
  if(r&&r.ready&&r.warnings.length){notes.hidden=false;notes.innerHTML=icon('alert')+esc(r.warnings.length===1?r.warnings[0]:'引擎就绪，另有 '+r.warnings.length+' 项提醒');notes.title=r.warnings.join('；');}
  else{notes.hidden=true;notes.innerHTML='';notes.title='';}
}
function block(b,cls){
  const open='<section class="block'+(cls?' '+cls:'')+'">';
  if(b.kind==='question')return open+'<h3>'+icon('list')+'提问'+(b.by?' · '+esc(b.by):'')+'<span class="faint">'+esc(clock(b.at))+'</span></h3><p class="say">'+esc(b.text)+'</p><div class="chips">'+Object.entries(b.params||{}).map(([k,v])=>'<span class="chip">'+esc({task_type:'类型',environment:'环境',service:'服务',keyword:'关键字',trace_id:'traceId',minutes:'时间窗（分钟）',limit:'条数'}[k]||k)+'：'+esc(v)+'</span>').join('')+(b.images?'<span class="chip">附图 '+b.images+' 张</span>':'')+'</div></section>';
  if(b.kind==='followup')return open+'<h3>'+icon('refresh')+'追问<span class="faint">'+esc(clock(b.at))+'</span></h3><p class="say">'+esc(b.text)+'</p></section>';
  if(b.kind==='agent')return open+'<h3>'+esc(b.label)+'<span class="faint">'+b.entries.length+' 条</span></h3><ol class="lines">'+b.entries.map(e=>'<li><span class="when">'+esc(clock(e.at))+'</span><span class="what">'+esc(e.text)+'</span></li>').join('')+'</ol></section>';
  if(b.status==='failed')return open+'<h3>'+icon('x')+'失败<span class="faint">'+esc(clock(b.at))+'</span></h3><p class="say failure">'+esc(b.failure_code)+'\n'+esc(b.failure_message)+'</p>'+(b.errors&&b.errors.length?'<ul class="lines">'+b.errors.map(e=>'<li><span class="what">'+esc(e)+'</span></li>').join('')+'</ul>':'')+'</section>';
  const meta=[];if(b.review)meta.push('校验 '+(b.review==='passed'?'通过':b.review==='rejected'?'未通过':b.review));if(b.confidence!=null)meta.push('置信度 '+esc(b.confidence));if(b.triage)meta.push('三模型 '+esc(b.triage));
  if(b.escalation)meta.push('MCode 重分析 '+(b.escalation.status==='replaced'?'已采纳':'未采纳（'+esc(b.escalation.status)+'）'));
  return open+'<h3>'+icon('check')+'结论<span class="faint">'+esc(clock(b.at))+'</span></h3><p class="say">'+esc(b.summary)+'</p>'+
    (meta.length?'<div class="chips">'+meta.map(m=>'<span class="chip">'+m+'</span>').join('')+'</div>':'')+
    (b.issues&&b.issues.length?'<ul class="lines" style="margin-top:8px">'+b.issues.map(i=>'<li><span class="what">'+esc(i.detail||i.type||i)+'</span></li>').join('')+'</ul>':'')+
    (b.report?'<details><summary>研发报告</summary><pre class="report">'+esc(b.report)+'</pre></details>':'')+
    (b.attempts&&b.attempts.length>1?'<details><summary>校验 '+b.attempts.length+' 轮</summary><ol class="lines">'+b.attempts.map(a=>'<li><span class="what">第 '+(a.attempt+1)+' 轮：'+(a.valid?'通过':'未通过')+(a.errors&&a.errors.length?'，'+esc(a.errors.join('；')):'')+'</span></li>').join('')+'</ol></details>':'')+
    '</section>';
}
function renderStream(){
  const el=$('#stream'),d=S.detail,run=currentRun();
  // On a phone-width screen nothing is selected: the form takes the column and the hint goes.
  $('#dialog').classList.toggle('no-stream',!run);
  if(!run){el.innerHTML='<div class="fill"><div class="empty"><h3>选一个任务，或者直接提问</h3><p>左边的每个任务都能展开成一段对话：谁问的、每个 agent 说了什么、最后怎么结的案。</p></div></div>';return;}
  if(!d){el.innerHTML='<div class="fill"><div class="empty"><p>正在读取对话…</p></div></div>';return;}
  const atBottom=el.scrollHeight-el.scrollTop-el.clientHeight<40;
  const open=[...el.querySelectorAll('details[open]>summary')].map(x=>x.textContent);
  const lastAgent=[...d.blocks].reverse().find(b=>b.kind==='agent');
  const live=(b)=>b.kind==='agent'&&b===lastAgent&&d.status==='running'&&!d.stale&&run.current&&b.step===run.current.key;
  el.innerHTML=d.blocks.map(b=>block(b,live(b)?'live':'')).join('')+
    (d.log.length?'<details><summary>进程日志（最后 '+d.log.length+' 行）</summary><pre class="report">'+esc(d.log.join('\n'))+'</pre></details>':'');
  // A report the reader opened stays open across refreshes.
  el.querySelectorAll('details>summary').forEach(x=>{if(open.includes(x.textContent))x.parentElement.open=true;});
  if(atBottom)el.scrollTop=el.scrollHeight;
}
function head(){
  const el=$('#dialog-head'),run=currentRun();
  if(!run){el.innerHTML='<div class="title"><span class="q">新问题</span><span class="sub">结论只显示在这里</span></div>'+closeButton();return;}
  const can=S.detail&&S.detail.can_followup;
  el.innerHTML='<div class="title"><span class="q">'+esc(run.question)+'</span><span class="sub mono">'+esc(run.id)+' · '+esc(run.status_label)+(run.stale?' · 进程已离线':'')+'</span></div>'+
    (run.status==='running'?'<button type="button" class="button danger" data-act="stop" data-confirm="结束这个任务正在跑的 Worker？'+(run.stale?'进程已经离线，只会把任务记为已停止。':'')+'">'+icon('stop')+'停止</button>':'')+
    (run.stale?'<button type="button" class="button" data-act="restart">'+icon('refresh')+'重新启动</button>':'')+
    (run.status==='succeeded'||run.status==='failed'?'<button type="button" class="button" data-mode="new" title="离开这个任务，另问一个">'+icon('plus')+'新问题</button>':'')+closeButton();
}
function closeButton(){return'<button type="button" class="icon-button dialog-close" data-act="close" aria-label="收起对话">'+icon('x')+'</button>';}
function field(id,label,control,hint){return'<div class="field'+(arguments[4]?' wide':'')+'"><label for="'+id+'">'+label+'</label>'+control+(hint?'<p class="hint" id="'+id+'-hint">'+hint+'</p>':'')+'<p class="error" id="'+id+'-error" role="alert" hidden></p></div>';}
function setBusy(flag){
  const fs=$('#composer fieldset'),button=$('#composer button[type="submit"]');
  if(fs)fs.disabled=flag||!!(S.source&&S.source.kind==='demo');
  if(button){button.disabled=flag||!!(S.source&&S.source.kind==='demo');}
}
function composer(){
  const el=$('#composer'),run=currentRun(),demo=S.source&&S.source.kind==='demo';
  // The form is drawn again when the selected task changes state; what was typed is not lost with it.
  const kept={};el.querySelectorAll('input[id^="f-"],select[id^="f-"],textarea[id^="f-"]').forEach(x=>{if(x.type!=='file')kept[x.id]=x.value;});
  const restore=()=>{for(const [id,value] of Object.entries(kept)){const x=document.getElementById(id);if(x)x.value=value;}const list=$('#f-images-list');if(list)list.textContent=S.images.map(f=>f.name).join('、');};
  if(S.mode==='followup'&&run){
    el.innerHTML='<h2 id="composer-title">在原会话里追问</h2><fieldset><div class="fields">'+
      field('f-follow','追问','<textarea id="f-follow" rows="2" maxlength="2000" aria-describedby="f-follow-hint" placeholder="例如：这个订单后来补单成功了吗"></textarea>','接着上面的结论继续查，结论也只显示在这里。')+
      '</div></fieldset><div class="foot"><p class="note">会再起一轮 Worker，只读查询日志和代码。</p><p class="status" id="composer-status" role="status" aria-live="polite"></p><button type="submit" class="button primary">'+icon('send')+'追问</button></div>';
    if(S.detail&&S.detail.status!=='running'&&!S.detail.can_followup){S.mode='new';return composer();}
    setBusy(S.busy);restore();LAST.composer=composeSignature();return;
  }
  S.mode='new';
  // A task at work owns this conversation until it ends: the form waits behind one button
  // so the narration has room.
  if(run&&run.status==='running'&&S.compose!=='open'){
    el.innerHTML='<div class="foot held"><p class="note">任务运行中，结束后可以在这里追问。要问别的，另起一个任务。</p><p class="status" id="composer-status" role="status" aria-live="polite"></p><button type="button" class="button" data-compose="open">'+icon('plus')+'另问一个新问题</button></div>';
    LAST.composer=composeSignature();return;
  }
  const off=demo?'<p class="error" role="alert">演示模式下输入框已停用：去掉 --demo 启动面板，才能真的起任务。</p>':'';
  const title=run&&run.status!=='running'?'另问一个新问题':'新问题';
  const back=run&&run.status!=='running'?'<button type="button" class="button" data-mode="followup">'+icon('refresh')+'改为追问</button>':run?'<button type="button" class="button" data-compose="held">收起</button>':'';
  el.innerHTML='<div class="title-row"><h2 id="composer-title">'+title+'</h2>'+back+'</div><fieldset><div class="fields">'+
    field('f-question','问题','<textarea id="f-question" rows="2" maxlength="2000" required aria-describedby="f-question-hint" placeholder="顾问的原话，可以带订单号、客户名或时间"></textarea>','照原话写。开头写 [咨询] 或 [需求] 可以指定类型。',1)+
    field('f-type','类型','<select id="f-type"><option value="debug">排障</option><option value="consultation">使用咨询</option><option value="requirement">需求分析</option></select>')+
    field('f-env','环境','<select id="f-env"><option value="prod">prod</option><option value="pre">pre</option><option value="test">test</option></select>')+
    field('f-service','服务','<input id="f-service" value="general" maxlength="200" aria-describedby="f-service-hint">','不确定就留 general。')+
    field('f-minutes','时间窗（分钟）','<input id="f-minutes" type="number" min="1" max="10080" value="60" aria-describedby="f-minutes-hint">','往前查多久的日志，最长 7 天。')+
    field('f-keyword','关键字或 traceId','<input id="f-keyword" maxlength="512" aria-describedby="f-keyword-hint">','订单号、userId 或报错里的词；留空时 Worker 用问题和反馈时间自己找。',1)+
    field('f-images','附图（可选）','<input id="f-images" type="file" accept="image/*" multiple aria-describedby="f-images-hint"><p class="files" id="f-images-list"></p>','最多 6 张，每张不超过 20MB。',1)+
    '</div></fieldset>'+off+'<div class="foot"><p class="note">会调用模型并只读查询日志和代码；结论只显示在这里，不发到任何群。</p><p class="status" id="composer-status" role="status" aria-live="polite"></p><button type="submit" class="button primary">'+icon('send')+'开始排查</button></div>';
  setBusy(S.busy);restore();
  if(S.ready&&!S.ready.ready&&!demo){status(S.ready.problems.join('；'),true);}
  LAST.composer=composeSignature();
}
// What decides which form is shown. A form is only drawn again when this changes, so a
// validation message or a caret survives the refresh that comes every second.
function composeSignature(){const run=currentRun();return JSON.stringify([S.selected,run&&run.status,S.mode,S.compose,S.source&&S.source.kind,S.ready&&S.ready.ready]);}
// Only the part whose data changed is drawn again: rebuilding the whole page every second
// replaced elements under the pointer, so a click missed and selected text flickered.
const LAST={rail:'',board:'',head:'',stream:'',composer:''};
function updateElapsed(){document.querySelectorAll('[data-since]').forEach(el=>{el.textContent='已持续 '+span((Date.now()-new Date(el.dataset.since))/1000);});}
function render(){
  renderTop();
  const runs=S.runs.map(r=>[r.id,r.status,r.stale,r.current?r.current.key:'',r.current?r.current.note:'',r.summary,r.repairs,r.steps.map(s=>s.state+s.note).join('|'),r.created_at]);
  const rail=JSON.stringify([runs.map(r=>[r[0],r[1],r[2],r[8]]),S.filter,S.selected,S.loading,S.counts]);
  if(rail!==LAST.rail){LAST.rail=rail;renderRail();}
  const board=JSON.stringify([runs,S.filter,S.selected,S.loading]);
  if(board!==LAST.board){LAST.board=board;renderBoard();}
  const run=currentRun();
  const headSig=JSON.stringify([S.selected,run&&run.status,run&&run.stale,run&&run.question,S.detail&&S.detail.can_followup,S.mode]);
  if(headSig!==LAST.head){LAST.head=headSig;head();}
  const stream=JSON.stringify([S.selected,S.detail]);
  if(stream!==LAST.stream){LAST.stream=stream;renderStream();}
  // The form follows the selected task: it opens for a follow-up when the task ends.
  if(composeSignature()!==LAST.composer)composer();
  updateElapsed();
}

async function tick(){
  if(document.hidden||Date.now()<(S.pauseUntil||0))return;
  try{
    const data=await api('/api/state');
    S.runs=data.runs||[];S.counts=data.counts||{};S.ready=data.ready;S.source=data.source;S.loading=false;
    if(S.failures){S.failures=0;$('#banner').hidden=true;}
    if(S.selected&&!S.runs.some(r=>r.id===S.selected)){S.selected=null;S.mode='new';composer();}
    if(S.selected){const d=await api('/api/tasks/'+encodeURIComponent(S.selected));if(d&&d.blocks){S.detail=d;if(S.mode==='followup'&&d.status!=='running'&&!d.can_followup){S.mode='new';composer();status('这个任务没有可恢复的分析会话，不能追问；可以另问一个。',true);}}}
    $('#updated').textContent='更新于 '+new Date().toLocaleTimeString('zh-CN',{hour12:false});
  }catch(e){
    S.failures++;S.pauseUntil=Date.now()+[2000,4000,8000][Math.min(S.failures-1,2)];
    const b=$('#banner');b.hidden=false;b.className='banner';
    // A dead server is reported by the browser as a bare "Failed to fetch"; say what to do about it.
    const reason=e&&e.name==='TypeError'?'连不上面板服务':(e&&e.message)||'网络错误';
    b.innerHTML='面板服务没有响应：'+esc(reason)+'。'+(S.failures<=3?'第 '+S.failures+' 次失败，稍后自动重试。':'已连续失败 '+S.failures+' 次。确认面板还在跑：./start.sh')+'<button type="button" class="button" data-act="retry">重试</button>';
  }
  render();
}
function select(id,mode){S.selected=id;S.compose=null;S.mode=mode||(((S.runs.find(r=>r.id===id)||{}).status==='running'||!id)?'new':'followup');S.detail=id?null:{blocks:[],log:[]};S.images=[];composer();render();$('#dialog').classList.add('open');$('#rail').classList.remove('open');$('#rail-toggle').setAttribute('aria-expanded','false');if(!id)setTimeout(()=>$('#f-question').focus(),0);}
function status(text,error){const el=$('#composer-status');if(!el)return;el.classList.toggle('error',!!error);el.textContent=text||'';}
function fail(id,message){const input=$('#'+id),box=$('#'+id+'-error');if(!input||!box)return;input.setAttribute('aria-invalid','true');box.hidden=!message;box.textContent=message||'';}
async function submit(){
  if(S.busy)return;const fresh=S.mode==='new';let question;
  if(fresh){
    question=$('#f-question').value.trim();
    let first=null;
    if(!question){fail('f-question','问题不能为空。');first='f-question';}else fail('f-question','');
    const minutes=Number($('#f-minutes').value);
    if(!Number.isInteger(minutes)||minutes<1||minutes>10080){fail('f-minutes','时间窗要填 1 到 10080 之间的整数分钟。');first=first||'f-minutes';}else fail('f-minutes','');
    if($('#f-service').value.trim()===''){$('#f-service').value='general';}
    if(first){$('#'+first).focus();return;}
  }else{question=$('#f-follow').value.trim();if(!question){fail('f-follow','追问不能为空。');$('#f-follow').focus();return;}fail('f-follow','');}
  S.busy=true;setBusy(true);status('正在启动…');
  try{
    let paths=[];
    if(fresh&&S.images.length){
      const form=new FormData();S.images.forEach(f=>form.append('files',f));
      const up=await api('/api/attachments',{method:'POST',body:form});if(!up.ok)throw new Error(up.error||'附图上传失败');paths=up.paths||[];
    }
    const payload=fresh?{question,task_type:$('#f-type').value,environment:$('#f-env').value,service:$('#f-service').value.trim(),keyword:$('#f-keyword').value.trim(),minutes:minutes,image_paths:paths}:{question};
    const out=await api(fresh?'/api/tasks':'/api/tasks/'+encodeURIComponent(S.selected)+'/followup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if(!out.ok)throw new Error(out.error||'没有启动');
    if(fresh)S.images=[];status(fresh?'已建任务，Worker 启动中…':'追问已启动…');
    await tick();
    if(fresh){$('#f-question').value='';$('#f-keyword').value='';$('#f-images').value='';$('#f-images-list').textContent='';}
    select(out.task_id,'new');status(fresh?'已建任务，Worker 启动中…':'追问已启动…');
  }catch(e){status(e.message||'启动失败，输入还在，可以重试。',true);}
  finally{S.busy=false;setBusy(false);}
}
async function act(name,id){
  if(name==='stop'){const run=currentRun();if(!window.confirm('结束这个任务正在跑的 Worker？'+(run&&run.stale?'进程已经离线，只会把任务记为已停止。':'')))return;}
  const out=await api('/api/tasks/'+encodeURIComponent(id)+'/'+name,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  if(!out.ok)status(out.error||'操作没有生效',true);else{status('');await tick();}
}
document.addEventListener('click',async e=>{
  const b=e.target.closest('button');if(!b)return;
  if(b.dataset.id){select(b.dataset.id);return;}
  if(b.dataset.filter){S.filter=b.dataset.filter;renderRail();return;}
  if(b.dataset.mode){S.mode=b.dataset.mode;S.images=[];composer();return;}
  if(b.dataset.compose){S.compose=b.dataset.compose;composer();return;}
  if(b.dataset.act==='compose'){select(null,'new');return;}
  if(b.dataset.act==='close'){$('#dialog').classList.remove('open');$('#new').focus();return;}
  if(b.dataset.act==='retry'){S.failures=0;tick();return;}
  if(b.dataset.act){await act(b.dataset.act,S.selected);return;}
  if(b.id==='new'){select(null,'new');return;}
  if(b.id==='theme'){const root=document.documentElement;const next=root.dataset.theme==='dark'?'light':'dark';root.dataset.theme=next;try{localStorage.setItem('hlj-theme',next);}catch(_){}paintTheme();return;}
  if(b.id==='rail-toggle'){const rail=$('#rail');rail.classList.toggle('open');b.setAttribute('aria-expanded',rail.classList.contains('open'));}
});
$('#composer').addEventListener('submit',e=>{e.preventDefault();submit();});
$('#composer').addEventListener('blur',e=>{const t=e.target;if(!t||!t.id)return;if(t.id==='f-question')fail('f-question',t.value.trim()?'':'问题不能为空。');if(t.id==='f-minutes'){const m=Number(t.value);fail('f-minutes',Number.isInteger(m)&&m>=1&&m<=10080?'':'时间窗要填 1 到 10080 之间的整数分钟。');}},true);
$('#composer').addEventListener('input',e=>{if(e.target.id==='f-question')fail('f-question',e.target.value.trim()?'':'');if(e.target.id==='f-minutes')fail('f-minutes','');if(e.target.id==='f-images'){S.images=Array.from(e.target.files||[]).slice(0,6);const list=$('#f-images-list');if(list)list.textContent=S.images.map(f=>f.name).join('、');}});
$('#composer').addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.key==='Enter'){e.preventDefault();submit();}});
function paintTheme(){const dark=document.documentElement.dataset.theme==='dark';$('#theme').innerHTML=icon(dark?'sun':'moon');$('#theme').setAttribute('aria-label',dark?'切换到浅色':'切换到深色');}
function init(){
  try{const saved=localStorage.getItem('hlj-theme');if(saved)document.documentElement.dataset.theme=saved;}catch(_){}
  paintTheme();$('#rail-toggle').innerHTML=icon('list');$('#new').innerHTML=icon('plus')+'新问题';
  composer();render();tick();setInterval(tick,1000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)tick();});
}
init();
</script>
</body>
</html>''';


if __name__ == "__main__":
    raise SystemExit(main())
