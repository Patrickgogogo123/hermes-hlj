#!/usr/bin/env python3
"""GitLab account and code snapshots: whose token it is, every project that token can see, and a shallow copy of each.

The token is read by name from the home's configuration and never leaves this
process in an answer, an exception, an argument handed to git, or a snapshot's
remote. It reaches git only through an askpass script kept in a private
temporary directory for the length of one sync; the script reads it from the
environment, so the command line, the remote address and the files under the
snapshot never hold it. A refusal is reported by the code GitLab gave, never by
GitLab's own words, so nothing the far side writes can carry a token back out.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib import error as urlerror
from urllib import request as urlrequest

import botgitlab
import botkeys
import launcher

HOST_ENV = botgitlab.HOST_ENV
TOKEN_ENV = botgitlab.TOKEN_ENV
API_ENV = botgitlab.API_ENV
DEFAULT_HOST = botgitlab.DEFAULT_HOST
ROOT_ENV = "HLJ_REPO_ROOT"
ACCOUNT_FILE = "gitlab-account.json"
PULL_FILE = "gitlab-pull.json"

PROJECTS_PER_PAGE = 100
# A token that pages for ever stops here: 20,000 projects is more than any account this panel serves.
MAX_PAGES = 200
GIT_USER = "oauth2"
CLONE_TIMEOUT = 1800
GIT_TIMEOUT = 60

# A host name, optionally with a port: no scheme, no path, no spaces.
_HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$")
# The username prompt differs by git's locale, so both spellings are recognised; anything else is the password.
ASKPASS = """#!/bin/sh
case "$1" in
  *sername*|*用户名*) printf '%s\\n' "$HLJ_GIT_USER" ;;
  *) printf '%s\\n' "$HLJ_GIT_TOKEN" ;;
