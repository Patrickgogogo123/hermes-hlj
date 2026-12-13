#!/usr/bin/env python3
"""Open a merge request on a self-hosted GitLab for a bugfix, for a human to review.

The Worker only ever reads the code snapshots under ``repos/``. This module is
the one place that writes to a code repository, and it does so through the
GitLab REST API instead of a local clone: a new branch, one commit on that
branch, and one merge request with reviewers on it. The target branch is never
written to, and nothing is merged automatically.

The patch is a list of exact replacements rather than a whole file or a diff:
each ``old`` fragment must appear exactly once in the file as it currently is
on the target branch. A fragment that does not match is never committed.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Callable
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import quote, urlencode


URL_ENV = "HLJ_GITLAB_URL"
TOKEN_ENV = "HLJ_GITLAB_TOKEN"
PROJECT_ENV = "HLJ_GITLAB_PROJECT"
TARGET_BRANCH_ENV = "HLJ_GITLAB_TARGET_BRANCH"
REVIEWERS_ENV = "HLJ_GITLAB_REVIEWERS"
BRANCH_PREFIX_ENV = "HLJ_GITLAB_BRANCH_PREFIX"
TIMEOUT_ENV = "HLJ_GITLAB_TIMEOUT"
MODE_ENV = "HLJ_GITLAB_MR"

DEFAULT_TARGET_BRANCH = "main"
DEFAULT_BRANCH_PREFIX = "hlj-fix/"
DEFAULT_TIMEOUT = 30
MAX_FILES = 20
MAX_EDITS_PER_FILE = 50
MAX_FILE_BYTES = 400_000
MAX_DESCRIPTION_CHARS = 6000

PATCH_MARKER = "===PATCH==="
PATCH_END = "===END==="

# Files that must never be touched by an automated fix, whatever the model says.
_DENIED_NAMES = re.compile(r"(?i)^(?:\.env(?:\..+)?|id_rsa|id_ed25519|.*\.(?:pem|key|p12|pfx|keystore|jks))$")

Transport = Callable[[str, str, dict[str, str], bytes | None, int], tuple[int, str]]


class GitlabError(Exception):
    """A GitLab call that did not succeed. ``code`` never carries a credential."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


