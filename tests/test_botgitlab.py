#!/usr/bin/env python3
"""A bot's change goes up to GitLab as one commit and a merge request for it, and nothing that comes back carries the token."""
from __future__ import annotations
import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))
import botgitlab  # noqa: E402

import http.client  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from typing import Any  # noqa: E402
from unittest import mock  # noqa: E402
from urllib import error as urlerror  # noqa: E402

# Plainly not a real token: if any of it ever turns up where it should not be, the test that sees it says so.
TOKEN = "glpat-fake-value-123"
PROJECT = "limao/order"
COMMIT = "/api/v4/projects/limao%2Forder/repository/commits"
MERGE = "/api/v4/projects/limao%2Forder/merge_requests"
TITLE = "修复订单重复扣款"
DESCRIPTION = "改了三处，见提交说明。"
ACTIONS = [
    {"action": "create", "file_path": "docs/fix.md", "content": "# 修复\n"},
    {"action": "update", "file_path": "order/service.py", "content": "def charge():\n    return 0\n"},
    {"action": "delete", "file_path": "order/old.py"},
]


def closed_port() -> int:
    """The number of a port nothing listens on: one that was held a moment ago and has been let go."""
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        return held.getsockname()[1]


def written(error: BaseException) -> str:
    """The error with the lines that led to it, as a journal would keep it."""
    return "".join(traceback.format_exception(type(error), error, error.__traceback__))


class Handler(BaseHTTPRequestHandler):
    """One request kept in full, then answered."""

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body: Any = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            body = "<not JSON>"
        gitlab = self.server
        gitlab.requests.append({
            "method": self.command, "path": self.path, "body": body,
            "headers": {name.lower(): value for name, value in self.headers.items()},
        })
        # What a test wrote for the path stands before GitLab's own rules.
        answer = gitlab.scripted.get(self.path) or (*gitlab.reply(self.path, self.headers.get("PRIVATE-TOKEN") or "", body), {})
        status, payload, extra = answer
        if self.path in gitlab.delay:
            time.sleep(gitlab.delay[self.path])
        # A string is sent as it is, the way a gateway's own page would be; anything else is GitLab's JSON.
        data = payload if isinstance(payload, bytes) else (payload if isinstance(payload, str) else json.dumps(payload)).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html" if isinstance(payload, str) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in extra.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        gitlab = self.server
        gitlab.requests.append({
            "method": self.command, "path": self.path, "body": None,
            "headers": {name.lower(): value for name, value in self.headers.items()},
        })
        answer = gitlab.scripted.get(self.path) or (*gitlab.get_reply(self.path, self.headers.get("PRIVATE-TOKEN") or ""), {})
        status, payload, extra = answer
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in extra.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        pass  # The default writes a line to stderr for every request.