esac
"""

# One running or last-finished job per home, and the lock that makes "one at a time" hold.
_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}


def _values(config: Mapping[str, Any]) -> Mapping[str, Any]:
    return (config or {}).get("values") or {}


def _data_path(config: Mapping[str, Any], name: str) -> Path:
    return Path(str((config or {}).get("data_dir") or ".")) / name


def _saved_token(config: Mapping[str, Any]) -> str:
    return str(_values(config).get(TOKEN_ENV) or "").strip()


def _saved_host(config: Mapping[str, Any]) -> str:
    return str(_values(config).get(HOST_ENV) or "").strip() or DEFAULT_HOST


def _home_key(config: Mapping[str, Any]) -> str:
    home = str((config or {}).get("home") or "").strip()
    return str(Path(home).expanduser().resolve()) if home else ""


def _now() -> str:
    return launcher.store.beijing_now()


def account_status(config: Mapping[str, Any]) -> dict[str, Any]:
    """What is known about the GitLab account without asking GitLab: by variable name and cached user only."""
    values = _values(config)
    token_state = botkeys.status(values, TOKEN_ENV)
    has_token = bool(token_state["has_key"])
    cache = botkeys.read_json(_data_path(config, ACCOUNT_FILE))
    username = str(cache.get("username") or "").strip() if isinstance(cache, dict) else ""
    root = str((config or {}).get("repository_root") or "")
    home = (config or {}).get("home")
    return {
        "ok": True,
        "host": _saved_host(config),
        "default_host": DEFAULT_HOST,
        "has_token": has_token,
        "from_shell": bool(has_token and token_state["from_shell"]),
        "account": username,
        "repo_root": root,
        "default_root": str(Path(str(home)).expanduser() / "repos") if home else "",
        "repos": _count_repos(root),
    }


def _count_repos(root: Any) -> int:
    """How many checkouts the snapshot root holds, laid out as <root>/<group>/<repo> (or one level down)."""
    text = str(root or "").strip()
    if not text:
        return 0
    try:
        path = Path(text).expanduser()
        if not path.is_dir():
            return 0
        return sum(1 for _ in path.glob("*/*/.git")) + sum(1 for _ in path.glob("*/.git"))
    except OSError:
        return 0


def verify_token(config: Mapping[str, Any], token: str = "") -> dict[str, Any]:
    """Whether a token opens GitLab, asked of /user. An empty token means the saved one; nothing is written."""
    text = str(token or "").strip() or _saved_token(config)
    if not text:
        return {"ok": False, "error": f"没有配置 {TOKEN_ENV}，无法验证 GitLab 令牌。", "code": "GITLAB_NO_TOKEN"}
    try:
        clean = botgitlab._whole(text)
        answer, _ = _get_json(clean, f"{botgitlab.api_base(config)}/user", botgitlab.CHECK_TIMEOUT)
    except botgitlab.GitlabError as exc:
        return {"ok": False, "error": exc.message, "code": exc.code}
    if not isinstance(answer, dict):
        return {"ok": False, "error": "GitLab 返回的不是 JSON。", "code": "GITLAB_BAD_RESPONSE"}
    who = str(answer.get("username") or answer.get("name") or "").strip()
    return {"ok": True, "username": who, "message": f"连上了，这把令牌是 {who} 的。" if who else "连上了，这把令牌能用。"}


def save_account(config: Mapping[str, Any], host: str = "", token: str = "", root: str = "") -> dict[str, Any]:
    """Verify a given token first, then write HLJ_GITLAB_HOST / GITLAB_TOKEN / HLJ_REPO_ROOT and cache the username.

    A token that does not open GitLab means nothing is written, host and root included. A root is
    where the snapshots go: it must be a whole path, it is made if it is not there yet, and it is
    written under HLJ_REPO_ROOT so that the pull, the fixer and the locators all read the same place.
    """
    home = (config or {}).get("home")
    host = str(host or "").strip()
    token = str(token or "").strip()
    root = str(root or "").strip()
    if not home:
        return {"ok": False, "error": "没有指定面板的数据目录。"}
    if not host and not token and not root:
        return {"ok": False, "error": "没有填写要保存的 GitLab 令牌或本地保存位置。"}
    if host and not _valid_host(host):
        return {"ok": False, "error": f"{HOST_ENV} 只填主机名，可以带端口，不要带 http://、路径或空格。"}
    saved_root = ""
    if root:
        if any(ch in root for ch in "\r\n\0"):
            return {"ok": False, "error": "本地保存位置不能有换行。"}
        try:
            wanted = Path(root).expanduser()
        except (OSError, RuntimeError):
            return {"ok": False, "error": "本地保存位置写的不对。"}
        if not wanted.is_absolute():
            return {"ok": False, "error": "本地保存位置要写完整的路径（以 / 开头）。"}
        if wanted.exists() and not wanted.is_dir():
            return {"ok": False, "error": "本地保存位置已经存在，但它不是文件夹。"}
        saved_root = str(wanted)

    username = ""
    clean_token = ""
    if token:
        try:
            # Check what may be written to .env before anything is verified, so a bad value cannot leave a half save.
            clean_token = botkeys.value_of(token)
            botgitlab._whole(clean_token)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except botgitlab.GitlabError as exc:
            return {"ok": False, "error": exc.message, "code": exc.code}
        checked = verify_token(config, clean_token)
        if not checked.get("ok"):
            return {"ok": False, "error": checked.get("error") or "令牌验证失败。", "code": checked.get("code") or ""}
        username = str(checked.get("username") or "")

    try:
        if host:
            botkeys.save(home, HOST_ENV, host)
        if clean_token:
            botkeys.save(home, TOKEN_ENV, clean_token)
        if saved_root:
            Path(saved_root).mkdir(parents=True, exist_ok=True)
            botkeys.save(home, ROOT_ENV, saved_root)
    except (ValueError, OSError):
        return {"ok": False, "error": "保存 GitLab 账号失败：写入 .env 时出错。"}
    if clean_token:
        _write_account(config, username)

    # The caller's view of the environment was read before this save; the answer speaks for what is saved now.
    view = dict(config)
    values = dict(_values(config))
    if host:
        values[HOST_ENV] = host
    if clean_token:
        values[TOKEN_ENV] = clean_token
    if saved_root:
        values[ROOT_ENV] = saved_root
        view["repository_root"] = Path(saved_root)
    view["values"] = values
    status = account_status(view)
    if clean_token:
        status["message"] = f"已保存，这把令牌是 {username} 的。" if username else "已保存。"
    elif saved_root:
        status["message"] = "已保存本地保存位置。"
    else:
        status["message"] = "已保存 GitLab 地址。"
    return status


def _valid_host(host: str) -> bool:
    if not _HOST.fullmatch(host) or ".." in host:
        return False
    _, separator, port = host.rpartition(":")
    if separator and not (1 <= int(port) <= 65535):
        return False
    return True


def _write_account(config: Mapping[str, Any], username: str) -> None:
    try:
        botkeys.write_json(_data_path(config, ACCOUNT_FILE), {"username": username})
    except OSError:
        pass


def account(config: Mapping[str, Any], action: str = "status", host: str = "", token: str = "", root: str = "") -> dict[str, Any]:
    """status | verify | save."""
    if action == "verify":
        return verify_token(config, token)
    if action == "save":
        return save_account(config, host, token, root)
    return account_status(config)


def list_dirs(config: Mapping[str, Any], path: str = "") -> dict[str, Any]:
    """The folders under a path, for choosing where the snapshots go: folder names and paths only, no file is read.

    Nothing is written and nothing outside the names is told: hidden folders are left out, and a
    folder that cannot be read is said so rather than shown empty. A folder that is not there yet
    (the snapshot folder of a fresh home, say) is opened from the nearest folder above it that is,
    and the one asked for comes back as "wanted".
    """
    text = str(path or "").strip()
    if not text:
        text = str((config or {}).get("repository_root") or (config or {}).get("home") or ".")
    try:
        base = Path(text).expanduser().resolve()
    except (OSError, RuntimeError):
        return {"ok": False, "error": "这个路径读不了。"}
    if base.exists() and not base.is_dir():
        return {"ok": False, "error": "这不是一个文件夹。"}
    wanted = ""
    if not base.is_dir():
        wanted = str(base)
        while base != base.parent and not base.is_dir():
            base = base.parent
        if not base.is_dir():
            return {"ok": False, "error": "这个路径读不了。"}
    try:
        found = sorted((entry for entry in base.iterdir() if entry.is_dir() and not entry.name.startswith(".")), key=lambda entry: entry.name.lower())
    except PermissionError:
        return {"ok": False, "error": "没有权限读这个文件夹。"}
    except OSError:
        return {"ok": False, "error": "这个文件夹读不了。"}
    parent = str(base.parent) if base.parent != base else ""
    return {
        "ok": True,
        "path": str(base),
        "parent": parent,
        "wanted": wanted,
        "dirs": [{"name": entry.name, "path": str(entry)} for entry in found[:500]],
        "truncated": len(found) > 500,
    }


def _get_json(token: str, url: str, timeout: int) -> tuple[Any, Any]:
    """One GET of GitLab's API with its response headers: the list of projects pages by X-Next-Page.

    A redirect is not followed, as in botgitlab: urllib would send the token wherever it points.
    """
    if not url.startswith(("http://", "https://")):
        raise botgitlab.GitlabError("GITLAB_BAD_API", f"GitLab 的接口地址不是 http 或 https，请检查 {API_ENV} 和 {HOST_ENV}。")
    try:
        request = urlrequest.Request(url, method="GET", headers={"PRIVATE-TOKEN": token, "User-Agent": botgitlab.USER_AGENT})
        with botgitlab._OPENER.open(request, timeout=timeout) as response:
            body = response.read()
            headers = response.headers
    except urlerror.HTTPError as exc:
        code = exc.code
        if exc.fp is not None:
            exc.close()
        raise botgitlab._refused(code) from None
    except (ValueError, http.client.InvalidURL):
        raise botgitlab.GitlabError("GITLAB_BAD_API", f"GitLab 的接口地址不对，无法发起请求，请检查 {API_ENV} 和 {HOST_ENV}。") from None
    except urlerror.URLError as exc:
        raise botgitlab._unreachable(exc.reason) from None
    except (OSError, http.client.HTTPException) as exc:
        raise botgitlab._unreachable(exc) from None
    try:
        answer = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise botgitlab.GitlabError("GITLAB_BAD_RESPONSE", "GitLab 返回的不是 JSON。") from None
    return answer, headers


def list_projects(config: Mapping[str, Any], token: str | None = None) -> list[tuple[str, str]]:
    """Every project the token can see, as sorted (path_with_namespace, http_url_to_repo) pairs, page by page."""
    text = str(token or "").strip() or _saved_token(config)
    if not text:
        raise botgitlab.GitlabError("GITLAB_NO_TOKEN", f"没有配置 {TOKEN_ENV}，无法列出 GitLab 项目。")
    clean = botgitlab._whole(text)
    base = botgitlab.api_base(config)
    seen: dict[str, str] = {}
    page = 1
    for _ in range(MAX_PAGES):
        url = f"{base}/projects?membership=true&simple=true&per_page={PROJECTS_PER_PAGE}&page={page}"
        answer, headers = _get_json(clean, url, botgitlab.TIMEOUT)
        if not isinstance(answer, list):
            raise botgitlab.GitlabError("GITLAB_BAD_RESPONSE", "GitLab 返回的不是 JSON。")
        for project in answer:
            if not isinstance(project, dict):
                continue
            path = str(project.get("path_with_namespace") or "").strip()
            repo_url = str(project.get("http_url_to_repo") or "").strip()
            if path and repo_url:
                seen.setdefault(path, repo_url)
        # X-Next-Page is empty on the last page; anything else is the page to ask for next.
        following = str(headers.get("X-Next-Page") or "").strip()
        if not following.isdigit():
            break
        next_page = int(following)
        if next_page <= page:
            break
        page = next_page
    return sorted(seen.items())


def sync_repos(root: Any, repos: Sequence[tuple[str, str]], token: str,
               progress: Callable[[int, int, str, str], None] | None = None) -> dict[str, Any]:
    """Clone what is missing and bring what is there up to date, shallowly; local work is never touched.

    The token lives in an askpass script's environment for the length of this call only:
    it is not on a command line, not in a remote address, and not in the problems reported.
    """
    text_root = str(root or "").strip()
    if not text_root:
        raise ValueError("没有指定代码快照目录。")
    base = Path(text_root).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    counts = {"cloned": 0, "updated": 0, "current": 0, "skipped": 0, "failed": 0}
    problems: list[str] = []
    total = len(repos)
    work = tempfile.mkdtemp(prefix="hlj-git-")
    try:
        # mkdtemp is already private; set it outright so the script inside is never readable by others.
        os.chmod(work, 0o700)
        script = Path(work) / "askpass.sh"
        script.write_text(ASKPASS, encoding="utf-8")
        os.chmod(script, 0o700)
        env = dict(os.environ)
        env.update({
            "GIT_ASKPASS": str(script),
            "HLJ_GIT_USER": GIT_USER,
            "HLJ_GIT_TOKEN": str(token or ""),
            "GIT_TERMINAL_PROMPT": "0",
        })
        runner = _Runner(script, env)
        for index, (raw_name, raw_url) in enumerate(repos):
            name = str(raw_name or "").strip().strip("/")
            url = str(raw_url or "").strip()
            state = _sync_one(base, name, url, runner, problems, counts)
            if progress is not None:
                progress(index + 1, total, name, state)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {**counts, "problems": problems}


class _Runner:
    """Runs git with this sync's askpass script; the token is reachable only through the environment it reads."""

    def __init__(self, script: Path, env: dict[str, str]):
        self.script = script
        self.env = env

    def _argv(self, args: Sequence[str]) -> list[str]:
        return ["git", "-c", "credential.helper=", "-c", f"core.askPass={self.script}", *args]

    def run(self, args: Sequence[str], cwd: Path | None = None) -> tuple[int, str, str]:
        return _run_git(self._argv(args), self.env, cwd, GIT_TIMEOUT)

    def clone(self, url: str, target: Path) -> tuple[int, str, str]:
        return _run_git(self._argv(["clone", "--depth", "1", "--quiet", url, str(target)]), self.env, None, CLONE_TIMEOUT)