class PatchError(Exception):
    """A patch that cannot be applied to the target branch as written."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


def settings(values: dict[str, str]) -> dict[str, Any]:
    """Normalize the configuration. ``enabled`` stays False until it is complete.

    The URL is deliberately allowed to be empty: a deployment without a GitLab
    simply never opens a merge request.
    """
    url = str(values.get(URL_ENV) or "").strip().rstrip("/")
    token = str(values.get(TOKEN_ENV) or "").strip()
    project = str(values.get(PROJECT_ENV) or "").strip()
    reviewers = [item for item in re.split(r"[,\s]+", str(values.get(REVIEWERS_ENV) or "")) if item]
    target = str(values.get(TARGET_BRANCH_ENV) or "").strip() or DEFAULT_TARGET_BRANCH
    prefix = str(values.get(BRANCH_PREFIX_ENV) or "").strip() or DEFAULT_BRANCH_PREFIX
    mode = (str(values.get(MODE_ENV) or "").strip() or "auto").lower()
    try:
        timeout = int(str(values.get(TIMEOUT_ENV) or "").strip() or DEFAULT_TIMEOUT)
    except ValueError:
        timeout = DEFAULT_TIMEOUT
    result: dict[str, Any] = {
        "url": url,
        "token": token,
        "project": project,
        "reviewers": reviewers,
        "target_branch": target,
        "branch_prefix": prefix,
        "mode": mode,
        "timeout": max(5, min(timeout, 120)),
        "enabled": False,
        "code": "",
        "detail": "",
    }
    if mode == "off":
        result["code"] = "GITLAB_MR_OFF"
        result["detail"] = "HLJ_GITLAB_MR=off，本次不开合并请求。"
        return result
    missing = [name for name, value in ((URL_ENV, url), (TOKEN_ENV, token), (PROJECT_ENV, project)) if not value]
    if missing:
        result["code"] = "GITLAB_NOT_CONFIGURED"
        result["detail"] = "缺少 " + "、".join(missing) + "，未开启合并请求。"
        return result
    if not url.startswith(("http://", "https://")):
        result["code"] = "GITLAB_URL_INVALID"
        result["detail"] = f"{URL_ENV} 必须以 http:// 或 https:// 开头。"
        return result
    if not reviewers:
        result["code"] = "GITLAB_REVIEWERS_MISSING"
        result["detail"] = f"{REVIEWERS_ENV} 为空：没有审核人的合并请求等于没人审，所以不开。"
        return result
    result["enabled"] = True
    return result


def _scrub(text: Any, config: dict[str, Any]) -> str:
    """A short message for logs and reports, with the token removed if it leaked in."""
    value = str(text or "")
    token = str(config.get("token") or "")
    if token:
        value = value.replace(token, "***")
    return re.sub(r"\s+", " ", value).strip()[:300]


def _default_transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: int) -> tuple[int, str]:
    request = urlrequest.Request(url, data=body, headers=headers, method=method)
    try:
        with urlrequest.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read().decode("utf-8", errors="replace")
    except urlerror.HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return int(exc.code), text


def _status_code(status: int) -> str:
    if status in (401, 403):
        return "GITLAB_UNAUTHORIZED"
    if status == 404:
        return "GITLAB_NOT_FOUND"
    if status == 409:
        return "GITLAB_CONFLICT"
    return f"GITLAB_HTTP_{status}"


def _api(
    config: dict[str, Any],
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    transport: Transport | None = None,
    raw: bool = False,
) -> Any:
    """One GitLab API call. Returns parsed JSON, or the response text when ``raw``."""
    call = transport or _default_transport
    url = f"{config['url']}/api/v4/{path.lstrip('/')}"
    if params:
        url += "?" + urlencode(params)
    headers = {"PRIVATE-TOKEN": str(config.get("token") or ""), "Accept": "application/json"}
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        status, text = call(method, url, headers, body, int(config.get("timeout") or DEFAULT_TIMEOUT))
    except (urlerror.URLError, OSError) as exc:
        raise GitlabError("GITLAB_UNREACHABLE", _scrub(f"无法连接 GitLab：{exc}", config)) from None
    if status < 200 or status >= 300:
        detail = ""
        if not raw:
            try:
                parsed = json.loads(text) if text.strip() else None
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                detail = str(parsed.get("message") or parsed.get("error") or "")
            elif isinstance(parsed, list):
                detail = "; ".join(str(item) for item in parsed[:3])
        raise GitlabError(_status_code(status), _scrub(detail or f"GitLab 返回 {status}", config))
    if raw:
        return text
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise GitlabError("GITLAB_BAD_RESPONSE", _scrub("GitLab 返回的不是 JSON。", config)) from None


def _project(config: dict[str, Any]) -> str:
    return quote(str(config.get("project") or ""), safe="")


def branch_name(config: dict[str, Any], task_id: str) -> str:
    """A branch of its own for this task; it can never be the target branch."""
    prefix = str(config.get("branch_prefix") or DEFAULT_BRANCH_PREFIX)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(task_id or "task")).strip("-.") or "task"
    name = f"{prefix}{slug}-{uuid.uuid4().hex[:8]}"
    if name == str(config.get("target_branch") or ""):
        raise GitlabError("GITLAB_BRANCH_INVALID", "分支名不能与目标分支相同。")
    return name


def resolve_reviewers(config: dict[str, Any], transport: Transport | None = None) -> tuple[list[int], list[str]]:
    """The reviewer ids to put on the merge request, from usernames or numeric ids.

    A username has to match a member of the project exactly: guessing would put
    the review on the wrong person.
    """
    ids: list[int] = []
    names: list[str] = []
    for entry in config.get("reviewers") or []:
        name = str(entry).strip()
        if not name:
            continue
        if re.fullmatch(r"\d+", name):
            if int(name) not in ids:
                ids.append(int(name))
                names.append(name)
            continue
        members = _api(
            config, "GET", f"projects/{_project(config)}/members/all",
            params={"query": name, "per_page": 100}, transport=transport,
        )
        match = None
        for member in members if isinstance(members, list) else []:
            if not isinstance(member, dict):
                continue
            if str(member.get("username") or "").lower() == name.lower() or str(member.get("name") or "").lower() == name.lower():
                match = member
                break
        if match is None or not isinstance(match.get("id"), int):
            raise GitlabError("GITLAB_REVIEWER_NOT_FOUND", _scrub(f"项目成员里找不到审核人 {name}。", config))
        if int(match["id"]) not in ids:
            ids.append(int(match["id"]))
            names.append(str(match.get("username") or name))
    if not ids:
        raise GitlabError("GITLAB_REVIEWER_NOT_FOUND", _scrub("没有可用的审核人。", config))
    return ids, names


def fetch_file(config: dict[str, Any], path: str, transport: Transport | None = None) -> str | None:
    """The file as it is on the target branch right now, or None when it is not there."""
    try:
        return _api(
            config, "GET",
            f"projects/{_project(config)}/repository/files/{quote(path, safe='')}/raw",
            params={"ref": str(config.get("target_branch") or DEFAULT_TARGET_BRANCH)},
            transport=transport, raw=True,
        )
    except GitlabError as exc:
        if exc.code == "GITLAB_NOT_FOUND":
            return None
        raise


def safe_path(value: Any) -> str:
    """A repository-relative path, or a refusal."""
    path = str(value or "").strip().replace("\\", "/")
    parts = path.split("/")
    if not path or path.startswith("/") or ":" in path or any(part in ("", ".", "..") for part in parts):
        raise PatchError("PATCH_PATH_INVALID", "文件路径必须是仓库内的相对路径。")
    if ".git" in parts or _DENIED_NAMES.match(parts[-1]):
        raise PatchError("PATCH_PATH_DENIED", f"不允许改动 {path}。")
    return "/".join(parts)


def _check_text(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise PatchError("PATCH_CONTENT_INVALID", f"{path} 的内容必须是文本。")
    if "\x00" in value:
        raise PatchError("PATCH_CONTENT_BINARY", f"{path} 看起来是二进制文件，不接受补丁。")
    if len(value.encode("utf-8")) > MAX_FILE_BYTES:
        raise PatchError("PATCH_FILE_TOO_LARGE", f"{path} 超过 {MAX_FILE_BYTES} 字节，不接受补丁。")
    return value


def apply_edits(base: str, edits: Any, path: str) -> str:
    """Apply exact replacements to the current content of one file.

    Every ``old`` fragment must occur exactly once: not found means the model
    wrote against something else, and more than one match means the change is
    ambiguous. Either way nothing is committed.
    """
    if not isinstance(edits, list) or not edits:
        raise PatchError("PATCH_EDITS_MISSING", f"{path} 没有给出任何替换片段。")
    if len(edits) > MAX_EDITS_PER_FILE:
        raise PatchError("PATCH_TOO_MANY_EDITS", f"{path} 的替换片段超过 {MAX_EDITS_PER_FILE} 处。")
    text = base
    for index, edit in enumerate(edits, start=1):
        if not isinstance(edit, dict):
            raise PatchError("PATCH_EDIT_INVALID", f"{path} 第 {index} 处替换格式不正确。")
        old, new = edit.get("old"), edit.get("new")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            raise PatchError("PATCH_EDIT_INVALID", f"{path} 第 {index} 处替换缺少逐字原文或新内容。")
        if old == new:
            raise PatchError("PATCH_EDIT_NOOP", f"{path} 第 {index} 处替换前后相同。")
        found = text.count(old)
        if found == 0:
            raise PatchError("PATCH_EDIT_NOT_FOUND", f"{path} 第 {index} 处替换的原文在目标分支上找不到。")
        if found > 1:
            raise PatchError("PATCH_EDIT_AMBIGUOUS", f"{path} 第 {index} 处替换的原文出现 {found} 次，需要更长的上下文。")
        text = text.replace(old, new, 1)
    return _check_text(text, path)


def parse_patch(text: str) -> dict[str, Any]:
    """The JSON object the model wrote, with or without the markers around it."""
    raw = str(text or "")
    start = raw.find(PATCH_MARKER)
    body = raw[start + len(PATCH_MARKER):] if start >= 0 else raw
    end = body.find(PATCH_END)
    if end >= 0:
        body = body[:end]
    body = body.strip()
    if body.startswith("```"):
        body = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", body)
        body = re.sub(r"\s*```$", "", body)
    brace = body.find("{")
    if brace < 0:
        raise PatchError("PATCH_NOT_JSON", "补丁里没有 JSON 对象。")
    try:
        data, _ = json.JSONDecoder().raw_decode(body[brace:])
    except json.JSONDecodeError:
        raise PatchError("PATCH_NOT_JSON", "补丁不是合法的 JSON。") from None
    if not isinstance(data, dict):
        raise PatchError("PATCH_NOT_JSON", "补丁必须是一个 JSON 对象。")
    return data


def plan_changes(config: dict[str, Any], patch: dict[str, Any], transport: Transport | None = None) -> list[dict[str, str]]:
    """The commit actions for this patch, checked against the target branch as it is now.

    Nothing is written here: the branch and the commit come after every file has
    been verified, so a patch that does not fit leaves no trace on the server.
    """
    files = patch.get("files")
    if not isinstance(files, list) or not files:
        raise PatchError("PATCH_EMPTY", "补丁没有包含任何文件改动。")
    if len(files) > MAX_FILES:
        raise PatchError("PATCH_TOO_MANY_FILES", f"补丁改动超过 {MAX_FILES} 个文件。")
    actions: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise PatchError("PATCH_FILE_INVALID", "补丁里的文件项格式不正确。")
        path = safe_path(entry.get("path"))
        if path in seen:
            raise PatchError("PATCH_DUPLICATE_FILE", f"{path} 在补丁里出现了两次。")
        seen.add(path)
        action = str(entry.get("action") or "update").strip().lower()
        base = fetch_file(config, path, transport)
        if action == "create":
            if base is not None:
                raise PatchError("PATCH_FILE_EXISTS", f"{path} 在目标分支上已经存在，不能按新建处理。")
            content = _check_text(entry.get("content"), path)
        elif action == "update":
            if base is None:
                raise PatchError("PATCH_BASE_MISSING", f"目标分支上没有 {path}。")
            content = apply_edits(base, entry.get("edits"), path)
        else:
            raise PatchError("PATCH_ACTION_UNSUPPORTED", f"{path}：只允许新建和修改，不允许删除或重命名。")
        actions.append({"action": action, "file_path": path, "content": content})
    return actions


def _description(patch: dict[str, Any], context: dict[str, Any], actions: list[dict[str, str]]) -> str:
    parts = [str(patch.get("mr_description") or "").strip()]
    lines = ["", "## 自动生成的改动", ""]
    for action in actions:
        verb = "新建" if action["action"] == "create" else "修改"
        lines.append(f"- {verb} `{action['file_path']}`")
    lines.extend(["", "## 背景", ""])
    if context.get("task_id"):
        lines.append(f"- 任务：{context['task_id']}")
    if context.get("question"):
        lines.append(f"- 原始提问：{context['question']}")
    report = str(context.get("report") or "").strip()
    if report:
        lines.extend(["", "## 分析结论（由机器人给出，需人工核对）", "", report])
    lines.extend([
        "",
        "## 审核",
        "",
        "本合并请求由 hermes-hlj 自动创建，只提交到独立分支，没有合并到目标分支。",
        "改动内容与结论都未经人工确认，请审核人逐项核对后再决定是否合并。",
    ])
    parts.append("\n".join(lines))
    return "\n\n".join(part for part in parts if part).strip()[:MAX_DESCRIPTION_CHARS]


def open_merge_request(
    config: dict[str, Any],
    task_id: str,
    patch: dict[str, Any],
    context: dict[str, Any] | None = None,
    transport: Transport | None = None,
) -> dict[str, Any]:
    """Branch, one commit, one merge request with reviewers. Never the target branch.

    The result is safe to store and to report: it carries no token, and a
    failure says which stage stopped and why.
    """
    if not config.get("enabled"):
        return {
            "status": "skipped",
            "code": str(config.get("code") or "GITLAB_NOT_CONFIGURED"),
            "detail": str(config.get("detail") or ""),
        }
    context = context or {}
    target = str(config.get("target_branch") or DEFAULT_TARGET_BRANCH)
    if patch.get("skip"):
        return {
            "status": "skipped",
            "code": "PATCH_DECLINED",
            "detail": _scrub(patch.get("reason") or "模型认为没有把握，未给出补丁。", config),
        }
    try:
        # Everything that can be checked without writing comes first, so a bad
        # patch or a wrong reviewer leaves nothing behind on the server.
        actions = plan_changes(config, patch, transport)
        reviewer_ids, reviewer_names = resolve_reviewers(config, transport)
        branch = branch_name(config, task_id)
    except (GitlabError, PatchError) as exc:
        return {"status": "failed", "stage": "prepare", "code": exc.code, "detail": exc.detail}

    try:
        _api(
            config, "POST", f"projects/{_project(config)}/repository/branches",
            payload={"branch": branch, "ref": target}, transport=transport,
        )
    except GitlabError as exc:
        return {"status": "failed", "stage": "branch", "code": exc.code, "detail": exc.detail, "branch": branch}

    message = str(patch.get("commit_message") or "").strip() or f"fix: {task_id}"
    try:
        commit = _api(
            config, "POST", f"projects/{_project(config)}/repository/commits",
            payload={"branch": branch, "commit_message": message, "actions": actions}, transport=transport,
        )
    except GitlabError as exc:
        return {
            "status": "failed", "stage": "commit", "code": exc.code,
            "detail": f"{exc.detail}（分支 {branch} 已创建，但没有提交内容）", "branch": branch,
        }

    title = str(patch.get("mr_title") or "").strip() or f"fix: {task_id}"
    payload = {
        "source_branch": branch,
        "target_branch": target,
        "title": title,
        "description": _description(patch, context, actions),
        "reviewer_ids": reviewer_ids,
        "remove_source_branch": False,
    }
    status = "opened"
    try:
        merge_request = _api(config, "POST", f"projects/{_project(config)}/merge_requests", payload=payload, transport=transport)
    except GitlabError as exc:
        if exc.code != "GITLAB_CONFLICT":
            return {
                "status": "failed", "stage": "merge_request", "code": exc.code,
                "detail": f"{exc.detail}（分支 {branch} 上已有提交，但没有合并请求）", "branch": branch,
            }
        # The same branch already has an open merge request: report that one.
        existing = _api(
            config, "GET", f"projects/{_project(config)}/merge_requests",
            params={"source_branch": branch, "state": "opened"}, transport=transport,
        )
        if not isinstance(existing, list) or not existing or not isinstance(existing[0], dict):
            return {"status": "failed", "stage": "merge_request", "code": exc.code, "detail": exc.detail, "branch": branch}
        merge_request = existing[0]
        status = "exists"

    return {
        "status": status,
        "branch": branch,
        "target_branch": target,
        "commit": str((commit or {}).get("id") or ""),
        "mr_iid": (merge_request or {}).get("iid"),
        "mr_url": str((merge_request or {}).get("web_url") or ""),
        "title": title,
        "reviewers": reviewer_names,
        "files": [action["file_path"] for action in actions],
    }