class GitLab(ThreadingHTTPServer):
    """GitLab as far as a commit and a merge request can tell.

    It knows one project and one token, keeps every request it is asked, and
    answers by GitLab's rules: a token it does not know is refused, a project
    it does not have is not found, a second merge request for a branch is a
    conflict. A test answers a path of its own instead by putting it in
    "scripted", and holds an answer back by putting its path in "delay".
    """

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests: list[dict[str, Any]] = []
        self.merge_requests: list[dict[str, Any]] = []
        self.scripted: dict[str, tuple[int, Any, dict[str, str]]] = {}
        self.delay: dict[str, float] = {}
        self.base = f"http://127.0.0.1:{self.server_address[1]}/api/v4"

    def start(self) -> "GitLab":
        # A short poll, so that closing the server at the end of a test does not wait half a second for it to notice.
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return self

    def close(self) -> None:
        self.shutdown()
        self.server_close()

    def get_reply(self, path: str, token: str) -> tuple[int, Any]:
        """What GitLab answers to a read: /user says whose token it is, everything else is not found."""
        if token != TOKEN:
            return 401, {"message": "401 Unauthorized"}
        if path == "/api/v4/user":
            return 200, {"username": "shuyao", "name": "书瑶", "web_url": "https://git.example.com/shuyao"}
        return 404, {"message": "404 Not Found"}

    def reply(self, path: str, token: str, body: Any) -> tuple[int, Any]:
        """What GitLab would answer: its status and its JSON."""
        if token != TOKEN:
            return 401, {"message": "401 Unauthorized"}
        if not path.startswith("/api/v4/projects/limao%2Forder/"):
            return 404, {"message": "404 Project Not Found"}
        if path == COMMIT:
            if not (isinstance(body, dict) and {"branch", "commit_message", "actions"} <= set(body)):
                return 400, {"message": "branch, commit_message, actions are missing"}
            # As GitLab does, the commit comes back with the address of it.
            return 201, {
                "id": "a1b2c3d4e5f6" * 5, "title": body["commit_message"], "message": body["commit_message"],
                "web_url": f"https://git.example.com/limao/order/-/commit/{'a1b2c3d4e5f6' * 5}",
            }
        if path == MERGE:
            if not (isinstance(body, dict) and body.get("source_branch") and body.get("target_branch")):
                return 400, {"message": "source_branch, target_branch are missing"}
            for opened in self.merge_requests:
                if opened["source_branch"] == body["source_branch"]:
                    return 409, {"message": f"Another open merge request already exists for this source branch: !{opened['iid']}"}
            iid = 6 + len(self.merge_requests)
            opened = {
                "iid": iid, "state": "opened", "title": body.get("title"), "description": body.get("description"),
                "source_branch": body["source_branch"], "target_branch": body["target_branch"],
                "web_url": f"https://git.example.com/limao/order/-/merge_requests/{iid}",
            }
            self.merge_requests.append(opened)
            return 201, opened
        return 404, {"message": "404 Not Found"}

    def handle_error(self, request: Any, client_address: Any) -> None:
        # A client that gave up waiting is not worth a traceback; anything else that went wrong in a handler is shown as usual.
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            super().handle_error(request, client_address)


class Case(unittest.TestCase):
    """A GitLab of the test's own, and a home that knows its address and holds a token that is plainly not a real one."""

    def setUp(self) -> None:
        self.gitlab = GitLab().start()
        self.addCleanup(self.gitlab.close)

    def config(self, **values: Any) -> dict[str, Any]:
        return {"values": {botgitlab.TOKEN_ENV: TOKEN, botgitlab.API_ENV: self.gitlab.base, **values}}

    def open_merge(self, config: dict[str, Any] | None = None, project: str = PROJECT, branch: str = "bot/order-fix") -> dict[str, Any]:
        return botgitlab.open_merge(self.config() if config is None else config, project, "master", branch, TITLE, DESCRIPTION, ACTIONS)

    def refused(self, **calls: Any) -> botgitlab.GitlabError:
        """The error open_merge raised, so that a test reads as the refusal it is about."""
        with self.assertRaises(botgitlab.GitlabError) as caught:
            self.open_merge(**calls)
        return caught.exception

    def paths(self) -> list[str]:
        return [asked["path"] for asked in self.gitlab.requests]