def _run_git(argv: list[str], env: dict[str, str], cwd: Path | None, timeout: int) -> tuple[int, str, str]:
    """One git command; what it wrote on either stream stays here and is never quoted in a report."""
    try:
        done = subprocess.run(argv, cwd=str(cwd) if cwd else None, env=env, capture_output=True, text=True,
                              timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return 1, "", ""
    return done.returncode, done.stdout or "", done.stderr or ""


def _sync_one(base: Path, name: str, url: str, runner: _Runner, problems: list[str], counts: dict[str, int]) -> str:
    if not name or not url or Path(name).is_absolute() or ".." in Path(name).parts or "\\" in name:
        counts["failed"] += 1
        problems.append(f"{name or '（空）'}：仓库名或地址不对，没动")
        return "failed"
    target = base / name
    if not (target / ".git").exists():
        try:
            non_empty = target.exists() and (not target.is_dir() or any(target.iterdir()))
        except OSError:
            non_empty = True
        if non_empty:
            counts["skipped"] += 1
            problems.append(f"{name}：目录已存在但不是 git 仓库，没动")
            return "skipped"
        target.parent.mkdir(parents=True, exist_ok=True)
        code, _, _ = runner.clone(url, target)
        if code != 0:
            counts["failed"] += 1
            problems.append(f"{name}：克隆失败")
            return "failed"
        counts["cloned"] += 1
        return "cloned"
    return _sync_existing(target, name, runner, problems, counts)


def _sync_existing(target: Path, name: str, runner: _Runner, problems: list[str], counts: dict[str, int]) -> str:
    code, branch, _ = runner.run(["rev-parse", "--abbrev-ref", "HEAD"], cwd=target)
    branch = branch.strip() or "HEAD"
    if code != 0:
        counts["failed"] += 1
        problems.append(f"{name}：读取当前分支失败")
        return "failed"
    code, _, _ = runner.run(["fetch", "--depth", "1", "--quiet", "origin", branch], cwd=target)
    if code != 0:
        counts["failed"] += 1
        problems.append(f"{name}：拉取失败")
        return "failed"
    head_code, head, _ = runner.run(["rev-parse", "HEAD"], cwd=target)
    newest_code, newest, _ = runner.run(["rev-parse", "FETCH_HEAD"], cwd=target)
    if head_code != 0 or newest_code != 0:
        counts["failed"] += 1
        problems.append(f"{name}：读取提交失败")
        return "failed"
    if head.strip() == newest.strip():
        counts["current"] += 1
        return "current"
    code, dirty, _ = runner.run(["status", "--porcelain"], cwd=target)
    if code != 0:
        counts["failed"] += 1
        problems.append(f"{name}：检查本地改动失败")
        return "failed"
    if dirty.strip():
        counts["skipped"] += 1
        problems.append(f"{name}：有本地改动，没更新")
        return "skipped"
    code, _, _ = runner.run(["reset", "--hard", "--quiet", "FETCH_HEAD"], cwd=target)
    if code != 0:
        counts["failed"] += 1
        problems.append(f"{name}：无法更新到最新")
        return "failed"
    counts["updated"] += 1
    return "updated"


def _blank_status() -> dict[str, Any]:
    return {
        "ok": True, "running": False, "job": "", "total": 0, "done": 0, "current": "",
        "cloned": 0, "updated": 0, "current_count": 0, "skipped": 0, "failed": 0,
        "problems": [], "started_at": "", "ended_at": "", "error": "",
    }


def _copy(state: Mapping[str, Any]) -> dict[str, Any]:
    copied = dict(state)
    copied["problems"] = list(state.get("problems") or [])
    return copied


def _persist(config: Mapping[str, Any], snapshot: Mapping[str, Any]) -> None:
    try:
        botkeys.write_json(_data_path(config, PULL_FILE), snapshot)
    except OSError:
        pass


def start_pull(config: Mapping[str, Any]) -> dict[str, Any]:
    """Start the one background pull this home may run: list the account's projects, then sync each."""
    key = _home_key(config)
    token = _saved_token(config)
    if not key:
        return {"ok": False, "error": "没有指定面板的数据目录。"}
    if not token:
        return {"ok": False, "error": f"没有配置 {TOKEN_ENV}，先填写 GitLab 令牌。"}
    try:
        token = botgitlab._whole(token)
    except botgitlab.GitlabError as exc:
        return {"ok": False, "error": exc.message}
    job = uuid.uuid4().hex[:12]
    with _LOCK:
        existing = _JOBS.get(key)
        if existing and existing["state"].get("running"):
            return {"ok": False, "error": "已经有一个拉取任务在跑，等它结束再试。"}
        state = _blank_status()
        state.update({"running": True, "job": job, "started_at": _now()})
        _JOBS[key] = {"thread": None, "state": state}
        snapshot = _copy(state)
    _persist(config, snapshot)
    thread = threading.Thread(target=_pull, args=(config, key, token), name=f"hlj-pull-{job}", daemon=True)
    with _LOCK:
        _JOBS[key]["thread"] = thread
    thread.start()
    return {"ok": True, "started": True, "job": job}


def _record(config: Mapping[str, Any], key: str, bump: str | None = None, **fields: Any) -> None:
    """Change the job's state and write it out; the file always holds a whole state, never half an update.

    The write happens before the lock is let go, so a reader that sees the job ended also finds
    that end already on disk.
    """
    with _LOCK:
        entry = _JOBS.get(key)
        if not entry:
            return
        state = entry["state"]
        if bump:
            state[bump] = int(state.get(bump) or 0) + 1
        state.update(fields)
        _persist(config, _copy(state))


def _pull(config: Mapping[str, Any], key: str, token: str) -> None:
    """List, then sync, reporting every repository's outcome to the job and to gitlab-pull.json."""
    counted = {"cloned": "cloned", "updated": "updated", "current": "current_count", "skipped": "skipped", "failed": "failed"}

    def progress(done: int, total: int, name: str, state: str) -> None:
        _record(config, key, bump=counted.get(str(state)), done=int(done), total=int(total), current=str(name))

    try:
        repos = list_projects(config, token)
        _record(config, key, total=len(repos), done=0, current="")
        result = sync_repos(config.get("repository_root"), repos, token, progress) or {}
        _record(
            config, key, running=False, current="", done=len(repos), total=len(repos),
            cloned=int(result.get("cloned") or 0), updated=int(result.get("updated") or 0),
            current_count=int(result.get("current") or 0), skipped=int(result.get("skipped") or 0),
            failed=int(result.get("failed") or 0), problems=[str(item) for item in result.get("problems") or []],
            ended_at=_now(),
        )
    except botgitlab.GitlabError as exc:
        _record(config, key, running=False, current="", ended_at=_now(), error=exc.message)
    except Exception as exc:
        # An unexpected message could carry anything, a token included: only the kind of failure is kept.
        _record(config, key, running=False, current="", ended_at=_now(), error=f"拉取失败（{type(exc).__name__}）。")


def pull_status(config: Mapping[str, Any]) -> dict[str, Any]:
    """The pull job of this home: from memory while this panel runs, else what the last job wrote to disk."""
    key = _home_key(config)
    with _LOCK:
        entry = _JOBS.get(key) if key else None
        if entry is not None:
            state = _copy(entry["state"])
            state["ok"] = True
            return state
    state = _blank_status()
    saved = botkeys.read_json(_data_path(config, PULL_FILE))
    if isinstance(saved, dict):
        _merge_state(state, saved)
        # A file that says running was left by a panel that is gone: no thread is working for this home now.
        state["running"] = False
    return state


def _merge_state(state: dict[str, Any], saved: Mapping[str, Any]) -> None:
    for name in ("job", "current", "started_at", "ended_at", "error"):
        value = saved.get(name)
        state[name] = value if isinstance(value, str) else ""
    for name in ("total", "done", "cloned", "updated", "current_count", "skipped", "failed"):
        value = saved.get(name)
        try:
            state[name] = max(0, int(value))
        except (TypeError, ValueError):
            state[name] = 0
    problems = saved.get("problems")
    state["problems"] = [str(item) for item in problems] if isinstance(problems, list) else []
