#!/usr/bin/env python3
"""GitLab account, project listing, snapshot sync and the background pull: against a local fake GitLab and local repositories, nothing leaves this machine, and no answer carries the token."""
from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib import parse as urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botgit  # noqa: E402
import botgitlab  # noqa: E402
import botkeys  # noqa: E402
import launcher  # noqa: E402

# Plainly not a real token: if any of it ever turns up where it should not, the test that sees it says so.
TOKEN = "glpat-fake-value-123"
OTHER_TOKEN = "glpat-fake-wrong-456"
API_HOST = "https://git.example.com"
PROJECTS_PATH = "/api/v4/projects"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        gitlab = self.server
        token = self.headers.get("PRIVATE-TOKEN") or ""
        gitlab.requests.append({"path": self.path, "token": token,
                                "headers": {name.lower(): value for name, value in self.headers.items()}})
        status, payload, headers = gitlab.answer(self.path, token)
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        pass  # The default writes a line to stderr for every request.


class FakeGitLab(ThreadingHTTPServer):
    """GitLab as far as reading an account and its projects can tell. One token, two pages by default."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests: list[dict[str, object]] = []
        self.token = TOKEN
        self.username = "shuyao"
        self.many = False
        self.pages: dict[int, tuple[list[dict[str, str]], str]] = {
            1: ([
                {"path_with_namespace": "limao/order", "http_url_to_repo": API_HOST + "/limao/order.git"},
                {"path_with_namespace": "limao/pay", "http_url_to_repo": API_HOST + "/limao/pay.git"},
                {"path_with_namespace": "alpha/web", "http_url_to_repo": API_HOST + "/alpha/web.git"},
            ], "2"),
            2: ([
                # The same project again, as GitLab can show one a person is both owner and member of.
                {"path_with_namespace": "limao/order", "http_url_to_repo": API_HOST + "/limao/order.git"},
                {"path_with_namespace": "zeta/api", "http_url_to_repo": API_HOST + "/zeta/api.git"},
                {"path_with_namespace": "no/url"},
            ], ""),
        }
        self.base = f"http://127.0.0.1:{self.server_address[1]}/api/v4"

    def start(self) -> "FakeGitLab":
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return self

    def close(self) -> None:
        self.shutdown()
        self.server_close()

    def answer(self, path: str, token: str) -> tuple[int, object, dict[str, str]]:
        url = urlparse.urlparse(path)
        if url.path == "/api/v4/user":
            if token != self.token:
                return 401, {"message": "401 Unauthorized"}, {}
            return 200, {"username": self.username, "name": "书瑶"}, {}
        if url.path == PROJECTS_PATH:
            if token != self.token:
                return 401, {"message": "401 Unauthorized"}, {}
            query = urlparse.parse_qs(url.query)
            page = int((query.get("page") or ["1"])[0])
            if self.many:
                items = [{"path_with_namespace": f"grp/r{page:03d}", "http_url_to_repo": f"{API_HOST}/grp/r{page:03d}.git"}]
                following = str(page + 1)
            else:
                items, following = self.pages.get(page, ([], ""))
            return 200, items, {"X-Next-Page": following}
        return 404, {"message": "404 Not Found"}, {}


def closed_port() -> int:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        return held.getsockname()[1]


def make_config(home: Path, values: dict[str, str] | None = None) -> dict[str, object]:
    data_dir = home / "hlj-team"
    data_dir.mkdir(parents=True, exist_ok=True)
    return {"home": home, "data_dir": data_dir, "repository_root": home / "repos", "values": dict(values or {})}


def wait_done(case: unittest.TestCase, config: dict, timeout: float = 5.0) -> dict:
    """Wait until the pull reports it is done, then until its thread has really left the floor."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = botgit.pull_status(config)
        if not status["running"]:
            key = botgit._home_key(config)
            with botgit._LOCK:
                entry = botgit._JOBS.get(key) or {}
                thread = entry.get("thread")
            if thread is not None:
                thread.join(timeout=max(0.1, deadline - time.time()))
            return botgit.pull_status(config)
        time.sleep(0.02)
    case.fail("pull job did not finish in time")
    raise AssertionError("unreachable")


def git_env() -> dict[str, str]:
    # The fixture keeps to its own settings: a person's global git config must not change what is being tested.
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def run_git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    done = subprocess.run(["git", *args], cwd=str(cwd) if cwd else None, capture_output=True, text=True, env=git_env())
    if done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {done.stderr}")
    return done