class OpenMergeTests(Case):
    def test_the_change_is_one_commit_and_then_a_merge_request_asked_for_as_gitlab_takes_them(self) -> None:
        self.open_merge()
        self.assertEqual(len(self.gitlab.requests), 2)
        commit, merge = self.gitlab.requests
        self.assertEqual((commit["method"], commit["path"]), ("POST", COMMIT))
        self.assertEqual(commit["body"], {"branch": "bot/order-fix", "start_branch": "master", "commit_message": TITLE, "actions": ACTIONS})
        self.assertEqual((merge["method"], merge["path"]), ("POST", MERGE))
        self.assertEqual(merge["body"], {
            "source_branch": "bot/order-fix", "target_branch": "master", "title": TITLE, "description": DESCRIPTION, "remove_source_branch": True,
        })
        # Both go as JSON, with the token in GitLab's own header and a name this home can be known by.
        for asked in (commit, merge):
            self.assertEqual(asked["headers"].get("private-token"), TOKEN)
            self.assertEqual(asked["headers"].get("content-type"), "application/json")
            self.assertTrue(str(asked["headers"].get("user-agent", "")).startswith("hlj-team-gitlab/"), asked["headers"])
        # Neither is waited for longer than this.
        self.assertEqual(botgitlab.TIMEOUT, 30)

    def test_what_comes_back_is_the_merge_requests_address_and_number(self) -> None:
        answer = self.open_merge()
        self.assertEqual(answer, {"url": "https://git.example.com/limao/order/-/merge_requests/6", "iid": 6, "branch": "bot/order-fix", "project": PROJECT})
        self.assertNotIn(TOKEN, json.dumps(answer))
        self.assertEqual(len(self.gitlab.merge_requests), 1)

    def test_a_project_is_asked_for_by_its_whole_path_and_one_gitlab_does_not_have_is_not_found(self) -> None:
        error = self.refused(project="limao/nobody")
        self.assertEqual(error.code, "GITLAB_NOT_FOUND")
        # The commit was asked for and refused; no merge request followed it.
        self.assertEqual(self.paths(), ["/api/v4/projects/limao%2Fnobody/repository/commits"])

    def test_without_a_token_nothing_is_sent_and_only_the_variable_is_named(self) -> None:
        base = self.gitlab.base
        for config in ({"values": {botgitlab.API_ENV: base}}, {"values": {botgitlab.API_ENV: base, botgitlab.TOKEN_ENV: ""}},
                       {"values": {botgitlab.API_ENV: base, botgitlab.TOKEN_ENV: "  \n"}}, {"values": None}, {}):
            with self.subTest(config=config):
                error = self.refused(config=config)
                self.assertEqual(error.code, "GITLAB_NO_TOKEN")
                self.assertIn(botgitlab.TOKEN_ENV, error.message)
        self.assertEqual(self.gitlab.requests, [])

    def test_a_token_that_cannot_be_a_header_is_refused_without_being_quoted(self) -> None:
        # Sent anyway, a line break or a space inside would be refused by quoting the whole value.
        for broken in ("glpat-fake\r\nvalue-123", "glpat-fake value-123", "glpat-fake-value-123\x7f", "假令牌"):
            with self.subTest(broken=repr(broken)):
                error = self.refused(config=self.config(**{botgitlab.TOKEN_ENV: broken}))
                self.assertEqual(error.code, "GITLAB_BAD_TOKEN")
                self.assertIn(botgitlab.TOKEN_ENV, error.message)
                for piece in re.split(r"[\s\x00-\x1f\x7f]+", broken):
                    if piece:
                        self.assertNotIn(piece, written(error))
        self.assertEqual(self.gitlab.requests, [])

    def test_a_refused_token_stops_before_a_merge_request_is_asked_for(self) -> None:
        for status in (401, 403):
            with self.subTest(status=status):
                self.gitlab.requests.clear()
                self.gitlab.scripted[COMMIT] = (status, {"message": "revoked"}, {})
                error = self.refused()
                self.assertEqual(error.code, "GITLAB_UNAUTHORIZED")
                self.assertEqual(self.paths(), [COMMIT])
        # And by GitLab's own rule: a token it does not know.
        self.gitlab.scripted.clear()
        self.gitlab.requests.clear()
        error = self.refused(config=self.config(**{botgitlab.TOKEN_ENV: "glpat-someone-elses"}))
        self.assertEqual((error.code, self.paths()), ("GITLAB_UNAUTHORIZED", [COMMIT]))

    def test_a_merge_request_gitlab_cannot_find_is_not_found(self) -> None:
        self.gitlab.scripted[MERGE] = (404, {"message": "404 Commit Not Found"}, {})
        error = self.refused()
        # The commit was made first; the merge request was asked for after it and refused.
        self.assertEqual((error.code, self.paths()), ("GITLAB_NOT_FOUND", [COMMIT, MERGE]))

    def test_a_merge_request_already_open_for_the_branch_is_a_conflict(self) -> None:
        self.open_merge()
        error = self.refused()
        self.assertEqual((error.code, len(self.gitlab.merge_requests)), ("GITLAB_CONFLICT", 1))
        # Another branch is another merge request.
        self.assertEqual(self.open_merge(branch="bot/other")["iid"], 7)

    def test_any_other_refusal_is_its_status_and_nothing_gitlab_wrote(self) -> None:
        for status, code in ((400, "GITLAB_HTTP_400"), (500, "GITLAB_HTTP_500"), (502, "GITLAB_HTTP_502")):
            with self.subTest(status=status):
                self.gitlab.scripted[MERGE] = (status, {"message": f"an internal detail, and the token {TOKEN}"}, {})
                error = self.refused()
                self.assertEqual((error.code, str(error)), (code, error.message))
                self.assertNotIn("internal detail", error.message)

    def test_a_gitlab_that_cannot_be_reached_is_a_network_failure(self) -> None:
        error = self.refused(config=self.config(**{botgitlab.API_ENV: f"http://127.0.0.1:{closed_port()}/api/v4"}))
        self.assertEqual(error.code, "GITLAB_NETWORK")
        self.assertEqual(self.gitlab.requests, [])

    def test_a_gitlab_that_never_answers_is_a_timeout(self) -> None:
        self.gitlab.delay[MERGE] = 10.0
        with mock.patch.object(botgitlab, "TIMEOUT", 1.0):
            error = self.refused()
        self.assertEqual((error.code, len(self.gitlab.requests)), ("GITLAB_TIMEOUT", 2))

    def test_the_way_to_gitlab_breaks_in_several_shapes_and_each_is_named(self) -> None:
        broken = (
            (urlerror.URLError(socket.timeout("timed out")), "GITLAB_TIMEOUT"),
            (urlerror.URLError(ConnectionRefusedError(61, "Connection refused")), "GITLAB_NETWORK"),
            (socket.timeout("timed out"), "GITLAB_TIMEOUT"),
            (http.client.BadStatusLine("not http"), "GITLAB_NETWORK"),
            (http.client.IncompleteRead(b"{"), "GITLAB_NETWORK"),
            (http.client.InvalidURL("nonnumeric port: 'x'"), "GITLAB_BAD_API"),
            (ValueError("unknown url type"), "GITLAB_BAD_API"),
        )
        for raised, code in broken:
            with self.subTest(raised=raised):
                with mock.patch.object(botgitlab, "_OPENER") as opener:
                    opener.open.side_effect = raised
                    error = self.refused()
                self.assertEqual(error.code, code)

    def test_an_answer_that_is_not_a_merge_request_is_a_bad_response(self) -> None:
        for answer in ((200, "<html>a gateway's own page</html>", {}), (201, {"message": "created"}, {}), (201, [1, 2], {}), (204, b"", {})):
            with self.subTest(answer=answer):
                self.gitlab.requests.clear()
                self.gitlab.scripted[MERGE] = answer
                error = self.refused()
                self.assertEqual((error.code, self.paths()), ("GITLAB_BAD_RESPONSE", [COMMIT, MERGE]))
                self.assertNotIn("gateway", error.message)

    def test_a_commit_that_does_not_come_back_as_one_gets_no_merge_request(self) -> None:
        for answer in ((200, "<html>a proxy's page</html>", {}), (201, {"ok": True}, {}), (201, [1, 2], {}), (200, b"", {})):
            with self.subTest(answer=answer):
                self.gitlab.requests.clear()
                self.gitlab.scripted[COMMIT] = answer
                error = self.refused()
                # A 2xx that is not an account of a commit is not a commit made, so nothing is asked of it.
                self.assertEqual((error.code, self.paths()), ("GITLAB_BAD_RESPONSE", [COMMIT]))

    def test_a_redirect_is_not_followed(self) -> None:
        # Followed, it would be a GET to wherever the redirect points, carrying the token there.
        elsewhere = self.gitlab.base[:-len("/api/v4")] + "/somewhere/else"
        self.gitlab.scripted[COMMIT] = (302, b"", {"Location": elsewhere})
        error = self.refused()
        self.assertEqual((error.code, self.paths()), ("GITLAB_HTTP_302", [COMMIT]))

    def test_an_address_that_cannot_be_asked_is_refused_before_anything_is_sent(self) -> None:
        # One that is not a server at all, and ones that cannot be made into a request line.
        for base in ("file:///etc/hosts", "ftp://git.example.com/api/v4", "git.example.com/api/v4",
                     "http://[::1/api/v4", "http://127.0.0.1:8000/a pi/v4"):
            with self.subTest(base=base):
                error = self.refused(config=self.config(**{botgitlab.API_ENV: base}))
                self.assertEqual(error.code, "GITLAB_BAD_API")
                self.assertIn(botgitlab.API_ENV, error.message)
        self.assertEqual(self.gitlab.requests, [])

    def test_no_project_at_all_sends_nothing(self) -> None:
        for project in ("", "  ", "/", "///"):
            with self.subTest(project=project):
                error = self.refused(project=project)
                self.assertEqual(error.code, "GITLAB_BAD_PROJECT")
        self.assertEqual(self.gitlab.requests, [])

    def test_no_refusal_ever_carries_the_token(self) -> None:
        errors: list[botgitlab.GitlabError] = []
        # GitLab is made to write the token into every answer it gives, and to give every kind of refusal.
        for path, status in [(COMMIT, status) for status in (400, 401, 403, 404, 409, 422, 500)] + [(MERGE, status) for status in (404, 409, 500)]:
            self.gitlab.scripted[path] = (status, {"message": f"the token is {TOKEN}"}, {})
            errors.append(self.refused())
        self.gitlab.scripted.clear()
        for answer in ((200, f"<html>{TOKEN}</html>", {}), (201, {"message": f"made for {TOKEN}"}, {})):
            self.gitlab.scripted[MERGE] = answer
            errors.append(self.refused())
        self.gitlab.scripted[COMMIT] = (302, b"", {"Location": self.gitlab.base[:-len("/api/v4")] + f"/away?private_token={TOKEN}"})
        errors.append(self.refused())
        self.gitlab.scripted.clear()
        errors.append(self.refused(config=self.config(**{botgitlab.API_ENV: f"http://127.0.0.1:{closed_port()}/api/v4"})))
        self.gitlab.delay[MERGE] = 10.0
        with mock.patch.object(botgitlab, "TIMEOUT", 1.0):
            errors.append(self.refused())
        errors.append(self.refused(config={"values": {botgitlab.API_ENV: self.gitlab.base}}))
        errors.append(self.refused(config=self.config(**{botgitlab.TOKEN_ENV: "glpat-fake\r\nvalue-123"})))
        errors.append(self.refused(project="///"))
        errors.append(self.refused(config=self.config(**{botgitlab.API_ENV: f"file:///{TOKEN}"})))
        # Every code there is a way of being refused by.
        self.assertEqual({error.code for error in errors}, {
            "GITLAB_HTTP_400", "GITLAB_UNAUTHORIZED", "GITLAB_NOT_FOUND", "GITLAB_CONFLICT", "GITLAB_HTTP_422", "GITLAB_HTTP_500",
            "GITLAB_BAD_RESPONSE", "GITLAB_HTTP_302", "GITLAB_NETWORK", "GITLAB_TIMEOUT", "GITLAB_NO_TOKEN",
            "GITLAB_BAD_TOKEN", "GITLAB_BAD_PROJECT", "GITLAB_BAD_API",
        })
        for error in errors:
            for text in (error.message, str(error), repr(error), json.dumps(error.args), written(error)):
                self.assertNotIn(TOKEN, text, error.code)
            # What urllib or json said underneath is left out of a journal: either there was nothing, or it is not shown.
            self.assertTrue(error.__suppress_context__ or error.__context__ is None, error.code)


