#!/usr/bin/env python3
"""The launcher starts a Worker with no chat framework: one task, one supervised process."""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import sys
import tempfile
import time
import types
import unittest
from contextlib import suppress
from pathlib import Path
from typing import Any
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

# A Worker that behaves like the real one as far as the task record goes, and
# does nothing else: it claims, reports progress, and finishes. STUB_MODE makes
# it crash once or hang, the two things the supervisor exists for.
STUB_WORKER = r'''import json, os, sys, time
from pathlib import Path

def arg(name):
    return sys.argv[sys.argv.index(name) + 1]

sys.path.insert(0, arg("--plugin-dir"))
import store

db, task_id, op = arg("--db"), arg("--task-id"), arg("--operation-id")
worker_home = Path(arg("--worker-home"))
task = store.claim_task(db, task_id, op)
if task is None:
    raise SystemExit(1)
workdir = Path(arg("--work-root")) / task_id
workdir.mkdir(parents=True, exist_ok=True)
(workdir / "argv.json").write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
store.update_progress(db, task_id, op, "preparing", "桩 Worker 已启动")
mode = os.environ.get("STUB_MODE", "")
if mode == "crash-once" and not (worker_home / "crashed.once").exists():
    (worker_home / "crashed.once").write_text("1", encoding="utf-8")
    raise SystemExit(3)
if mode == "hang":
    time.sleep(120)
store.update_progress(db, task_id, op, "validating", "桩 Worker 校验")
store.complete_task(db, task_id, op, "===FEEDBACK===\n桩结论\n===REPORT===\n桩报告", "桩结论", "stub-session")
'''