IDENTITY = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def make_repo(base: Path) -> tuple[Path, Path, str]:
    """A work repository with one commit, a bare repository that holds it, and the file:// address of the bare one."""
    work = base / "work"
    bare = base / "remote.git"
    work.mkdir(parents=True)
    run_git(["init", "--quiet", "--initial-branch=main"], cwd=work)
    run_git(["init", "--quiet", "--bare", "--initial-branch=main", str(bare)])
    commit(work, "a.txt", "one", "first")
    url = "file://" + str(bare)
    run_git(["push", "--quiet", url, "main"], cwd=work)
    return work, bare, url


def commit(work: Path, name: str, text: str, message: str) -> None:
    (work / name).write_text(text, encoding="utf-8")
    run_git(["add", name], cwd=work)
    run_git([*IDENTITY, "commit", "--quiet", "-m", message], cwd=work)


def push(work: Path, url: str) -> None:
    run_git([*IDENTITY, "push", "--quiet", url, "main"], cwd=work)


class ServerCase(unittest.TestCase):
    def setUp(self) -> None:
        botgit._JOBS.clear()
        self.server = FakeGitLab().start()
        self.addCleanup(self.server.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.config = make_config(self.home, {"HLJ_GITLAB_API": self.server.base})

    def api_config(self, **extra: str) -> dict:
        values = {"HLJ_GITLAB_API": self.server.base, **extra}
        return make_config(self.home, values)


class AccountStatusTest(ServerCase):
    def test_defaults_without_token_or_cache(self) -> None:
        config = make_config(self.home)
        with mock.patch.object(launcher, "SHELL_ENV", frozenset()):
            status = botgit.account_status(config)
        self.assertEqual(status, {
            "ok": True, "host": "git.hunliji.com", "default_host": "git.hunliji.com", "has_token": False,
            "from_shell": False, "account": "", "repo_root": str(config["repository_root"]),
            "default_root": str(self.home / "repos"), "repos": 0,
        })

    def test_reads_host_token_shell_cache_and_counts_repos(self) -> None:
        config = make_config(self.home, {"GITLAB_TOKEN": TOKEN, "HLJ_GITLAB_HOST": "git.example.com:8929"})
        botkeys.write_json(Path(config["data_dir"]) / botgit.ACCOUNT_FILE, {"username": "shuyao"})
        root = Path(config["repository_root"])
        (root / "alpha" / "web" / ".git").mkdir(parents=True)
        (root / "solo" / ".git").mkdir(parents=True)
        (root / "alpha" / "not-a-repo").mkdir(parents=True)
        with mock.patch.object(launcher, "SHELL_ENV", frozenset({botgit.TOKEN_ENV})):
            status = botgit.account_status(config)
        self.assertTrue(status["has_token"])
        self.assertTrue(status["from_shell"])
        self.assertEqual(status["host"], "git.example.com:8929")
        self.assertEqual(status["account"], "shuyao")
        self.assertEqual(status["repos"], 2)
        self.assertNotIn(TOKEN, json.dumps(status))
        with mock.patch.object(launcher, "SHELL_ENV", frozenset()):
            self.assertFalse(botgit.account_status(config)["from_shell"])


class VerifyTokenTest(ServerCase):
    def test_given_token_opens_gitlab(self) -> None:
        result = botgit.verify_token(self.api_config(), TOKEN)
        self.assertTrue(result["ok"])
        self.assertEqual(result["username"], "shuyao")
        self.assertIn("shuyao", result["message"])
        self.assertNotIn(TOKEN, json.dumps(result))
        self.assertEqual([request["path"] for request in self.server.requests], ["/api/v4/user"])
        self.assertEqual(self.server.requests[0]["token"], TOKEN)

    def test_empty_token_uses_the_saved_one(self) -> None:
        result = botgit.verify_token(self.api_config(GITLAB_TOKEN=TOKEN))
        self.assertTrue(result["ok"])
        self.assertEqual(result["username"], "shuyao")

    def test_refused_token_is_reported_by_code_only(self) -> None:
        result = botgit.verify_token(self.api_config(), OTHER_TOKEN)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "GITLAB_UNAUTHORIZED")
        self.assertNotIn(OTHER_TOKEN, json.dumps(result))

    def test_missing_token(self) -> None:
        result = botgit.verify_token(self.api_config())
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "GITLAB_NO_TOKEN")
        self.assertIn(botgit.TOKEN_ENV, result["error"])

    def test_token_with_whitespace_is_refused_unnamed(self) -> None:
        bad = "glpat-fake-value 123"
        result = botgit.verify_token(self.api_config(), bad)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "GITLAB_BAD_TOKEN")
        self.assertNotIn(bad, json.dumps(result))

    def test_unreachable_gitlab(self) -> None:
        config = make_config(self.home, {"HLJ_GITLAB_API": f"http://127.0.0.1:{closed_port()}/api/v4"})
        result = botgit.verify_token(config, TOKEN)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "GITLAB_NETWORK")
        self.assertNotIn(TOKEN, json.dumps(result))

    def test_account_dispatches_status_verify_save(self) -> None:
        config = self.api_config()
        self.assertTrue(botgit.account(config, "status")["ok"])
        self.assertTrue(botgit.account(config, "verify", "", TOKEN)["ok"])
        saved = botgit.account(config, "save", "git.example.com", TOKEN)
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["has_token"])


