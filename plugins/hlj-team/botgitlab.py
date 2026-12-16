#!/usr/bin/env python3
"""A bot's change handed to GitLab: one commit on a new branch, and a merge request asking for it.

Nothing is asked of a person's git. The files go up through GitLab's REST
API (v4) as one commit on a branch grown from the target branch, and the
merge request is asked for only once that commit has succeeded: from a branch
nobody wrote to it would hold nothing. The token is read by name from the
home's configuration, sent in a header, and never comes back out: what a
refusal leaves behind is a code, never GitLab's own words.
"""

from __future__ import annotations

import http.client
import json
import socket
from typing import Any, Mapping
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

TOKEN_ENV = "GITLAB_TOKEN"
HOST_ENV = "HLJ_GITLAB_HOST"
API_ENV = "HLJ_GITLAB_API"
DEFAULT_HOST = "git.hunliji.com"

TIMEOUT = 30
CHECK_TIMEOUT = 10
USER_AGENT = "hlj-team-gitlab/1"


class GitlabError(Exception):
    """GitLab could not be reached, or refused. The reason is a code, never a body and never the token."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class _NoRedirect(urlrequest.HTTPRedirectHandler):
    """A redirect is not followed: urllib would send a GET in place of the POST, and the token with it, wherever it points."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urlerror.HTTPError(req.full_url, code, msg, headers, fp)


_OPENER = urlrequest.build_opener(_NoRedirect)


def api_base(config: Mapping[str, Any]) -> str:
    """Where GitLab's API is: the whole address when the home gives one, else its host's, else the home GitLab.

    A test points this at a server of its own rather than at the real GitLab.
    """
    values = (config or {}).get("values") or {}
    whole = str(values.get(API_ENV) or "").strip()
    if whole:
        return whole.rstrip("/")
    host = str(values.get(HOST_ENV) or "").strip() or DEFAULT_HOST
    return f"https://{host}/api/v4"


def project_path(repo: str) -> str:
    """A project as GitLab spells it in an address: "limao/order" becomes "limao%2Forder".

    The slash is encoded so that the whole path is one piece of the address, and so is anything
    else in it that would read as an address.
    """
    text = str(repo or "").strip().strip("/")
    if not text:
        raise GitlabError("GITLAB_BAD_PROJECT", "没有指定 GitLab 项目。")
    return urlparse.quote(text, safe="")


def open_merge(config: Mapping[str, Any], project: str, target_branch: str, source_branch: str,
               title: str, description: str, actions: list[dict]) -> dict:
    """Put the files on the source branch, then ask for that branch to be merged into the target branch.

    Each action is one file: {"action": "create", "update" or "delete", "file_path": ...,
    "content": ...}, with no "content" for a deletion. What comes back is the merge request's
    address and number, with the branch and the project it was opened for.
    """
    token = _token(config)
    path = project_path(project)
    base = api_base(config)
    _send(token, f"{base}/projects/{path}/repository/commits", {
        "branch": source_branch,
        "start_branch": target_branch,
        "commit_message": title,
        "actions": list(actions or []),
    })
    # Only a commit that was made gets a merge request asked for it.
    answer = _send(token, f"{base}/projects/{path}/merge_requests", {
        "source_branch": source_branch,
        "target_branch": target_branch,
        "title": title,
        "description": description,
        "remove_source_branch": True,
    })
    return {"url": answer["web_url"], "iid": answer.get("iid"), "branch": source_branch, "project": project}


def _token(config: Mapping[str, Any]) -> str:
    """The token GitLab is asked for, read by name. What is in the variable is never said: only that it is missing, or that it cannot be sent."""
    values = (config or {}).get("values") or {}
    token = str(values.get(TOKEN_ENV) or "").strip()
    if not token:
        # Only the name of the variable is said, never what is in it.
        raise GitlabError("GITLAB_NO_TOKEN", f"没有配置 {TOKEN_ENV}，无法提交到 GitLab。")
    return _whole(token)


def _whole(token: str) -> str:
    """A token as a header may carry it: something, and visible ASCII alone. What is wrong with it is said, never what it was."""
    if not token or not all("!" <= char <= "~" for char in token):
        # A header carries visible ASCII and nothing else. Sent anyway, it would be refused by quoting it in full.
        raise GitlabError("GITLAB_BAD_TOKEN", f"{TOKEN_ENV} 里有空格、换行或不可见的字符，请重新填写。")
    return token


