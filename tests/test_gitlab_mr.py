#!/usr/bin/env python3
"""The GitLab merge request: a branch of its own, one commit, reviewers on it.

What is checked here is what must never go wrong: nothing is written to the
target branch, nothing is written at all when the patch or the reviewer does
not check out, and the token never leaves the request.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "group/project"
TOKEN = "glpat-secret-token"
BASE_FILE = "def pay():\n    retry = 0\n    return retry\n"


def load(relative: str) -> types.ModuleType:
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_mr_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


gitlab = load("plugins/hlj-team/gitlab_mr.py")


class FakeGitlab:
    """A GitLab that answers like the API does and remembers every call."""

    def __init__(self, files: dict[str, str] | None = None, members: list[dict[str, Any]] | None = None,
                 conflict: bool = False, status: int | None = None) -> None:
        self.files = dict(files or {})
        self.members = list(members or [])
        self.conflict = conflict
        self.status = status
        self.calls: list[dict[str, Any]] = []
        self.commits: list[dict[str, Any]] = []
        self.merge_requests: list[dict[str, Any]] = []

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: int) -> tuple[int, str]:
        parts = urlsplit(url)
        path = parts.path.split("/api/v4/", 1)[1]
        query = {key: value[0] for key, value in parse_qs(parts.query).items()}
        payload = json.loads(body.decode("utf-8")) if body else None
        self.calls.append({
            "method": method, "path": path, "query": query, "payload": payload,
            "token": headers.get("PRIVATE-TOKEN"),
        })
        if self.status:
            return self.status, json.dumps({"message": "boom"})
        if method == "GET" and path.endswith("/members/all"):
            needle = query.get("query", "").lower()
            found = [
                member for member in self.members
                if needle in str(member.get("username", "")).lower() or needle in str(member.get("name", "")).lower()
            ]
            return 200, json.dumps(found)
        if method == "GET" and "/repository/files/" in path:
            name = unquote(path.split("/repository/files/", 1)[1].rsplit("/raw", 1)[0])
            if name in self.files:
                return 200, self.files[name]
            return 404, json.dumps({"message": "404 File Not Found"})
        if method == "POST" and path.endswith("/repository/branches"):
            return 201, json.dumps({"name": payload["branch"]})
        if method == "POST" and path.endswith("/repository/commits"):
            self.commits.append(payload)
            return 201, json.dumps({"id": "c0ffee1234"})
        if method == "POST" and path.endswith("/merge_requests"):
            if self.conflict:
                return 409, json.dumps({"message": "Another open merge request already exists for this source branch"})
            self.merge_requests.append(payload)
            return 201, json.dumps({"iid": 7, "web_url": "https://gitlab.example/group/project/-/merge_requests/7"})
        if method == "GET" and path.endswith("/merge_requests"):
            return 200, json.dumps([{"iid": 7, "web_url": "https://gitlab.example/group/project/-/merge_requests/7"}])
        raise AssertionError(f"unexpected call {method} {path}")

    @property
    def writes(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if call["method"] == "POST"]


def config(**overrides: str) -> dict[str, Any]:
    values = {
        gitlab.URL_ENV: "https://gitlab.example",
        gitlab.TOKEN_ENV: TOKEN,
        gitlab.PROJECT_ENV: PROJECT,
        gitlab.REVIEWERS_ENV: "alice",
    }
    values.update(overrides)
    return gitlab.settings(values)


def patch(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "commit_message": "fix: 回调重试次数",
        "mr_title": "修复支付回调丢失",
        "mr_description": "把重试次数从 0 改成 3。",
        "files": [{"path": "src/pay.py", "action": "update", "edits": [{"old": "retry = 0", "new": "retry = 3"}]}],
    }
    value.update(overrides)
    return value


class SettingsTest(unittest.TestCase):
    def test_an_empty_url_leaves_the_feature_off(self) -> None:
        result = gitlab.settings({})
        self.assertFalse(result["enabled"])
        self.assertEqual(result["code"], "GITLAB_NOT_CONFIGURED")
        self.assertIn(gitlab.URL_ENV, result["detail"])

    def test_the_switch_turns_it_off(self) -> None:
        result = config(**{gitlab.MODE_ENV: "off"})
        self.assertFalse(result["enabled"])
        self.assertEqual(result["code"], "GITLAB_MR_OFF")

    def test_a_merge_request_without_a_reviewer_is_not_opened(self) -> None:
        result = config(**{gitlab.REVIEWERS_ENV: ""})
        self.assertFalse(result["enabled"])
        self.assertEqual(result["code"], "GITLAB_REVIEWERS_MISSING")

    def test_the_url_needs_a_scheme(self) -> None:
        result = config(**{gitlab.URL_ENV: "gitlab.example"})
        self.assertFalse(result["enabled"])
        self.assertEqual(result["code"], "GITLAB_URL_INVALID")

    def test_the_defaults_are_a_branch_prefix_and_main(self) -> None:
        result = config()
        self.assertTrue(result["enabled"])
        self.assertEqual((result["target_branch"], result["branch_prefix"]), ("main", "hlj-fix/"))
        self.assertTrue(gitlab.branch_name(result, "HLJ-1234").startswith("hlj-fix/HLJ-1234-"))

    def test_a_branch_is_never_the_target_branch(self) -> None:
        result = config(**{gitlab.BRANCH_PREFIX_ENV: "main", gitlab.TARGET_BRANCH_ENV: "main"})
        self.assertNotEqual(gitlab.branch_name(result, "HLJ-1"), "main")


class PatchTest(unittest.TestCase):
    def test_paths_outside_the_repository_are_refused(self) -> None:
        for path in ("/etc/passwd", "../outside.py", "src/../../x.py", "src//a.py", "C:/x.py", ""):
            with self.assertRaises(gitlab.PatchError) as caught:
                gitlab.safe_path(path)
            self.assertEqual(caught.exception.code, "PATCH_PATH_INVALID")

    def test_secrets_and_git_internals_are_refused(self) -> None:
        for path in (".env", "config/.env.production", "certs/server.pem", "keys/private.key", ".git/config"):
            with self.assertRaises(gitlab.PatchError) as caught:
                gitlab.safe_path(path)
            self.assertEqual(caught.exception.code, "PATCH_PATH_DENIED")

    def test_an_exact_fragment_is_replaced(self) -> None:
        self.assertEqual(
            gitlab.apply_edits(BASE_FILE, [{"old": "retry = 0", "new": "retry = 3"}], "src/pay.py"),
            "def pay():\n    retry = 3\n    return retry\n",
        )

    def test_a_fragment_that_is_not_there_changes_nothing(self) -> None:
        with self.assertRaises(gitlab.PatchError) as caught:
            gitlab.apply_edits(BASE_FILE, [{"old": "retry = 9", "new": "retry = 3"}], "src/pay.py")
        self.assertEqual(caught.exception.code, "PATCH_EDIT_NOT_FOUND")

    def test_a_fragment_that_appears_twice_is_ambiguous(self) -> None:
        with self.assertRaises(gitlab.PatchError) as caught:
            gitlab.apply_edits("a\na\n", [{"old": "a", "new": "b"}], "x.py")
        self.assertEqual(caught.exception.code, "PATCH_EDIT_AMBIGUOUS")

    def test_a_replacement_that_changes_nothing_is_refused(self) -> None:
        with self.assertRaises(gitlab.PatchError) as caught:
            gitlab.apply_edits(BASE_FILE, [{"old": "retry = 0", "new": "retry = 0"}], "src/pay.py")
        self.assertEqual(caught.exception.code, "PATCH_EDIT_NOOP")

    def test_the_patch_is_read_with_or_without_its_markers(self) -> None:
        body = json.dumps({"files": [], "mr_title": "x"}, ensure_ascii=False)
        self.assertEqual(gitlab.parse_patch(f"{gitlab.PATCH_MARKER}\n{body}\n{gitlab.PATCH_END}"), {"files": [], "mr_title": "x"})
        self.assertEqual(gitlab.parse_patch(f"这是补丁：\n{body}\n\n以上。"), {"files": [], "mr_title": "x"})
        fenced = "```json\n" + body + "\n```"
        self.assertEqual(gitlab.parse_patch(fenced), {"files": [], "mr_title": "x"})
        for bad in ("没有 JSON", "{不是 JSON"):
            with self.assertRaises(gitlab.PatchError) as caught:
                gitlab.parse_patch(bad)
            self.assertEqual(caught.exception.code, "PATCH_NOT_JSON")


class MergeRequestTest(unittest.TestCase):
    def _open(self, fake: FakeGitlab, value: dict[str, Any] | None = None, **config_overrides: str) -> dict[str, Any]:
        return gitlab.open_merge_request(
            config(**config_overrides), "HLJ-1234", value or patch(),
            context={"task_id": "HLJ-1234", "question": "订单付款失败", "report": "根因：回调重试次数为 0。"},
            transport=fake,
        )

    def test_a_reviewed_fix_becomes_a_branch_a_commit_and_a_merge_request(self) -> None:
        fake = FakeGitlab(files={"src/pay.py": BASE_FILE}, members=[{"id": 11, "username": "alice", "name": "Alice"}])
        result = self._open(fake)
        self.assertEqual(result["status"], "opened")
        self.assertEqual(result["mr_url"], "https://gitlab.example/group/project/-/merge_requests/7")
        self.assertEqual(result["reviewers"], ["alice"])
        branch = result["branch"]
        self.assertEqual(len(fake.commits), 1)
        self.assertEqual(fake.commits[0]["branch"], branch)
        self.assertEqual(fake.commits[0]["actions"], [
            {"action": "update", "file_path": "src/pay.py", "content": "def pay():\n    retry = 3\n    return retry\n"},
        ])
        self.assertEqual(len(fake.merge_requests), 1)
        merge_request = fake.merge_requests[0]
        self.assertEqual((merge_request["source_branch"], merge_request["target_branch"]), (branch, "main"))
        self.assertEqual(merge_request["reviewer_ids"], [11])
        self.assertEqual(merge_request["title"], "修复支付回调丢失")
        created = [call for call in fake.writes if call["path"].endswith("/repository/branches")]
        self.assertEqual(created[0]["payload"], {"branch": branch, "ref": "main"})
        self.assertNotIn("main", [commit["branch"] for commit in fake.commits])
        self.assertEqual({call["token"] for call in fake.calls}, {TOKEN})
        self.assertNotIn(TOKEN, json.dumps(result, ensure_ascii=False))

    def test_the_description_carries_the_task_and_the_doubts(self) -> None:
        fake = FakeGitlab(files={"src/pay.py": BASE_FILE}, members=[{"id": 11, "username": "alice"}])
        self._open(fake)
        description = fake.merge_requests[0]["description"]
        self.assertIn("HLJ-1234", description)
        self.assertIn("根因：回调重试次数为 0。", description)
        self.assertIn("请审核人逐项核对", description)
        self.assertIn("src/pay.py", description)

    def test_a_new_file_is_created_whole(self) -> None:
        fake = FakeGitlab(members=[{"id": 11, "username": "alice"}])
        value = patch(files=[{"path": "src/new.py", "action": "create", "content": "x = 1\n"}])
        result = self._open(fake, value)
        self.assertEqual(result["status"], "opened")
        self.assertEqual(fake.commits[0]["actions"], [{"action": "create", "file_path": "src/new.py", "content": "x = 1\n"}])

    def test_a_file_that_already_exists_is_not_recreated(self) -> None:
        fake = FakeGitlab(files={"src/pay.py": BASE_FILE}, members=[{"id": 11, "username": "alice"}])
        value = patch(files=[{"path": "src/pay.py", "action": "create", "content": "x = 1\n"}])
        result = self._open(fake, value)
        self.assertEqual((result["status"], result["stage"], result["code"]), ("failed", "prepare", "PATCH_FILE_EXISTS"))
        self.assertEqual(fake.writes, [])

    def test_a_patch_that_does_not_match_leaves_nothing_behind(self) -> None:
        fake = FakeGitlab(files={"src/pay.py": BASE_FILE}, members=[{"id": 11, "username": "alice"}])
        value = patch(files=[{"path": "src/pay.py", "action": "update", "edits": [{"old": "retry = 9", "new": "retry = 3"}]}])
        result = self._open(fake, value)
        self.assertEqual((result["status"], result["stage"], result["code"]), ("failed", "prepare", "PATCH_EDIT_NOT_FOUND"))
        self.assertEqual(fake.writes, [])

    def test_a_reviewer_who_is_not_a_member_leaves_nothing_behind(self) -> None:
        fake = FakeGitlab(files={"src/pay.py": BASE_FILE}, members=[{"id": 12, "username": "bob"}])
        result = self._open(fake)
        self.assertEqual((result["status"], result["stage"], result["code"]), ("failed", "prepare", "GITLAB_REVIEWER_NOT_FOUND"))
        self.assertEqual(fake.writes, [])

    def test_numeric_reviewer_ids_are_used_as_they_are(self) -> None:
        fake = FakeGitlab(files={"src/pay.py": BASE_FILE})
        result = self._open(fake, **{gitlab.REVIEWERS_ENV: "11, 12"})
        self.assertEqual(result["status"], "opened")
        self.assertEqual(fake.merge_requests[0]["reviewer_ids"], [11, 12])

    def test_a_declined_patch_never_reaches_gitlab(self) -> None:
        fake = FakeGitlab(members=[{"id": 11, "username": "alice"}])
        result = self._open(fake, {"skip": True, "reason": "证据不足，不敢改"})
        self.assertEqual((result["status"], result["code"]), ("skipped", "PATCH_DECLINED"))
        self.assertIn("证据不足", result["detail"])
        self.assertEqual(fake.calls, [])

    def test_a_merge_request_that_already_exists_is_reported(self) -> None:
        fake = FakeGitlab(files={"src/pay.py": BASE_FILE}, members=[{"id": 11, "username": "alice"}], conflict=True)
        result = self._open(fake)
        self.assertEqual(result["status"], "exists")
        self.assertEqual(result["mr_iid"], 7)

    def test_an_unauthorized_gitlab_stops_at_the_first_call(self) -> None:
        fake = FakeGitlab(status=401)
        result = self._open(fake)
        self.assertEqual((result["status"], result["stage"], result["code"]), ("failed", "prepare", "GITLAB_UNAUTHORIZED"))
        self.assertNotIn(TOKEN, json.dumps(result, ensure_ascii=False))

    def test_nothing_is_configured_so_nothing_is_called(self) -> None:
        fake = FakeGitlab()
        result = gitlab.open_merge_request(gitlab.settings({}), "HLJ-1", patch(), transport=fake)
        self.assertEqual((result["status"], result["code"]), ("skipped", "GITLAB_NOT_CONFIGURED"))
        self.assertEqual(fake.calls, [])


class WorkerStageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.work = self.root / "work"
        self.work.mkdir()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        self.args = argparse.Namespace(
            task_id="HLJ-1234", operation_id="op-1", db=str(self.root / "db.sqlite"), hermes_home=str(self.home),
        )
        self.env = {
            gitlab.URL_ENV: "https://gitlab.example",
            gitlab.TOKEN_ENV: TOKEN,
            gitlab.PROJECT_ENV: PROJECT,
            gitlab.REVIEWERS_ENV: "alice",
        }
        self.engines: list[str] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_env(self, **overrides: str) -> None:
        values = dict(self.env)
        values.update(overrides)
        self.home.joinpath(".env").write_text(
            "".join(f"{name}={value}\n" for name, value in values.items() if value), encoding="utf-8",
        )

    def _task(self, task_type: str = "debug") -> dict[str, Any]:
        return {
            "operation": "dispatch",
            "request": {"task_type": task_type, "service": "order", "environment": "prod", "question": "订单付款失败"},
        }

    def _stage(self, task: dict[str, Any] | None = None, verdict: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.worker._merge_request_stage(
            task or self._task(), self.work, self.args, self.root, self.root, self.root,
            "session-1", {"name": "primary"}, "根因：回调重试次数为 0。", verdict or {"status": "passed"},
        )

    def _engine(self, text: str) -> Any:
        def run(*args: Any, **kwargs: Any) -> tuple[str, str]:
            self.engines.append(str(kwargs.get("prompt_override") or ""))
            return text, "session-2"
        return run

    def test_the_configuration_comes_from_the_env_file(self) -> None:
        self._write_env()
        settings = self.worker._gitlab_settings(self.args)
        self.assertTrue(settings["enabled"])
        self.assertEqual(settings["reviewers"], ["alice"])

    def test_a_consultation_never_opens_a_merge_request(self) -> None:
        self._write_env()
        self.worker._run_codex = self._engine("{}")
        result = self._stage(self._task("consultation"))
        self.assertEqual((result["status"], result["code"]), ("skipped", "NOT_A_BUGFIX"))
        self.assertEqual(self.engines, [])

    def test_a_rejected_review_never_opens_a_merge_request(self) -> None:
        self._write_env()
        self.worker._run_codex = self._engine("{}")
        result = self._stage(verdict={"status": "rejected"})
        self.assertEqual((result["status"], result["code"]), ("skipped", "REVIEW_NOT_PASSED"))
        self.assertEqual(self.engines, [])

    def test_without_a_gitlab_url_the_model_is_not_asked_for_a_patch(self) -> None:
        self._write_env(**{gitlab.URL_ENV: ""})
        self.worker._run_codex = self._engine("{}")
        result = self._stage()
        self.assertEqual((result["status"], result["code"]), ("skipped", "GITLAB_NOT_CONFIGURED"))
        self.assertEqual(self.engines, [])

    def test_a_patch_the_model_declines_stops_before_gitlab(self) -> None:
        self._write_env()
        declined = gitlab.PATCH_MARKER + "\n" + json.dumps({"skip": True, "reason": "证据不足"}, ensure_ascii=False) + "\n" + gitlab.PATCH_END
        self.worker._run_codex = self._engine(declined)
        result = self._stage()
        self.assertEqual((result["status"], result["code"]), ("skipped", "PATCH_DECLINED"))
        self.assertIn("证据不足", result["detail"])
        stored = json.loads(self.work.joinpath("merge-request.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["code"], "PATCH_DECLINED")

    def test_a_broken_patch_never_reaches_gitlab(self) -> None:
        self._write_env()
        self.worker._run_codex = self._engine("我改好了，但没有按格式输出。")
        result = self._stage()
        self.assertEqual((result["status"], result["stage"], result["code"]), ("failed", "patch", "PATCH_NOT_JSON"))

    def test_a_failing_engine_does_not_fail_the_task(self) -> None:
        self._write_env()

        def boom(*args: Any, **kwargs: Any) -> tuple[str, str]:
            raise self.worker.WorkerError("ZCODE_TIMEOUT", "超时")

        self.worker._run_codex = boom
        result = self._stage()
        self.assertEqual((result["status"], result["stage"], result["code"]), ("failed", "patch", "ZCODE_TIMEOUT"))

    def test_a_reviewed_fix_is_handed_to_gitlab_with_its_reviewers(self) -> None:
        self._write_env()
        text = gitlab.PATCH_MARKER + "\n" + json.dumps(patch(), ensure_ascii=False) + "\n" + gitlab.PATCH_END
        self.worker._run_codex = self._engine(text)
        seen: dict[str, Any] = {}
        original = self.worker.gitlab_mr.open_merge_request

        def fake_open(config: dict[str, Any], task_id: str, value: dict[str, Any], context: dict[str, Any] | None = None, transport: Any = None) -> dict[str, Any]:
            seen.update(config=config, task_id=task_id, patch=value, context=context or {})
            return {
                "status": "opened", "branch": "hlj-fix/HLJ-1234-abcd1234", "target_branch": "main",
                "mr_url": "https://gitlab.example/group/project/-/merge_requests/7",
                "reviewers": ["alice"], "files": ["src/pay.py"],
            }

        self.worker.gitlab_mr.open_merge_request = fake_open
        try:
            result = self._stage()
        finally:
            self.worker.gitlab_mr.open_merge_request = original
        self.assertEqual(result["status"], "opened")
        self.assertEqual(seen["task_id"], "HLJ-1234")
        self.assertEqual(seen["config"]["reviewers"], ["alice"])
        self.assertEqual(seen["patch"]["files"][0]["path"], "src/pay.py")
        self.assertIn("根因", seen["context"]["report"])
        prompt = self.engines[0]
        self.assertIn("只允许 update", prompt)
        self.assertIn("不允许删除或重命名", prompt)
        self.assertIn("main", prompt)
        stored = json.loads(self.work.joinpath("patch-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["files"], [{"path": "src/pay.py", "action": "update", "edits": 1}])
        self.assertNotIn("retry = 3", json.dumps(stored, ensure_ascii=False))
        note = self.worker._merge_request_note(result)
        self.assertIn("https://gitlab.example/group/project/-/merge_requests/7", note)
        self.assertIn("alice", note)

    def test_the_note_stays_quiet_when_gitlab_is_not_configured(self) -> None:
        self.assertEqual(self.worker._merge_request_note({"status": "skipped", "code": "GITLAB_NOT_CONFIGURED"}), "")
        self.assertEqual(self.worker._merge_request_note({"status": "skipped", "code": "NOT_A_BUGFIX"}), "")
        self.assertIn("PATCH_DECLINED", self.worker._merge_request_note({"status": "skipped", "code": "PATCH_DECLINED", "detail": "证据不足"}))
        self.assertIn("GITLAB_CONFLICT", self.worker._merge_request_note({"status": "failed", "stage": "merge_request", "code": "GITLAB_CONFLICT", "detail": "冲突"}))


if __name__ == "__main__":
    unittest.main()