class SaveAccountTest(ServerCase):
    def test_saves_host_and_token_and_caches_username(self) -> None:
        env_path = self.home / ".env"
        env_path.write_text("FOO=bar\nHLJ_GITLAB_HOST=old.example.com\nGITLAB_TOKEN=stale\nKEEP=1\n", encoding="utf-8")
        config = make_config(self.home, {"HLJ_GITLAB_API": self.server.base})
        with mock.patch.object(launcher, "SHELL_ENV", frozenset()):
            result = botgit.save_account(config, "git.example.com", TOKEN)
        self.assertTrue(result["ok"])
        self.assertEqual(result["host"], "git.example.com")
        self.assertTrue(result["has_token"])
        self.assertEqual(result["account"], "shuyao")
        self.assertIn("shuyao", result["message"])
        self.assertNotIn(TOKEN, json.dumps(result, ensure_ascii=False))
        lines = env_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ["FOO=bar", "HLJ_GITLAB_HOST=git.example.com", f"GITLAB_TOKEN={TOKEN}", "KEEP=1"])
        self.assertEqual(stat.S_IMODE(env_path.stat().st_mode), 0o600)
        cache_path = Path(config["data_dir"]) / botgit.ACCOUNT_FILE
        self.assertEqual(stat.S_IMODE(cache_path.stat().st_mode), 0o600)
        self.assertEqual(botkeys.read_json(cache_path), {"username": "shuyao"})

    def test_saves_host_with_port_without_touching_token(self) -> None:
        config = make_config(self.home, {"HLJ_GITLAB_API": self.server.base})
        result = botgit.save_account(config, "localhost:8929", "")
        self.assertTrue(result["ok"])
        self.assertEqual(result["host"], "localhost:8929")
        self.assertFalse(result["has_token"])
        self.assertEqual((self.home / ".env").read_text(encoding="utf-8"), "HLJ_GITLAB_HOST=localhost:8929\n")
        self.assertFalse((Path(config["data_dir"]) / botgit.ACCOUNT_FILE).exists())
        self.assertEqual(self.server.requests, [])

    def test_refused_token_writes_nothing(self) -> None:
        config = make_config(self.home, {"HLJ_GITLAB_API": self.server.base})
        result = botgit.save_account(config, "git.example.com", OTHER_TOKEN)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "GITLAB_UNAUTHORIZED")
        self.assertNotIn(OTHER_TOKEN, json.dumps(result))
        self.assertFalse((self.home / ".env").exists())
        self.assertFalse((Path(config["data_dir"]) / botgit.ACCOUNT_FILE).exists())
        # A .env that was already there stays byte for byte the same.
        other_home = self.base / "other-home"
        other_home.mkdir()
        env_path = other_home / ".env"
        env_path.write_text("KEEP=1\n", encoding="utf-8")
        config2 = make_config(other_home, {"HLJ_GITLAB_API": self.server.base})
        self.assertFalse(botgit.save_account(config2, "git.example.com", OTHER_TOKEN)["ok"])
        self.assertEqual(env_path.read_text(encoding="utf-8"), "KEEP=1\n")

    def test_bad_host_is_refused_before_anything_is_written(self) -> None:
        config = self.api_config()
        for host in ["https://git.example.com", "git.example.com/api/v4", "git example.com",
                     "git.example.com:abc", "git.example.com:70000", "git.example.com/path", "a..b"]:
            result = botgit.save_account(config, host, TOKEN)
            self.assertFalse(result["ok"], host)
            self.assertTrue(result["error"], host)
            self.assertNotIn(TOKEN, json.dumps(result, ensure_ascii=False))
        self.assertFalse((self.home / ".env").exists())
        self.assertFalse((Path(config["data_dir"]) / botgit.ACCOUNT_FILE).exists())

    def test_saves_only_the_snapshot_folder_and_makes_it(self) -> None:
        config = make_config(self.home, {"HLJ_GITLAB_API": self.server.base})
        wanted = self.base / "elsewhere" / "snapshots"
        with mock.patch.object(launcher, "SHELL_ENV", frozenset()):
            result = botgit.save_account(config, "", "", str(wanted))
        self.assertTrue(result["ok"])
        self.assertEqual(result["repo_root"], str(wanted))
        self.assertEqual(result["default_root"], str(self.home / "repos"))
        self.assertTrue(wanted.is_dir())
        self.assertFalse(result["has_token"])
        self.assertIn("本地保存位置", result["message"])
        self.assertEqual((self.home / ".env").read_text(encoding="utf-8"), f"HLJ_REPO_ROOT={wanted}\n")
        # Only the folder was asked for: GitLab was not called and no account was cached.
        self.assertEqual(self.server.requests, [])
        self.assertFalse((Path(config["data_dir"]) / botgit.ACCOUNT_FILE).exists())

    def test_a_folder_that_is_no_whole_path_or_is_a_file_is_refused(self) -> None:
        config = self.api_config()
        a_file = self.base / "plain.txt"
        a_file.write_text("x", encoding="utf-8")
        for root in ["repos", "relative/path", str(a_file), "/tmp/bad\npath", "/tmp/bad\rpath"]:
            result = botgit.save_account(config, "", "", root)
            self.assertFalse(result["ok"], root)
            self.assertTrue(result["error"], root)
        self.assertFalse((self.home / ".env").exists())

    def test_a_refused_token_leaves_the_folder_alone_too(self) -> None:
        config = make_config(self.home, {"HLJ_GITLAB_API": self.server.base})
        wanted = self.base / "elsewhere"
        result = botgit.save_account(config, "", OTHER_TOKEN, str(wanted))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "GITLAB_UNAUTHORIZED")
        self.assertFalse(wanted.exists())
        self.assertFalse((self.home / ".env").exists())

    def test_nothing_to_save_and_bad_token_value(self) -> None:
        config = self.api_config()
        self.assertFalse(botgit.save_account(config)["ok"])
        quoted = "glpat-fake-'quoted'"
        result = botgit.save_account(config, "git.example.com", quoted)
        self.assertFalse(result["ok"])
        self.assertNotIn(quoted, json.dumps(result, ensure_ascii=False))
        self.assertFalse((self.home / ".env").exists())