class AddressTests(unittest.TestCase):
    def test_the_whole_address_is_used_then_the_host_then_the_home_gitlab(self) -> None:
        api, host = botgitlab.API_ENV, botgitlab.HOST_ENV
        self.assertEqual((api, host, botgitlab.TOKEN_ENV, botgitlab.DEFAULT_HOST), ("HLJ_GITLAB_API", "HLJ_GITLAB_HOST", "GITLAB_TOKEN", "git.hunliji.com"))
        default = "https://git.hunliji.com/api/v4"
        # The whole address wins over the host, without the space around it or the slash after it.
        self.assertEqual(botgitlab.api_base({"values": {api: "  http://127.0.0.1:8000/api/v4/ ", host: "git.example.com"}}), "http://127.0.0.1:8000/api/v4")
        self.assertEqual(botgitlab.api_base({"values": {host: " git.example.com "}}), "https://git.example.com/api/v4")
        self.assertEqual(botgitlab.api_base({"values": {}}), default)
        # A home with no values of its own at all.
        for config in ({}, {"values": None}):
            self.assertEqual(botgitlab.api_base(config), default)
        # A blank is no address: the host is asked for instead.
        self.assertEqual(botgitlab.api_base({"values": {api: "  ", host: "git.example.com"}}), "https://git.example.com/api/v4")