def check_token(config: Mapping[str, Any], token: str) -> dict:
    """Whether a token opens GitLab, asked of /user: one read, nothing written, and the token never comes back out.

    What comes back says whose GitLab it opened, in words; a refusal is the same kind of word the
    deliveries raise, so the caller never has to look at the token again.
    """
    answer = _get(_whole(str(token or "").strip()), f"{api_base(config)}/user")
    who = str(answer.get("username") or answer.get("name") or "").strip()
    return {"ok": True, "message": f"连上了，这把令牌是 {who} 的。" if who else "连上了，这把令牌能用。"}


def _get(token: str, url: str) -> dict:
    """One GET of GitLab's API, the way _send speaks but reading: a JSON object comes back, or a GitlabError does."""
    if not url.startswith(("http://", "https://")):
        raise GitlabError("GITLAB_BAD_API", f"GitLab 的接口地址不是 http 或 https，请检查 {API_ENV} 和 {HOST_ENV}。")
    try:
        request = urlrequest.Request(url, method="GET", headers={"PRIVATE-TOKEN": token, "User-Agent": USER_AGENT})
        with _OPENER.open(request, timeout=CHECK_TIMEOUT) as response:
            body = response.read()
    except urlerror.HTTPError as exc:
        code = exc.code
        if exc.fp is not None:
            exc.close()
        raise _refused(code) from None
    except (ValueError, http.client.InvalidURL):
        raise GitlabError("GITLAB_BAD_API", f"GitLab 的接口地址不对，无法发起请求，请检查 {API_ENV} 和 {HOST_ENV}。") from None
    except urlerror.URLError as exc:
        raise _unreachable(exc.reason) from None
    except (OSError, http.client.HTTPException) as exc:
        raise _unreachable(exc) from None
    try:
        answer = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise GitlabError("GITLAB_BAD_RESPONSE", "GitLab 返回的不是 JSON。") from None
    if not isinstance(answer, dict):
        raise GitlabError("GITLAB_BAD_RESPONSE", "GitLab 返回的不是 JSON。")
    return answer


def _send(token: str, url: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """One POST, as GitLab takes it. What comes back is GitLab's account of what it made, which carries the address of it.

    An answer without that address is not an account of anything, so it is not taken as success.
    """
    if not url.startswith(("http://", "https://")):
        # Only a server is spoken to: urllib would read a file:// address as gladly as a reply.
        raise GitlabError("GITLAB_BAD_API", f"GitLab 的接口地址不是 http 或 https，请检查 {API_ENV} 和 {HOST_ENV}。")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        request = urlrequest.Request(url, data=data, method="POST", headers={
            "Content-Type": "application/json", "PRIVATE-TOKEN": token, "User-Agent": USER_AGENT,
        })
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            body = response.read()
    except urlerror.HTTPError as exc:
        code = exc.code
        # The answer is not read, and its connection is let go of here rather than kept until the error is dropped.
        if exc.fp is not None:
            exc.close()
        raise _refused(code) from None
    except (ValueError, http.client.InvalidURL):
        # An address that cannot be made into a request, such as a bracket left open or a space in it.
        raise GitlabError("GITLAB_BAD_API", f"GitLab 的接口地址不对，无法发起请求，请检查 {API_ENV} 和 {HOST_ENV}。") from None
    except urlerror.URLError as exc:
        raise _unreachable(exc.reason) from None
    except (OSError, http.client.HTTPException) as exc:
        # A connection that gave out, and a reply that was not HTTP: both are the way to GitLab being broken.
        raise _unreachable(exc) from None
    try:
        answer = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise GitlabError("GITLAB_BAD_RESPONSE", "GitLab 返回的不是 JSON。") from None
    made = answer.get("web_url") if isinstance(answer, dict) else None
    if not isinstance(made, str) or not made.strip():
        raise GitlabError("GITLAB_BAD_RESPONSE", "GitLab 没有返回它所做的地址。")
    return answer


def _refused(status: int) -> GitlabError:
    """Why GitLab said no, from its status alone: what it wrote is not repeated."""
    if status in (401, 403):
        return GitlabError("GITLAB_UNAUTHORIZED", "GitLab 不接受这个令牌，或者令牌没有权限。")
    if status == 404:
        return GitlabError("GITLAB_NOT_FOUND", "GitLab 上找不到这个项目，或者令牌看不到它。")
    if status == 409:
        return GitlabError("GITLAB_CONFLICT", "这个分支已经有一个打开的合并请求，或者改动和目标分支有冲突。")
    return GitlabError(f"GITLAB_HTTP_{status}", f"GitLab 返回了 {status}。")


def _unreachable(reason: Any) -> GitlabError:
    """The way to GitLab broke. A wait that ran out says so; everything else is just that it broke."""
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return GitlabError("GITLAB_TIMEOUT", "等待 GitLab 应答超时了。")
    return GitlabError("GITLAB_NETWORK", "连不上 GitLab。")