class ListDirsTest(ServerCase):
    def test_lists_folders_only_and_leaves_out_the_dotted_ones(self) -> None:
        base = self.base / "tree"
        (base / "beta" / "inner").mkdir(parents=True)
        (base / "Alpha").mkdir()
        (base / ".hidden").mkdir()
        (base / "file.txt").write_text("x", encoding="utf-8")
        out = botgit.list_dirs(self.config, str(base))
        self.assertTrue(out["ok"])
        self.assertEqual(out["path"], str(base.resolve()))
        self.assertEqual(out["parent"], str(base.resolve().parent))
        self.assertEqual([entry["name"] for entry in out["dirs"]], ["Alpha", "beta"])
        self.assertEqual(out["dirs"][1]["path"], str(base.resolve() / "beta"))
        self.assertFalse(out["truncated"])
        # Only names and paths come back: no file is read and nothing else about the machine is told.
        self.assertEqual(set(out), {"ok", "path", "parent", "wanted", "dirs", "truncated"})
        self.assertEqual(out["wanted"], "")
        self.assertEqual(set(out["dirs"][0]), {"name", "path"})

    def test_without_a_path_it_opens_the_snapshot_folder_and_says_what_is_wrong(self) -> None:
        root = Path(self.config["repository_root"])
        (root / "team").mkdir(parents=True)
        out = botgit.list_dirs(self.config)
        self.assertEqual(out["path"], str(root.resolve()))
        self.assertEqual([entry["name"] for entry in out["dirs"]], ["team"])
        # A folder that is not there yet opens from the nearest folder above it, and says which one was asked for.
        missing = botgit.list_dirs(self.config, str(self.base / "nope" / "deeper"))
        self.assertTrue(missing["ok"])
        self.assertEqual(missing["path"], str(self.base.resolve()))
        self.assertEqual(missing["wanted"], str((self.base / "nope" / "deeper").resolve()))
        a_file = self.base / "plain.txt"
        a_file.write_text("x", encoding="utf-8")
        self.assertFalse(botgit.list_dirs(self.config, str(a_file))["ok"])


