#!/usr/bin/env python3
"""Local live dashboard for HLJ Worker tasks."""

from __future__ import annotations

import html
import json
import os
import sqlite3
import sys
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parent))
import launcher  # noqa: E402

HOME = launcher.default_home()
DB = HOME / "hlj-team" / "tasks.sqlite3"
HOST = os.environ.get("HLJ_PANEL_HOST", "127.0.0.1")
PORT = int(os.environ.get("HLJ_PANEL_PORT", "9120"))


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB), timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    return True


_ARTIFACT_CACHE: dict[str, tuple[tuple[int, int], object]] = {}


def _artifact(path: Path) -> object | None:
    """A task artifact, parsed once per (mtime, size).

    The page polls every two seconds and lists up to a hundred tasks, which
    meant re-reading and re-parsing three JSON files per task per poll.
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
    if len(_ARTIFACT_CACHE) >= 512:
        _ARTIFACT_CACHE.clear()
    _ARTIFACT_CACHE[key] = (stamp, value)
    return value


def _task(row: sqlite3.Row) -> dict:
    value = dict(row)
    try:
        value["request"] = json.loads(value.pop("request_json"))
    except (KeyError, json.JSONDecodeError):
        value["request"] = {}
    try:
        value["progress_history"] = json.loads(value.get("progress_history") or "[]")
    except (TypeError, json.JSONDecodeError):
        value["progress_history"] = []
    value["worker_alive"] = value.get("status") == "running" and _alive(value.get("worker_pid"))
    value["worker_stale"] = value.get("status") == "running" and not value["worker_alive"]
    workdir = HOME / "hlj-team" / "work" / str(value.get("id") or "")
    for name, key in (("verification-attempts.json", "verification"), ("validation-error.json", "validation_error"), ("final-result.json", "final_result")):
        value[key] = _artifact(workdir / name)
    return value


def _tasks() -> list[dict]:
    if not DB.exists():
        return []
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT 100").fetchall()
    return [_task(row) for row in rows]


def _json_response(handler: BaseHTTPRequestHandler, value: object, status: int = 200) -> None:
    body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _page() -> bytes:
    return PAGE.encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/tasks":
            _json_response(self, {"tasks": _tasks(), "now": datetime.now(timezone.utc).isoformat()})
            return
        if path == "/api/health":
            _json_response(self, {"ok": True, "db": str(DB), "port": PORT})
            return
        if path in {"/", "/index.html"}:
            body = _page()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        _json_response(self, {"error": "not found"}, 404)

    def log_message(self, format: str, *args: object) -> None:
        return


PAGE = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HLJ Worker 任务面板</title>
<style>
:root{color-scheme:dark;--bg:#0d1117;--panel:#161b22;--line:#30363d;--muted:#8b949e;--text:#e6edf3;--blue:#58a6ff;--green:#3fb950;--amber:#d29922;--red:#f85149}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
header{padding:24px 32px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:flex-end;gap:20px}h1{margin:0;font-size:24px}header p{margin:5px 0 0;color:var(--muted)}.header-actions{display:flex;align-items:center;gap:12px}#updated{color:var(--muted);font-size:12px}button{border:1px solid var(--line);border-radius:7px;background:#21262d;color:var(--text);padding:7px 12px;cursor:pointer;font:inherit}button:hover{background:#30363d;border-color:var(--blue)}button:disabled{cursor:wait;opacity:.65}
main{padding:24px 32px;max-width:1500px;margin:auto}.summary{display:grid;grid-template-columns:repeat(4,minmax(130px,1fr));gap:12px;margin-bottom:20px}.metric,.card{background:var(--panel);border:1px solid var(--line);border-radius:10px}.metric{padding:14px 16px}.metric b{display:block;font-size:24px}.metric span{color:var(--muted);font-size:12px}
.layout{display:grid;grid-template-columns:minmax(420px,1fr) minmax(420px,1.2fr);gap:16px}.list{padding:8px}.row{padding:14px;border-radius:8px;border:1px solid transparent;cursor:pointer}.row:hover,.row.selected{background:#1f2933;border-color:var(--line)}.row+.row{margin-top:5px}.rowtop{display:flex;justify-content:space-between;gap:12px}.id{font:12px ui-monospace,SFMono-Regular,monospace;color:var(--blue)}.question{margin:6px 0;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.meta{color:var(--muted);font-size:12px;display:flex;gap:10px;flex-wrap:wrap}.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--muted);margin-right:5px}.running .dot{background:var(--green);box-shadow:0 0 8px var(--green)}.queued .dot{background:var(--amber)}.failed .dot{background:var(--red)}.succeeded .dot{background:var(--blue)}
.detail{padding:20px;min-height:520px}.empty{color:var(--muted);padding:80px 20px;text-align:center}.detail h2{margin:0 0 12px;font-size:17px}.detail h3{margin:22px 0 7px;font-size:13px;color:var(--muted);font-weight:500}.stage{display:flex;gap:7px;flex-wrap:wrap;margin:12px 0 18px}.stage span{padding:6px 9px;border:1px solid var(--line);border-radius:6px;color:var(--muted);font-size:12px}.stage span.active{border-color:var(--blue);color:var(--blue);background:#13233a}.stage span.done{border-color:#245b32;color:var(--green)}pre,.box{background:#0d1117;border:1px solid var(--line);border-radius:7px;padding:12px;overflow:auto;white-space:pre-wrap;word-break:break-word;font-size:12px}.box{color:var(--text)}.error{color:var(--red)}a{color:var(--blue)}
@media(max-width:900px){header,main{padding-left:16px;padding-right:16px}.layout{grid-template-columns:1fr}.summary{grid-template-columns:repeat(2,1fr)}}
</style></head><body><header><div><h1>HLJ Worker 任务面板</h1><p>实时查看 SLS、ZCode、报告发送和失败状态</p></div><div class="header-actions"><span id="engine">ZCode 0.17.1 · stream-json</span><button id="refresh" type="button" onclick="refresh(true)">立即刷新</button><div id="updated">正在连接…</div></div></header><main><div class="summary" id="summary"></div><div class="layout"><section class="card list" id="list"></section><section class="card detail" id="detail"><div class="empty">选择一个任务查看实时状态</div></section></div></main>
<script>
let tasks=[],selected='';
const stages=['starting','preparing','sls_query','sls_ready','context_ready','worker_retry','zcode_started','zcode_model','zcode_reasoning','zcode_tool','zcode_tool_done','zcode_response','zcode_analysis','zcode_retry','zcode_result','validating','repairing','validated','reporting','completed'];
const labels={starting:'启动',preparing:'准备上下文',sls_query:'SLS 查询',sls_ready:'SLS 完成',context_ready:'上下文完成',worker_retry:'Worker 重启',zcode_started:'ZCode 启动',zcode_model:'请求模型',zcode_reasoning:'分析上下文',zcode_tool:'执行工具',zcode_tool_done:'工具完成',zcode_response:'整理结果',zcode_analysis:'ZCode 分析',zcode_retry:'失败重试',zcode_result:'结果生成',validating:'结果校验',repairing:'结果修复',validated:'校验通过',reporting:'发送报告',completed:'完成',failed:'失败'};
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function typeLabel(t){return {auto:'后台分析',debug:'Bug 排障',consultation:'使用咨询',requirement:'需求分析'}[t]||'后台任务'}
function time(s){if(!s)return '-';return new Date(s).toLocaleString('zh-CN',{hour12:false})}
function renderSummary(){let count=s=>tasks.filter(t=>t.status===s).length;document.querySelector('#summary').innerHTML=[['运行中',count('running')],['排队中',count('queued')],['已完成',count('succeeded')],['失败',count('failed')]].map(x=>`<div class="metric"><b>${x[1]}</b><span>${x[0]}</span></div>`).join('')}
function renderList(){document.querySelector('#list').innerHTML=tasks.length?tasks.map(t=>{let q=t.request||{},displayStatus=t.worker_stale?'进程已离线':t.status;return `<div class="row ${t.status} ${t.id===selected?'selected':''}" onclick="selectTask('${esc(t.id)}')"><div class="rowtop"><span class="id"><i class="dot"></i>${esc(t.id)}</span><span>${esc(typeLabel(q.task_type))}</span></div><div class="question">${esc(q.question||'未填写问题')}</div><div class="meta"><span>${esc(displayStatus)}</span><span>${esc(t.progress_message||'')}</span><span>${esc(time(t.updated_at))}</span></div></div>`}).join(''):'<div class="empty">暂无任务</div>'}
function renderDetail(){let t=tasks.find(x=>x.id===selected);if(!t){document.querySelector('#detail').innerHTML='<div class="empty">选择一个任务查看实时状态</div>';return}let q=t.request||{},stage=t.progress_stage||t.status;let active=stages.indexOf(stage);let chips=stages.map((s,i)=>`<span class="${s===stage?'active':i<active?'done':''}">${labels[s]||s}</span>`).join('');let v=t.verification||{},va=Array.isArray(v.attempts)?v.attempts:[];let verification=va.length?`<h3>结果校验</h3><div class="box">${va.map(a=>`第 ${esc(a.attempt)} 轮：${a.valid?'通过':'未通过'}${a.errors?.length?'\n'+esc(a.errors.join('\n')):''}`).join('\n\n')}</div>`:'';let history=Array.isArray(t.progress_history)?t.progress_history.slice():[];if(!history.length&&t.progress_message)history=[{stage:stage,message:t.progress_message,time:t.progress_updated_at||t.updated_at}];let timeline=history.length?`<h3>实时过程</h3><div class="box">${history.slice(-30).map(e=>`<div><span style="color:var(--muted)">${esc(time(e.time))}</span> · <b>${esc(labels[e.stage]||e.stage||'进度')}</b> · ${esc(e.message||'')}</div>`).join('')}</div>`:'';let workerStatus=t.worker_stale?'进程已离线':t.worker_alive?'运行中':'未检测到进程';document.querySelector('#detail').innerHTML=`<h2>${esc(typeLabel(q.task_type))} · ${esc(t.id)}</h2><div class="meta"><span>状态 ${esc(t.status)}</span><span>Worker ${esc(workerStatus)}</span><span>PID ${esc(t.worker_pid||'-')}</span><span>自动重启 ${esc(t.worker_restart_count||0)} 次</span><span>更新时间 ${esc(time(t.progress_updated_at||t.updated_at))}</span></div><div class="stage">${chips}${t.status==='failed'?'<span class="active">失败</span>':''}</div><h3>当前进度</h3><div class="box">${esc(t.progress_message||'暂无进度信息')}</div>${timeline}${verification}<h3>原始问题</h3><div class="box">${esc(q.question||'')}</div>${t.failure_code?`<h3>失败诊断</h3><div class="box error">${esc(t.failure_code)}\n${esc(t.failure_message||'')}</div>`:''}${t.result_summary?`<h3>反馈群摘要</h3><div class="box">${esc(t.result_summary)}</div>`:''}<h3>任务参数</h3><pre>${esc(JSON.stringify(q,null,2))}</pre>`}
function selectTask(id){selected=id;renderList();renderDetail()}
async function refresh(manual=false){let button=document.querySelector('#refresh');if(manual&&button){button.disabled=true;button.textContent='刷新中…'}try{let r=await fetch('/api/tasks',{cache:'no-store'});let data=await r.json();tasks=data.tasks||[];if(!selected&&tasks[0])selected=tasks[0].id;if(selected&&!tasks.some(t=>t.id===selected))selected=tasks[0]?.id||'';renderSummary();renderList();renderDetail();document.querySelector('#updated').textContent='最后更新 '+new Date().toLocaleTimeString('zh-CN',{hour12:false})}catch(e){document.querySelector('#updated').textContent='连接失败，正在重试'}finally{if(manual&&button){button.disabled=false;button.textContent='立即刷新'}}}
refresh();setInterval(refresh,2000);
</script></body></html>'''


if __name__ == "__main__":
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        raise SystemExit(f"cannot listen on http://{HOST}:{PORT}: {exc}. Set HLJ_WORKER_DASHBOARD_PORT to a free port.")
    print(f"HLJ Worker dashboard listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()