class ProjectTests(unittest.TestCase):
    def test_a_project_is_one_piece_of_the_address(self) -> None:
        self.assertEqual(botgitlab.project_path("limao/order"), "limao%2Forder")
        self.assertEqual(botgitlab.project_path(" /limao/order/ "), "limao%2Forder")
        self.assertEqual(botgitlab.project_path("limao/team/order"), "limao%2Fteam%2Forder")
        # Anything else in it that would read as an address is encoded with the slash.
        self.assertEqual(botgitlab.project_path("limao/my order"), "limao%2Fmy%20order")
        self.assertEqual(botgitlab.project_path("limao/order#x?y"), "limao%2Forder%23x%3Fy")
        self.assertEqual(botgitlab.project_path("limao/订单"), "limao%2F%E8%AE%A2%E5%8D%95")

    def test_no_project_at_all_is_refused(self) -> None:
        for repo in ("", "  ", "/", "///", None):
            with self.subTest(repo=repo), self.assertRaises(botgitlab.GitlabError) as caught:
                botgitlab.project_path(repo)
            self.assertEqual(caught.exception.code, "GITLAB_BAD_PROJECT")


class CheckTokenTests(Case):
    """The check the page's 验证 button runs: one read of /user, nothing written, and the token stays out of every word."""

    def check(self, token: str = TOKEN, **values: Any) -> dict:
        return botgitlab.check_token(self.config(**values), token)

    def test_a_token_that_opens_gitlab_is_named_by_its_owner_and_never_repeated(self) -> None:
        answer = self.check()
        self.assertEqual((answer["ok"], len(self.gitlab.requests)), (True, 1))
        asked = self.gitlab.requests[0]
        self.assertEqual((asked["method"], asked["path"]), ("GET", "/api/v4/user"))
        self.assertEqual(asked["headers"].get("private-token"), TOKEN)
        self.assertIn("shuyao", answer["message"])
        self.assertNotIn(TOKEN, answer["message"])

    def test_a_token_gitlab_does_not_know_is_refused_in_words_without_it(self) -> None:
        with self.assertRaises(botgitlab.GitlabError) as caught:
            self.check(token="glpat-wrong")
        error = caught.exception
        self.assertEqual(error.code, "GITLAB_UNAUTHORIZED")
        self.assertNotIn("glpat-wrong", error.message)
        for text in (error.message, written(error)):
            self.assertNotIn(TOKEN, text)

    def test_a_token_that_cannot_go_in_a_header_is_refused_before_anything_is_sent(self) -> None:
        for token in ("", "  ", "two words", "line\nbreak", None):
            with self.subTest(token=token), self.assertRaises(botgitlab.GitlabError) as caught:
                botgitlab.check_token(self.config(), token)
            self.assertEqual(caught.exception.code, "GITLAB_BAD_TOKEN")
        self.assertEqual(self.gitlab.requests, [])

    def test_gitlab_that_cannot_be_reached_says_so(self) -> None:
        with self.assertRaises(botgitlab.GitlabError) as caught:
            self.check(**{botgitlab.API_ENV: f"http://127.0.0.1:{closed_port()}/api/v4"})
        self.assertEqual(caught.exception.code, "GITLAB_NETWORK")


if __name__ == "__main__":
    unittest.main()