class Sandbox:
    """A home directory with a stub Worker in place of the real one."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="hlj-launcher-")
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        (self.home / "hlj-team" / "repos").mkdir(parents=True)
        self.stub = Path(self._tmp.name) / "stub_worker.py"
        self.stub.write_text(STUB_WORKER, encoding="utf-8")

    def config(self) -> dict[str, Any]:
        return launcher.worker_config(
            self.home,
            environ={**os.environ, "HLJ_WORKER_SCRIPT": str(self.stub), "HLJ_REPO_ROOT": str(self.home / "hlj-team" / "repos"), "HLJ_RESTART_DELAY": "0.2"},
        )

    def close(self) -> None:
        # A test that leaves a task hanging must not leave its processes behind.
        logs = self.home / "hlj-team" / "logs"
        for pid_file in sorted(logs.glob("*.pid")) if logs.is_dir() else []:
            pid = launcher._supervisor_pid(self.config(), pid_file.stem)
            if pid and launcher.alive(pid):
                with suppress(OSError):
                    os.killpg(pid, signal.SIGKILL)
        time.sleep(0.2)
        self._tmp.cleanup()


class CommandTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = Sandbox()
        self.addCleanup(self.sandbox.close)
        self.config = self.sandbox.config()

    def value(self, argv: list[str], flag: str) -> str:
        return argv[argv.index(flag) + 1]

    def test_the_command_names_the_task_and_points_at_this_repository(self) -> None:
        argv = launcher.worker_command(self.config, "HLJ-1", "op-1")
        self.assertEqual(argv[:3], [sys.executable, str(self.sandbox.stub), "--task-id"])
        self.assertEqual(self.value(argv, "--task-id"), "HLJ-1")
        self.assertEqual(self.value(argv, "--operation-id"), "op-1")
        self.assertEqual(self.value(argv, "--plugin-dir"), str(ROOT / "plugins" / "hlj-team"))
        self.assertEqual(self.value(argv, "--repository-root"), str((self.sandbox.home / "hlj-team" / "repos").resolve()))

    def test_a_task_without_a_recipient_group_is_never_told_where_to_publish(self) -> None:
        argv = launcher.worker_command(self.config, "HLJ-1", "op-1")
        for flag in ("--deep-report-target", "--feedback-group-id", "--full-answer-user-id"):
            self.assertNotIn(flag, argv)

    def test_the_limits_are_clamped_before_the_worker_sees_them(self) -> None:
        self.config["timeout"] = 999999
        self.config["triage_timeout"] = 1
        self.config["supervisor_max_rounds"] = 9
        argv = launcher.worker_command(self.config, "HLJ-1", "op-1")
        self.assertEqual(self.value(argv, "--timeout"), "7200")
        self.assertEqual(self.value(argv, "--triage-timeout"), "10")
        self.assertEqual(self.value(argv, "--supervisor-max-rounds"), "2")

    def test_only_provider_credentials_are_passed_to_the_engine(self) -> None:
        names = launcher.validated_auth_env(["GLM_API_KEY", "DEEPSEEK_API_KEY", "PATH", "HOME", "SOME_OTHER_KEY", "AWS_SECRET_KEY", "bad name", "GLM_API_KEY"])
        self.assertEqual(names, ["DEEPSEEK_API_KEY", "GLM_API_KEY"])
        argv = launcher.worker_command(self.config, "HLJ-1", "op-1")
        self.assertEqual([arg for arg in argv if arg in ("--auth-env",)], ["--auth-env"] * 4)


class ConfigTest(unittest.TestCase):
    def test_values_come_from_the_env_file_and_the_manifest(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-config-") as tmp:
            home = Path(tmp)
            (home / "hlj-team").mkdir()
            (home / ".env").write_text("HLJ_WORKER_MODEL=glm-x\nHLJ_WORKER_MODEL=glm-y\nexport HLJ_TRIAGE_MODE=off\n", encoding="utf-8")
            (home / "hlj-team" / "install-manifest.json").write_text(json.dumps({"detected": {"HLJ_ZCODE_BIN": "/bin/zcode", "HLJ_REPO_ROOT": "/srv/repos"}}), encoding="utf-8")
            config = launcher.worker_config(home, environ={})
            # The first definition wins, as in the Worker.
            self.assertEqual(config["model"], "glm-x")
            self.assertEqual(config["triage_mode"], "off")
            self.assertEqual(config["zcode_bin"], "/bin/zcode")
            self.assertEqual(str(config["repository_root"]), "/srv/repos")
            self.assertEqual(config["db"], (home / "hlj-team" / "tasks.sqlite3").resolve())

    def test_the_process_environment_wins_over_the_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-config-") as tmp:
            home = Path(tmp)
            (home / ".env").write_text("HLJ_WORKER_MODEL=glm-x\n", encoding="utf-8")
            self.assertEqual(launcher.worker_config(home, environ={"HLJ_WORKER_MODEL": "glm-z"})["model"], "glm-z")

    def test_a_home_with_nothing_configured_gets_the_documented_defaults(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-config-") as tmp:
            config = launcher.worker_config(Path(tmp), environ={})
            self.assertEqual(config["model"], "glm-5.3")
            self.assertEqual(config["supervisor_max_rounds"], 0)
            self.assertEqual(config["escalation_threshold"], 0.7)
            self.assertEqual(config["triage_mode"], "auto")
            self.assertEqual(config["publish_mode"], "off")
            self.assertEqual(sorted(config["triage_providers"]), ["anthropic", "dashscope", "deepseek", "google", "minimax", "moonshot", "openai", "xai", "zhipu"])
            # Each stands for an address that takes the same request, and the name of the variable that holds its key.
            self.assertEqual(
                config["triage_providers"]["anthropic"], {"base_url": "https://api.anthropic.com/v1", "auth_env": "ANTHROPIC_API_KEY"},
            )
            self.assertTrue(all(spec["base_url"].startswith("https://") and spec["auth_env"].endswith("_API_KEY") for spec in config["triage_providers"].values()))


class RequestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = Sandbox()
        self.addCleanup(self.sandbox.close)
        self.config = self.sandbox.config()

    def rejected(self, request: dict[str, Any]) -> str:
        value, error = launcher.validate_request(self.config, request)
        self.assertIsNone(value)
        self.assertTrue(error)
        return error or ""

    def test_a_question_is_required_and_bounded(self) -> None:
        self.rejected({"question": "  "})
        self.rejected({"question": "x" * 2001})
        self.rejected({"question": "订单付款失败\x00"})

    def test_the_parameters_are_checked_before_a_task_exists(self) -> None:
        for request in ({"task_type": "other"}, {"environment": "qa"}, {"service": "   "}, {"service": "s" * 201}, {"minutes": 0}, {"minutes": 10081}, {"limit": 51}, {"minutes": "soon"}, {"trace_id": "t" * 513}, {"keyword": "k" * 501}):
            with self.subTest(request=request):
                self.rejected({"question": "订单付款失败", **request})

    def test_the_type_is_not_guessed_from_the_words(self) -> None:
        base = {"question": "订单付款失败"}
        self.assertEqual(launcher.validate_request(self.config, base)[0]["task_type"], "debug")
        self.assertEqual(launcher.validate_request(self.config, {**base, "task_type": "auto"})[0]["task_type"], "debug")
        self.assertEqual(launcher.validate_request(self.config, {**base, "task_type": "consultation"})[0]["task_type"], "consultation")
        self.assertEqual(launcher.validate_request(self.config, {"question": "[咨询] 怎么改成已推荐"})[0]["task_type"], "consultation")
        self.assertEqual(launcher.validate_request(self.config, {"question": "[需求] 希望加个导出", "task_type": "consultation"})[0]["task_type"], "requirement")

    def test_a_stored_request_says_when_and_by_whom_it_was_asked(self) -> None:
        with mock.patch.dict(os.environ, {"HLJ_REPORTER_NAME": "面板"}):
            value, error = launcher.validate_request(self.config, {"question": "订单付款失败", "reported_by": "顾问小王"})
            self.assertIsNone(error)
            self.assertEqual(value["reported_by"], "顾问小王")
            self.assertRegex(value["reported_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
            self.assertEqual(launcher.validate_request(self.config, {"question": "订单付款失败"})[0]["reported_by"], "面板")

    def test_only_images_from_the_upload_directory_travel_with_the_task(self) -> None:
        upload = self.config["data_dir"] / "attachments" / "a1"
        upload.mkdir(parents=True)
        inside = upload / "shot.png"
        inside.write_bytes(b"P")
        outside = self.sandbox.home / "secret.png"
        outside.write_bytes(b"P")
        too_big = upload / "big.png"
        with mock.patch.object(launcher, "MAX_IMAGE_BYTES", 2):
            value, _ = launcher.validate_request(self.config, {"question": "看图", "image_paths": [str(inside), str(outside), str(upload / "missing.png"), str(too_big), "notes.txt"]})
            self.assertEqual(value["image_paths"], [str(inside)])
        self.assertNotIn("image_paths", launcher.validate_request(self.config, {"question": "看图", "image_paths": "not-a-list"})[0])

    def test_an_invalid_request_creates_no_task(self) -> None:
        self.assertFalse(launcher.dispatch(self.config, {"question": ""})["ok"])
        self.assertFalse(self.config["db"].exists())


class RunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = Sandbox()
        self.addCleanup(self.sandbox.close)
        self.config = self.sandbox.config()

    def wait(self, task_id: str, *statuses: str, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            task = store.get_task(self.config["db"], task_id) or {}
            if task.get("status") in statuses:
                return task
            time.sleep(0.05)
        self.fail(f"task {task_id} never reached {statuses}: {store.get_task(self.config['db'], task_id)}")

    def test_a_question_becomes_a_task_that_runs_and_finishes(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": ""}):
            created = launcher.dispatch(self.config, {"question": "订单 C3301 付款失败", "service": "order", "environment": "prod", "keyword": "pay failed"})
        self.assertTrue(created["ok"], created)
        task_id = created["task_id"]
        done = self.wait(task_id, "succeeded", "failed")
        self.assertEqual(done["status"], "succeeded")
        self.assertEqual(done["result_summary"], "桩结论")
        self.assertEqual(done["platform"], "panel")
        self.assertEqual(done["request"]["service"], "order")
        # claim_task sets "starting" in the row; only what the Worker reports goes into the history.
        self.assertEqual([entry["stage"] for entry in done["progress_history"]], ["preparing", "validating"])

    def test_the_worker_was_started_with_the_launchers_command_and_no_recipient(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": ""}):
            task_id = launcher.dispatch(self.config, {"question": "订单付款失败"})["task_id"]
        self.wait(task_id, "succeeded")
        argv = json.loads((self.config["work_root"] / task_id / "argv.json").read_text(encoding="utf-8"))
        self.assertEqual(argv[argv.index("--task-id") + 1], task_id)
        self.assertEqual(argv[argv.index("--db") + 1], str(self.config["db"]))
        for flag in ("--deep-report-target", "--feedback-group-id"):
            self.assertNotIn(flag, argv)
        log = self.config["data_dir"] / "logs" / f"{task_id}.log"
        self.assertTrue(log.is_file())
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        # The supervisor leaves a moment after its Worker has recorded the result; on a busy
        # machine that moment can outlast the wait for the task's status.
        deadline = time.time() + 20.0
        while launcher.supervisor_alive(self.config, task_id) and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(launcher.supervisor_alive(self.config, task_id))

    def test_a_vanished_worker_is_restarted_and_the_restart_is_counted(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": "crash-once"}):
            task_id = launcher.dispatch(self.config, {"question": "订单付款失败"})["task_id"]
        done = self.wait(task_id, "succeeded", "failed")
        self.assertEqual(done["status"], "succeeded")
        self.assertEqual(done["worker_restart_count"], 1)
        # A requeue rewrites the row rather than appending to the history: the second run shows as a second "preparing".
        self.assertEqual([entry["stage"] for entry in done["progress_history"]], ["preparing", "preparing", "validating"])

    def test_a_follow_up_runs_again_in_the_same_task(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": ""}):
            task_id = launcher.dispatch(self.config, {"question": "订单付款失败"})["task_id"]
            self.wait(task_id, "succeeded")
            again = launcher.queue_followup(self.config, task_id, "那这个订单后来成功了吗")
        self.assertTrue(again["ok"], again)
        done = self.wait(task_id, "succeeded", "failed")
        self.assertEqual(done["operation"], "followup")
        self.assertEqual(done["followup_prompt"], "那这个订单后来成功了吗")
        self.assertEqual(done["codex_session_id"], "stub-session")

    def test_a_follow_up_needs_a_finished_task_and_a_question(self) -> None:
        self.assertFalse(launcher.queue_followup(self.config, "HLJ-none", "问题")["ok"])
        with mock.patch.dict(os.environ, {"STUB_MODE": ""}):
            task_id = launcher.dispatch(self.config, {"question": "订单付款失败"})["task_id"]
            self.wait(task_id, "succeeded")
        self.assertFalse(launcher.queue_followup(self.config, task_id, "")["ok"])
        self.assertFalse(launcher.queue_followup(self.config, task_id, "问" * 2001)["ok"])
        store.set_codex_session(self.config["db"], task_id, store.get_task(self.config["db"], task_id)["operation_id"], "")
        self.assertFalse(launcher.queue_followup(self.config, task_id, "没有会话还能追问吗")["ok"])

    def test_a_running_task_can_be_stopped_and_not_restarted_while_it_runs(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": "hang"}):
            task_id = launcher.dispatch(self.config, {"question": "订单付款失败"})["task_id"]
        running = self.wait(task_id, "running")
        self.assertTrue(launcher.alive(running["worker_pid"]))
        self.assertTrue(launcher.supervisor_alive(self.config, task_id))
        refused = launcher.restart(self.config, task_id)
        self.assertFalse(refused["ok"])
        stopped = launcher.stop(self.config, task_id)
        self.assertTrue(stopped["ok"], stopped)
        done = self.wait(task_id, "failed")
        self.assertEqual(done["failure_code"], "CANCELLED")
        self.assertFalse(launcher.alive(running["worker_pid"]))
        self.assertFalse(launcher.supervisor_alive(self.config, task_id))

    def test_a_task_whose_process_is_gone_can_be_started_again(self) -> None:
        with mock.patch.dict(os.environ, {"STUB_MODE": "hang"}):
            task_id = launcher.dispatch(self.config, {"question": "订单付款失败"})["task_id"]
        running = self.wait(task_id, "running")
        pid = launcher._supervisor_pid(self.config, task_id)
        os.killpg(pid, 9)
        for _ in range(100):
            if not launcher.alive(pid) and not launcher.alive(running["worker_pid"]):
                break
            time.sleep(0.05)
        with mock.patch.dict(os.environ, {"STUB_MODE": ""}):
            again = launcher.restart(self.config, task_id)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self.wait(task_id, "succeeded")["worker_restart_count"], 1)


class ReadinessTest(unittest.TestCase):
    def files(self, home: Path) -> dict[str, Any]:
        (home / "hlj-team" / "repos" / "hplus").mkdir(parents=True)
        for name in ("zcode.cjs", "node", "codex"):
            path = home / "bin" / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("#!/bin/sh\n", encoding="utf-8")
        (home / "hlj-team" / "codex-home").mkdir(parents=True)
        (home / "hlj-team" / "codex-home" / "config.toml").write_text('model = "x"\n', encoding="utf-8")
        data = home / "hlj-team" / "zcode-data"
        data.mkdir(parents=True)
        (data / "provider_config.json").write_text("{}", encoding="utf-8")
        return launcher.worker_config(
            home,
            environ={
                "HLJ_ZCODE_BIN": str(home / "bin" / "zcode.cjs"),
                "HLJ_ZCODE_NODE_BIN": str(home / "bin" / "node"),
                "HLJ_CODEX_BIN": str(home / "bin" / "codex"),
                "HLJ_REPO_ROOT": str(home / "hlj-team" / "repos"),
                launcher.SLS_KEY_ENV: "present",
            },
        )

    def test_a_configured_zcode_is_the_engine_and_nothing_is_missing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-ready-") as tmp:
            config = self.files(Path(tmp))
            # The key is asked of the process, not of the config: say it is there, whatever this machine holds.
            with mock.patch.dict(os.environ, {launcher.SLS_KEY_ENV: "present"}):
                state = launcher.readiness(config)
        self.assertEqual(state, {"engine": "zcode", "ready": True, "problems": [], "warnings": []})

    def test_without_a_model_configuration_zcode_is_skipped_for_codex(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-ready-") as tmp:
            config = self.files(Path(tmp))
            (config["zcode_data_dir"] / "provider_config.json").unlink()
            # A desktop ZCode may point at a built-in provider file; that must not stand in for one here.
            with mock.patch.dict(os.environ, {"ZCODE_BUILTIN_PROVIDER_CONFIG_FILE": ""}):
                state = launcher.readiness(config)
        self.assertEqual(state["engine"], "codex")
        self.assertTrue(state["ready"])

    def test_no_engine_at_all_is_not_ready_and_says_what_to_do(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-ready-") as tmp:
            config = self.files(Path(tmp))
            config.update(zcode_bin="", zcode_node_bin="", codex_bin="")
            with mock.patch.dict(os.environ, {"ZCODE_BUILTIN_PROVIDER_CONFIG_FILE": ""}):
                state = launcher.readiness(config)
        self.assertEqual(state["engine"], "none")
        self.assertFalse(state["ready"])
        self.assertIn("也没有可用的 Codex：跑 ./install.sh 后再试", state["problems"])

    def test_no_code_snapshot_and_no_query_key_are_warnings_not_blockers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-ready-") as tmp:
            config = self.files(Path(tmp))
            config["repository_root"] = Path(tmp) / "nowhere"
            with mock.patch.dict(os.environ, {launcher.SLS_KEY_ENV: ""}), mock.patch.object(launcher, "_has_log_query_key", return_value=False):
                state = launcher.readiness(config)
        self.assertTrue(state["ready"])
        self.assertEqual(len(state["warnings"]), 2)

    def test_an_empty_snapshot_directory_is_no_snapshot(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-snapshots-") as tmp:
            empty = Path(tmp) / "repos"
            empty.mkdir()
            self.assertFalse(launcher.has_code_snapshots(empty))
            (empty / "README.md").write_text("an index is not code", encoding="utf-8")
            self.assertFalse(launcher.has_code_snapshots(empty))
            (empty / "crm" / "hplus").mkdir(parents=True)
            self.assertTrue(launcher.has_code_snapshots(empty))
            self.assertFalse(launcher.has_code_snapshots(Path(tmp) / "nowhere"))
            self.assertFalse(launcher.has_code_snapshots(""))


if __name__ == "__main__":
    unittest.main()