class ListProjectsTest(ServerCase):
    def test_two_pages_deduplicated_and_sorted(self) -> None:
        repos = botgit.list_projects(self.api_config(GITLAB_TOKEN=TOKEN))
        self.assertEqual(repos, [
            ("alpha/web", API_HOST + "/alpha/web.git"),
            ("limao/order", API_HOST + "/limao/order.git"),
            ("limao/pay", API_HOST + "/limao/pay.git"),
            ("zeta/api", API_HOST + "/zeta/api.git"),
        ])
        self.assertEqual([request["path"] for request in self.server.requests], [
            PROJECTS_PATH + "?membership=true&simple=true&per_page=100&page=1",
            PROJECTS_PATH + "?membership=true&simple=true&per_page=100&page=2",
        ])
        self.assertTrue(all(request["token"] == TOKEN for request in self.server.requests))

    def test_explicit_token(self) -> None:
        repos = botgit.list_projects(self.api_config(), TOKEN)
        self.assertEqual(len(repos), 4)

    def test_missing_token_raises(self) -> None:
        with self.assertRaises(botgitlab.GitlabError) as caught:
            botgit.list_projects(self.api_config())
        self.assertEqual(caught.exception.code, "GITLAB_NO_TOKEN")

    def test_refusal_raises_with_status_mapped_code_and_no_token(self) -> None:
        with self.assertRaises(botgitlab.GitlabError) as caught:
            botgit.list_projects(self.api_config(), OTHER_TOKEN)
        self.assertEqual(caught.exception.code, "GITLAB_UNAUTHORIZED")
        self.assertNotIn(OTHER_TOKEN, str(caught.exception))
        self.assertNotIn(OTHER_TOKEN, caught.exception.message)

    def test_stops_at_two_hundred_pages(self) -> None:
        self.server.many = True
        repos = botgit.list_projects(self.api_config(GITLAB_TOKEN=TOKEN))
        self.assertEqual(len(repos), 200)
        self.assertEqual(repos[0][0], "grp/r001")
        self.assertEqual(repos[-1][0], "grp/r200")
        self.assertEqual(len(self.server.requests), 200)
        self.assertTrue(self.server.requests[-1]["path"].endswith("&page=200"))


class SyncReposTest(ServerCase):
    def setUp(self) -> None:
        super().setUp()
        self.work, self.bare, self.url = make_repo(self.base / "origin")
        self.root = self.base / "repos"
        self.token = "glpat-fake-sync-token-789"

    def sync(self, repos: list[tuple[str, str]], progress=None) -> dict:
        return botgit.sync_repos(self.root, repos, self.token, progress)

    def test_clone_then_current_then_update(self) -> None:
        steps: list[tuple] = []
        first = self.sync([("limao/order", self.url)], lambda *args: steps.append(args))
        self.assertEqual(first, {"cloned": 1, "updated": 0, "current": 0, "skipped": 0, "failed": 0, "problems": []})
        self.assertEqual(steps, [(1, 1, "limao/order", "cloned")])
        target = self.root / "limao" / "order"
        self.assertEqual((target / "a.txt").read_text(encoding="utf-8"), "one")
        origin = run_git(["remote", "get-url", "origin"], cwd=target).stdout.strip()
        self.assertEqual(origin, self.url)
        self.assertNotIn(self.token, origin)
        self.assertNotIn(self.token, (target / ".git" / "config").read_text(encoding="utf-8"))

        steps.clear()
        second = self.sync([("limao/order", self.url)], lambda *args: steps.append(args))
        self.assertEqual(second["current"], 1)
        self.assertEqual(second["cloned"] + second["updated"] + second["skipped"] + second["failed"], 0)
        self.assertEqual(steps, [(1, 1, "limao/order", "current")])

        commit(self.work, "a.txt", "two", "second")
        push(self.work, self.url)
        steps.clear()
        third = self.sync([("limao/order", self.url)], lambda *args: steps.append(args))
        self.assertEqual(third, {"cloned": 0, "updated": 1, "current": 0, "skipped": 0, "failed": 0, "problems": []})
        self.assertEqual(steps, [(1, 1, "limao/order", "updated")])
        self.assertEqual((target / "a.txt").read_text(encoding="utf-8"), "two")

    def test_local_change_is_skipped_and_reported(self) -> None:
        self.sync([("limao/order", self.url)])
        target = self.root / "limao" / "order"
        (target / "a.txt").write_text("mine", encoding="utf-8")
        commit(self.work, "a.txt", "two", "second")
        push(self.work, self.url)
        result = self.sync([("limao/order", self.url)])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(len(result["problems"]), 1)
        self.assertIn("limao/order", result["problems"][0])
        self.assertIn("本地改动", result["problems"][0])
        self.assertNotIn(self.token, result["problems"][0])
        self.assertEqual((target / "a.txt").read_text(encoding="utf-8"), "mine")

    def test_non_git_directory_is_skipped(self) -> None:
        plain = self.root / "grp" / "plain"
        plain.mkdir(parents=True)
        (plain / "keep.txt").write_text("keep", encoding="utf-8")
        result = self.sync([("grp/plain", self.url)])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(result["problems"]), 1)
        self.assertIn("grp/plain", result["problems"][0])
        self.assertIn("不是 git 仓库", result["problems"][0])
        self.assertEqual((plain / "keep.txt").read_text(encoding="utf-8"), "keep")
        self.assertFalse((plain / ".git").exists())

    def test_clone_failure_reports_category_without_git_output_or_token(self) -> None:
        bad_url = "file://" + str(self.base / "missing.git")
        result = self.sync([("grp/missing", bad_url)])
        self.assertEqual((result["cloned"], result["failed"]), (0, 1))
        self.assertEqual(len(result["problems"]), 1)
        self.assertIn("grp/missing", result["problems"][0])
        self.assertIn("克隆失败", result["problems"][0])
        self.assertNotIn(self.token, result["problems"][0])
        self.assertNotIn("fatal", result["problems"][0])

    def test_mixed_list_counts_states_and_progress(self) -> None:
        self.sync([("limao/order", self.url)])
        plain = self.root / "grp" / "plain"
        plain.mkdir(parents=True)
        (plain / "keep.txt").write_text("keep", encoding="utf-8")
        steps: list[tuple] = []
        repos = [("limao/order", self.url), ("limao/new", self.url), ("grp/plain", self.url),
                 ("grp/bad", "file://" + str(self.base / "missing.git"))]
        result = self.sync(repos, lambda *args: steps.append(args))
        self.assertEqual(result["cloned"], 1)
        self.assertEqual(result["current"], 1)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["updated"], 0)
        self.assertEqual([step[3] for step in steps], ["current", "cloned", "skipped", "failed"])
        self.assertEqual([step[0] for step in steps], [1, 2, 3, 4])
        self.assertTrue(all(step[1] == 4 for step in steps))
        self.assertEqual([step[2] for step in steps], ["limao/order", "limao/new", "grp/plain", "grp/bad"])
        self.assertEqual(len(result["problems"]), 2)

    def test_token_travels_only_in_the_environment(self) -> None:
        root = self.base / "mocked"
        captured: list[dict] = []

        class Done:
            returncode = 0
            stdout = ""
            stderr = ""

        def fake_run(argv, **kwargs):
            env = dict(kwargs.get("env") or {})
            script = Path(str(env.get("GIT_ASKPASS") or ""))
            captured.append({
                "argv": list(argv), "env": env, "cwd": kwargs.get("cwd"),
                "script": script.read_text(encoding="utf-8") if script.is_file() else "",
                "script_path": script,
                "dir_mode": stat.S_IMODE(os.stat(script.parent).st_mode) if script.parent.exists() else None,
                "file_mode": stat.S_IMODE(os.stat(script).st_mode) if script.exists() else None,
            })
            return Done()

        with mock.patch.object(botgit.subprocess, "run", side_effect=fake_run):
            result = botgit.sync_repos(root, [("limao/order", API_HOST + "/limao/order.git")], TOKEN)
        self.assertEqual(result, {"cloned": 1, "updated": 0, "current": 0, "skipped": 0, "failed": 0, "problems": []})
        self.assertEqual(len(captured), 1)
        call = captured[0]
        argv = call["argv"]
        self.assertEqual(argv[0], "git")
        self.assertEqual(argv[1:3], ["-c", "credential.helper="])
        self.assertEqual(argv[3], "-c")
        self.assertTrue(argv[4].startswith("core.askPass="))
        script_path = argv[4].split("=", 1)[1]
        self.assertEqual(script_path, str(call["script_path"]))
        self.assertEqual(argv[5:9], ["clone", "--depth", "1", "--quiet"])
        self.assertEqual(argv[9], API_HOST + "/limao/order.git")
        self.assertEqual(argv[10], str(root / "limao" / "order"))
        self.assertNotIn(TOKEN, " ".join(argv))
        self.assertEqual(call["env"]["GIT_ASKPASS"], script_path)
        self.assertEqual(call["env"]["HLJ_GIT_USER"], "oauth2")
        self.assertEqual(call["env"]["HLJ_GIT_TOKEN"], TOKEN)
        self.assertEqual(call["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertNotIn(TOKEN, call["script"])
        self.assertEqual(call["dir_mode"], 0o700)
        self.assertEqual(call["file_mode"], 0o700)
        self.assertFalse(call["script_path"].exists())
        self.assertFalse(call["script_path"].parent.exists())

    def test_askpass_script_answers_username_and_password(self) -> None:
        script = self.base / "askpass.sh"
        script.write_text(botgit.ASKPASS, encoding="utf-8")
        os.chmod(script, 0o700)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HLJ_GIT_USER": "oauth2", "HLJ_GIT_TOKEN": TOKEN}
        user = subprocess.run(["/bin/sh", str(script), "Username for 'https://git.example.com': "],
                              capture_output=True, text=True, env=env)
        self.assertEqual(user.stdout.strip(), "oauth2")
        password = subprocess.run(["/bin/sh", str(script), "Password for 'https://oauth2@git.example.com': "],
                                  capture_output=True, text=True, env=env)
        self.assertEqual(password.stdout.strip(), TOKEN)
        chinese = subprocess.run(["/bin/sh", str(script), "用户名 for 'https://git.example.com': "],
                                 capture_output=True, text=True, env=env)
        self.assertEqual(chinese.stdout.strip(), "oauth2")


REPOS = [
    ("alpha/web", API_HOST + "/alpha/web.git"),
    ("limao/order", API_HOST + "/limao/order.git"),
    ("zeta/api", API_HOST + "/zeta/api.git"),
]


class PullJobTest(ServerCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = self.api_config(GITLAB_TOKEN=TOKEN)

    def test_start_progress_finish_and_state_file(self) -> None:
        seen: dict[str, object] = {}

        def fake_list(config, token=None):
            seen["list_token"] = token
            return list(REPOS)

        def fake_sync(root, repos, token, progress=None):
            seen["sync"] = (root, list(repos), token)
            for index, (name, _) in enumerate(repos):
                progress(index + 1, len(repos), name, ["cloned", "current", "failed"][index])
            return {"cloned": 1, "updated": 0, "current": 1, "skipped": 0, "failed": 1,
                    "problems": ["zeta/api：克隆失败"]}

        with mock.patch.object(botgit, "list_projects", side_effect=fake_list), \
                mock.patch.object(botgit, "sync_repos", side_effect=fake_sync):
            started = botgit.start_pull(self.config)
            self.assertTrue(started["ok"])
            self.assertTrue(started["started"])
            self.assertTrue(started["job"])
            self.assertNotIn(TOKEN, json.dumps(started))
            final = wait_done(self, self.config)

        self.assertEqual(seen["list_token"], TOKEN)
        self.assertEqual(seen["sync"], (self.config["repository_root"], REPOS, TOKEN))
        self.assertEqual(final["ok"], True)
        self.assertFalse(final["running"])
        self.assertEqual(final["job"], started["job"])
        self.assertEqual(final["total"], 3)
        self.assertEqual(final["done"], 3)
        self.assertEqual(final["current"], "")
        self.assertEqual(final["cloned"], 1)
        self.assertEqual(final["updated"], 0)
        self.assertEqual(final["current_count"], 1)
        self.assertEqual(final["skipped"], 0)
        self.assertEqual(final["failed"], 1)
        self.assertEqual(final["problems"], ["zeta/api：克隆失败"])
        self.assertTrue(final["started_at"])
        self.assertTrue(final["ended_at"])
        self.assertEqual(final["error"], "")
        self.assertNotIn(TOKEN, json.dumps(final, ensure_ascii=False))

        pull_file = Path(self.config["data_dir"]) / botgit.PULL_FILE
        self.assertTrue(pull_file.exists())
        self.assertEqual(stat.S_IMODE(pull_file.stat().st_mode), 0o600)
        saved = json.loads(pull_file.read_text(encoding="utf-8"))
        for name in ("running", "job", "total", "done", "cloned", "updated", "current_count",
                     "skipped", "failed", "problems", "started_at", "ended_at", "error"):
            self.assertEqual(saved[name], final[name], name)
        self.assertNotIn(TOKEN, pull_file.read_text(encoding="utf-8"))

    def test_shows_progress_and_refuses_a_second_job(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def fake_list(config, token=None):
            return list(REPOS)

        def fake_sync(root, repos, token, progress=None):
            progress(1, len(repos), repos[0][0], "cloned")
            entered.set()
            if not release.wait(5):
                raise AssertionError("test never released the fake sync")
            return {"cloned": 1, "updated": 0, "current": 0, "skipped": 0, "failed": 0, "problems": []}

        with mock.patch.object(botgit, "list_projects", side_effect=fake_list), \
                mock.patch.object(botgit, "sync_repos", side_effect=fake_sync):
            first = botgit.start_pull(self.config)
            self.assertTrue(first["ok"])
            self.assertTrue(entered.wait(5))
            middle = botgit.pull_status(self.config)
            self.assertTrue(middle["running"])
            self.assertEqual(middle["job"], first["job"])
            self.assertEqual(middle["total"], 3)
            self.assertEqual(middle["done"], 1)
            self.assertEqual(middle["cloned"], 1)
            self.assertEqual(middle["current"], REPOS[0][0])
            second = botgit.start_pull(self.config)
            self.assertFalse(second["ok"])
            self.assertTrue(second["error"])
            self.assertNotIn(TOKEN, json.dumps(second, ensure_ascii=False))
            release.set()
            final = wait_done(self, self.config)
        self.assertFalse(final["running"])
        self.assertEqual(final["job"], first["job"])
        self.assertEqual(final["done"], 3)
        self.assertEqual(final["cloned"], 1)

    def test_no_token_refuses_to_start(self) -> None:
        config = make_config(self.home, {"HLJ_GITLAB_API": self.server.base})
        result = botgit.start_pull(config)
        self.assertFalse(result["ok"])
        self.assertIn(botgit.TOKEN_ENV, result["error"])
        self.assertFalse((Path(config["data_dir"]) / botgit.PULL_FILE).exists())
        status = botgit.pull_status(config)
        self.assertFalse(status["running"])
        self.assertEqual(status["job"], "")

    def test_gitlab_refusal_ends_the_job_with_its_message(self) -> None:
        message = "GitLab 不接受这个令牌，或者令牌没有权限。"

        def fake_list(config, token=None):
            raise botgitlab.GitlabError("GITLAB_UNAUTHORIZED", message)

        with mock.patch.object(botgit, "list_projects", side_effect=fake_list):
            started = botgit.start_pull(self.config)
            self.assertTrue(started["ok"])
            final = wait_done(self, self.config)
        self.assertFalse(final["running"])
        self.assertEqual(final["error"], message)
        self.assertEqual(final["total"], 0)
        self.assertEqual(final["done"], 0)
        self.assertTrue(final["ended_at"])
        self.assertNotIn(TOKEN, json.dumps(final, ensure_ascii=False))

    def test_unexpected_error_keeps_token_out_of_the_status(self) -> None:
        def fake_list(config, token=None):
            raise RuntimeError(f"boom {TOKEN}")

        with mock.patch.object(botgit, "list_projects", side_effect=fake_list):
            botgit.start_pull(self.config)
            final = wait_done(self, self.config)
        self.assertFalse(final["running"])
        self.assertIn("RuntimeError", final["error"])
        self.assertNotIn(TOKEN, json.dumps(final, ensure_ascii=False))

    def test_pull_status_reads_the_file_after_a_restart(self) -> None:
        def fake_list(config, token=None):
            return list(REPOS)

        def fake_sync(root, repos, token, progress=None):
            progress(1, len(repos), repos[0][0], "updated")
            return {"cloned": 0, "updated": 1, "current": 0, "skipped": 0, "failed": 0, "problems": []}

        with mock.patch.object(botgit, "list_projects", side_effect=fake_list), \
                mock.patch.object(botgit, "sync_repos", side_effect=fake_sync):
            started = botgit.start_pull(self.config)
            final = wait_done(self, self.config)
        botgit._JOBS.clear()
        reread = botgit.pull_status(self.config)
        self.assertEqual(reread, final)
        self.assertEqual(reread["job"], started["job"])
        self.assertEqual(reread["updated"], 1)

    def test_pull_status_defaults_and_stale_or_corrupt_file(self) -> None:
        config = make_config(self.home, {"HLJ_GITLAB_API": self.server.base})
        blank = botgit.pull_status(config)
        self.assertEqual(blank, {
            "ok": True, "running": False, "job": "", "total": 0, "done": 0, "current": "",
            "cloned": 0, "updated": 0, "current_count": 0, "skipped": 0, "failed": 0,
            "problems": [], "started_at": "", "ended_at": "", "error": "",
        })
        pull_file = Path(config["data_dir"]) / botgit.PULL_FILE
        # A file left saying running belongs to a panel that is gone: nothing is pulling for it now.
        botkeys.write_json(pull_file, {"ok": True, "running": True, "job": "old", "total": 2, "done": 1,
                                       "current": "limao/order", "cloned": 1, "updated": 0, "current_count": 0,
                                       "skipped": 0, "failed": 0, "problems": [], "started_at": "2026-12-18 10:00",
                                       "ended_at": "", "error": ""})
        stale = botgit.pull_status(config)
        self.assertFalse(stale["running"])
        self.assertEqual(stale["job"], "old")
        self.assertEqual(stale["total"], 2)
        self.assertEqual(stale["done"], 1)
        self.assertEqual(stale["cloned"], 1)
        pull_file.write_text("{not json", encoding="utf-8")
        corrupt = botgit.pull_status(config)
        self.assertEqual(corrupt["job"], "")
        self.assertEqual(corrupt["cloned"], 0)
        self.assertEqual(corrupt["problems"], [])
        self.assertFalse(corrupt["running"])


if __name__ == "__main__":
    unittest.main()
