#!/usr/bin/env python3
"""The hot paths of a task run: what they must still do, and what they must stop repeating."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(relative: str) -> types.ModuleType:
    """Import a script from this repository under a throwaway module name."""
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_hot_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def load_package() -> types.ModuleType:
    """The Router plugin the way Hermes loads it: as a package, so its relative imports work."""
    name = "hlj_team_hot_under_test"
    if name not in sys.modules:
        location = ROOT / "plugins" / "hlj-team"
        spec = importlib.util.spec_from_file_location(
            name, location / "__init__.py", submodule_search_locations=[str(location)],
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        assert spec.loader is not None
        spec.loader.exec_module(module)
    return sys.modules[name]


class WebhookChunksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.worker = load("plugins/hlj-team/bin/worker.py")

    @staticmethod
    def _reference(text: str, max_bytes: int) -> list[str]:
        """The original split, kept here as the contract the faster one has to meet."""
        chunks: list[str] = []
        current = ""
        for paragraph in text.split("\n"):
            candidate = paragraph if not current else f"{current}\n{paragraph}"
            if current and len(candidate.encode("utf-8")) > max_bytes:
                chunks.append(current)
                current = paragraph
            else:
                current = candidate
        if current:
            chunks.append(current)
        return chunks or [""]

    def test_the_split_is_unchanged_for_a_long_report(self) -> None:
        text = "\n".join(f"第 {n} 行：订单 C3301218{n} 付款失败，正在排查。" for n in range(400))
        self.assertEqual(self.worker._webhook_chunks(text, 3500), self._reference(text, 3500))

    def test_the_split_is_unchanged_when_every_line_fits_the_budget(self) -> None:
        text = "\n".join(f"第 {n} 行 排查中" for n in range(400))
        for limit in (60, 500, 3500):
            self.assertEqual(self.worker._webhook_chunks(text, limit), self._reference(text, limit))

    def test_every_chunk_stays_under_the_budget_and_nothing_is_lost(self) -> None:
        text = "\n".join("证据" * 50 for _ in range(50))
        chunks = self.worker._webhook_chunks(text, 200)
        self.assertTrue(all(len(chunk.encode("utf-8")) <= 200 for chunk in chunks), [len(c.encode()) for c in chunks])
        self.assertEqual("".join(chunks).replace("\n", ""), text.replace("\n", ""))

    def test_a_line_longer_than_the_budget_is_broken_across_messages(self) -> None:
        line = "证据" * 4000
        chunks = self.worker._webhook_chunks(line, 500)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk.encode("utf-8")) <= 500 for chunk in chunks))
        self.assertEqual("".join(chunks), line)

    def test_an_empty_message_is_still_one_chunk(self) -> None:
        self.assertEqual(self.worker._webhook_chunks(""), [""])


class DotenvCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        self.env = self.home / ".env"
        self.env.write_text('A="first"\nA=second\nB=two\n', encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_values_come_from_the_file_and_the_first_definition_wins(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("A", None)
            os.environ.pop("B", None)
            self.assertEqual(self.worker._dotenv_value(str(self.home), "A"), "first")
            self.assertEqual(self.worker._dotenv_value(str(self.home), "B"), "two")
            self.assertEqual(self.worker._dotenv_value(str(self.home), "MISSING"), "")

    def test_an_edited_file_is_read_again(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("A", None)
            self.assertEqual(self.worker._dotenv_value(str(self.home), "A"), "first")
            self.env.write_text('A="changed-value"\n', encoding="utf-8")
            self.assertEqual(self.worker._dotenv_value(str(self.home), "A"), "changed-value")

    def test_the_process_environment_wins(self) -> None:
        with mock.patch.dict(os.environ, {"A": "from-env"}):
            self.assertEqual(self.worker._dotenv_value(str(self.home), "A"), "from-env")

    def test_a_home_without_an_env_file_is_empty(self) -> None:
        self.assertEqual(self.worker._dotenv_value(str(self.home / "nowhere"), "A"), "")


class ProviderFailureTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        self.events = self.root / "events.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _state(self, lines: list[str]) -> dict[str, Any]:
        state: dict[str, Any] = {"offset": 0, "marks": []}
        for line in lines:
            state["offset"] += len(line.encode("utf-8"))
            self.worker._provider_marks(line, state["offset"], state)
        return state

    def test_two_bad_gateways_fail_the_run_when_the_tail_is_read(self) -> None:
        self.events.write_text('{"a":"502 bad gateway"}\n{"b":"502 bad gateway"}\n', encoding="utf-8")
        failure = self.worker._provider_failure(self.events)
        assert failure is not None
        self.assertEqual(failure.code, "PROVIDER_UPSTREAM_UNAVAILABLE")

    def test_the_collected_marks_give_the_same_verdict(self) -> None:
        lines = ['{"a":"502 bad gateway"}\n', '{"b":"502 bad gateway"}\n']
        self.events.write_text("".join(lines), encoding="utf-8")
        failure = self.worker._provider_failure(self.events, self._state(lines))
        assert failure is not None
        self.assertEqual(failure.code, "PROVIDER_UPSTREAM_UNAVAILABLE")
        self.assertEqual(failure.code, self.worker._provider_failure(self.events).code)

    def test_one_of_each_kind_is_still_not_a_failure(self) -> None:
        lines = ['{"a":"502 bad gateway"}\n', '{"b":"unexpected status 502"}\n']
        self.events.write_text("".join(lines), encoding="utf-8")
        self.assertIsNone(self.worker._provider_failure(self.events, self._state(lines)))
        self.assertIsNone(self.worker._provider_failure(self.events))

    def test_one_occurrence_is_not_a_failure(self) -> None:
        lines = ['{"a":"502 bad gateway"}\n']
        self.events.write_text("".join(lines), encoding="utf-8")
        self.assertIsNone(self.worker._provider_failure(self.events, self._state(lines)))

    def test_three_empty_streams_fail_the_run(self) -> None:
        lines = ['{"a":"empty stream"}\n'] * 3
        self.events.write_text("".join(lines), encoding="utf-8")
        failure = self.worker._provider_failure(self.events, self._state(lines))
        assert failure is not None
        self.assertEqual(failure.code, "PROVIDER_EMPTY_STREAM")

    def test_marks_older_than_the_window_are_ignored(self) -> None:
        lines = ['{"a":"502 bad gateway"}\n', '{"b":"502 bad gateway"}\n', '{"pad":"' + "x" * 70000 + '"}\n']
        self.events.write_text("".join(lines), encoding="utf-8")
        state = self._state(lines)
        self.assertIsNone(self.worker._provider_failure(self.events, state))
        self.assertIsNone(self.worker._provider_failure(self.events))


class ZcodeEventStreamTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        self.events = self.root / "events.jsonl"
        self.progress: list[tuple[str, str]] = []
        self.worker._progress = lambda _args, stage, message: self.progress.append((stage, message))
        self.args = argparse.Namespace()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _state(self) -> dict[str, Any]:
        return {"offset": 0, "session_id": "", "response": "", "marks": []}

    def test_one_pass_collects_the_session_the_result_and_the_progress(self) -> None:
        self.events.write_text(
            '{"type":"session.started","sessionId":"s-1"}\n'
            '{"type":"model.streaming","payload":{"kind":"text_start"}}\n'
            '{"type":"result","response":"最终报告"}\n',
            encoding="utf-8",
        )
        state = self._state()
        self.worker._consume_zcode_events(self.events, self.args, state, final=True)
        self.assertEqual(state["session_id"], "s-1")
        self.assertEqual(state["response"], "最终报告")
        self.assertIn(("zcode_response", "ZCode 正在整理可交付结果"), self.progress)

    def test_a_turn_completed_event_carries_the_response_too(self) -> None:
        self.events.write_text(
            '{"type":"turn.completed","payload":{"sessionId":"s-2","response":"本轮结论"}}\n',
            encoding="utf-8",
        )
        state = self._state()
        self.worker._consume_zcode_events(self.events, self.args, state, final=True)
        self.assertEqual(state["session_id"], "s-2")
        self.assertEqual(state["response"], "本轮结论")

    def test_a_half_written_line_is_left_for_the_next_pass(self) -> None:
        line = '{"type":"result","response":"最终报告"}'
        self.events.write_text(line[:20], encoding="utf-8")
        state = self._state()
        self.worker._consume_zcode_events(self.events, self.args, state)
        self.assertEqual(state["offset"], 0)
        self.assertEqual(state["response"], "")
        with self.events.open("a", encoding="utf-8") as handle:
            handle.write(line[20:] + "\n")
        self.worker._consume_zcode_events(self.events, self.args, state)
        self.assertEqual(state["response"], "最终报告")

    def test_an_unterminated_last_line_is_read_when_the_run_is_over(self) -> None:
        self.events.write_text('{"type":"result","response":"没有换行的结果"}', encoding="utf-8")
        state = self._state()
        self.worker._consume_zcode_events(self.events, self.args, state, final=True)
        self.assertEqual(state["response"], "没有换行的结果")

    def test_a_missing_stream_is_not_an_error(self) -> None:
        state = self._state()
        self.worker._consume_zcode_events(self.root / "missing.jsonl", self.args, state, final=True)
        self.assertEqual(state["offset"], 0)


class ProgressTest(unittest.TestCase):
    def setUp(self) -> None:
        self.worker = load("plugins/hlj-team/bin/worker.py")
        self.calls: list[tuple[str, ...]] = []
        self.args = argparse.Namespace(db="db", task_id="T1", operation_id="op")

    def test_a_repeated_event_is_written_once(self) -> None:
        with mock.patch.object(self.worker.store, "update_progress", lambda *args: self.calls.append(args)):
            for _ in range(20):
                self.worker._progress(self.args, "zcode_tool", "ZCode 正在执行工具：rg")
            self.worker._progress(self.args, "zcode_result", "ZCode 已生成结果，进入后台校验")
            self.worker._progress(self.args, "zcode_result", "ZCode 已生成结果，进入后台校验")
        self.assertEqual([call[3] for call in self.calls], ["zcode_tool", "zcode_result"])

    def test_every_stage_change_is_still_written(self) -> None:
        with mock.patch.object(self.worker.store, "update_progress", lambda *args: self.calls.append(args)):
            for stage in ("starting", "preparing", "sls_query", "sls_ready", "reviewing", "validated"):
                self.worker._progress(self.args, stage, stage)
        self.assertEqual([call[3] for call in self.calls], ["starting", "preparing", "sls_query", "sls_ready", "reviewing", "validated"])

    def test_a_failing_store_does_not_stop_the_run(self) -> None:
        def boom(*_args: Any) -> None:
            raise RuntimeError("database is locked")

        with mock.patch.object(self.worker.store, "update_progress", boom):
            self.worker._progress(self.args, "starting", "Worker 已启动")


class EvidenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name).resolve()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        (self.work / "request.json").write_text('{"question":"订单 C33012184nODXv2 付款失败"}', encoding="utf-8")
        (self.work / "sls-query-result.json").write_text(
            '{"lines":["traceId 4bf92f3577b34da6a3ce929d0e0e4736 支付回调超时"]}', encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_both_checks_share_one_read_of_each_evidence_file(self) -> None:
        reads: list[str] = []
        real = Path.read_text

        def counting(path: Path, *args: Any, **kwargs: Any) -> str:
            reads.append(path.name)
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", counting):
            corpus = self.worker._evidence_corpus(self.work)
            material = self.worker._review_material(self.work)
        self.assertEqual(sorted(reads), ["request.json", "sls-query-result.json"])
        self.assertIn("C33012184nODXv2", corpus)
        self.assertIn("### request.json", material)
        self.assertIn("4bf92f3577b34da6a3ce929d0e0e4736", material)

    def test_a_file_that_changed_is_read_again(self) -> None:
        self.assertIn("C33012184nODXv2", self.worker._evidence_corpus(self.work))
        (self.work / "request.json").write_text('{"question":"订单 C99887766aBcDeF 退款失败"}', encoding="utf-8")
        corpus = self.worker._evidence_corpus(self.work)
        self.assertIn("C99887766aBcDeF", corpus)
        self.assertNotIn("C33012184nODXv2", corpus)

    def test_an_identifier_nothing_supports_is_still_caught(self) -> None:
        corpus = self.worker._evidence_corpus(self.work)
        self.assertEqual(self.worker._unsupported_identifiers(corpus, "订单 C33012184nODXv2 付款失败"), [])
        problems = self.worker._unsupported_identifiers(corpus, "订单 C11112222xYzZwV 付款失败")
        self.assertTrue(problems and problems[0].startswith("UNSUPPORTED_IDENTIFIER"), problems)


class SkillInstallTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        self.source = self.root / "src" / "sls-log-query"
        (self.source / "scripts").mkdir(parents=True)
        (self.source / "SKILL.md").write_text("# skill\n", encoding="utf-8")
        (self.source / "scripts" / "query.py").write_text("print('query')\n", encoding="utf-8")
        self.destination = self.root / "work" / "skills" / "sls-log-query"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_destination_that_already_matches_is_not_copied_again(self) -> None:
        self.worker._copy_skill_tree(self.source, self.destination)
        with mock.patch.object(self.worker.shutil, "copytree") as copytree:
            self.worker._copy_skill_tree(self.source, self.destination)
        copytree.assert_not_called()
        self.assertTrue((self.destination / "scripts" / "query.py").is_file())

    def test_a_changed_source_is_copied_again(self) -> None:
        self.worker._copy_skill_tree(self.source, self.destination)
        (self.source / "SKILL.md").write_text("# skill\n\n新增一条规则。\n", encoding="utf-8")
        with mock.patch.object(self.worker.shutil, "copytree", wraps=self.worker.shutil.copytree) as copytree:
            self.worker._copy_skill_tree(self.source, self.destination)
        self.assertTrue(copytree.called)
        self.assertIn("新增一条规则", (self.destination / "SKILL.md").read_text(encoding="utf-8"))

    def test_the_three_task_skills_land_in_the_sandbox(self) -> None:
        plugin_dir = self.root / "plugin"
        for name in ("sls-log-query", "technical-writing", "hlj-sls-troubleshooting"):
            (plugin_dir / "skills" / name).mkdir(parents=True)
            (plugin_dir / "skills" / name / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")
        workdir = self.root / "task"
        workdir.mkdir()
        self.worker._install_task_skill(workdir, plugin_dir)
        for name in ("sls-log-query", "technical-writing", "hlj-sls-troubleshooting"):
            self.assertTrue((workdir / "skills" / name / "SKILL.md").is_file(), name)


class StoreSchemaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db = self.root / "tasks.sqlite3"
        self.store = load("plugins/hlj-team/store.py")
        self.identity = {"platform": "wecom", "chat_id": "c1", "chat_type": "group", "user_id": "u1"}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _version(self) -> int:
        conn = sqlite3.connect(str(self.db))
        try:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])
        finally:
            conn.close()

    def test_the_schema_is_built_once_and_then_skipped(self) -> None:
        task_id = self.store.create_task(self.db, self.identity, {"task_type": "debug"}, "op")["id"]
        self.assertEqual(self._version(), self.store._SCHEMA_VERSION)
        calls: list[Any] = []
        with mock.patch.object(self.store, "_initialize", lambda *args: calls.append(args)):
            task = self.store.get_task(self.db, task_id)
            self.store.update_progress(self.db, task_id, "op", "starting", "Worker 已启动")
        self.assertEqual(calls, [])
        assert task is not None
        self.assertEqual(task["status"], "queued")

    def test_a_progress_write_still_reaches_the_task(self) -> None:
        task_id = self.store.create_task(self.db, self.identity, {"task_type": "debug"}, "op")["id"]
        self.store.update_progress(self.db, task_id, "op", "zcode_tool", "ZCode 正在执行工具：rg")
        task = self.store.get_task(self.db, task_id)
        assert task is not None
        self.assertEqual(task["progress_stage"], "zcode_tool")
        self.assertEqual([item["stage"] for item in task["progress_history"]], ["zcode_tool"])

    def test_an_older_database_is_migrated(self) -> None:
        conn = sqlite3.connect(str(self.db))
        conn.executescript(
            """
            CREATE TABLE tasks (
                id TEXT PRIMARY KEY, status TEXT NOT NULL, operation TEXT NOT NULL,
                operation_id TEXT NOT NULL, platform TEXT NOT NULL, chat_id TEXT NOT NULL,
                chat_type TEXT NOT NULL, requester_id TEXT NOT NULL, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, request_json TEXT NOT NULL, followup_prompt TEXT,
                codex_session_id TEXT, terminal_session_id TEXT, result_text TEXT,
                failure_code TEXT, failure_message TEXT
            );
            """
        )
        conn.commit()
        conn.close()
        task_id = self.store.create_task(self.db, self.identity, {"task_type": "debug"}, "op")["id"]
        self.store.complete_task(self.db, task_id, "op", "完整报告", "已校验的摘要", "session-1")
        task = self.store.get_task(self.db, task_id)
        assert task is not None
        self.assertEqual(task["result_summary"], "已校验的摘要")
        self.assertEqual(task["progress_history"], [])
        self.assertEqual(self._version(), self.store._SCHEMA_VERSION)


class DashboardArtifactTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.dashboard = load("plugins/hlj-team/dashboard.py")
        self.path = self.root / "final-result.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_an_artifact_is_parsed_once_per_version(self) -> None:
        self.path.write_text('{"valid": true}', encoding="utf-8")
        first = self.dashboard._artifact(self.path)
        second = self.dashboard._artifact(self.path)
        self.assertIs(first, second)
        self.assertEqual(first, {"valid": True})
        self.path.write_text('{"valid": false, "note": "重试后通过"}', encoding="utf-8")
        self.assertEqual(self.dashboard._artifact(self.path), {"valid": False, "note": "重试后通过"})

    def test_a_missing_or_broken_artifact_is_none(self) -> None:
        self.assertIsNone(self.dashboard._artifact(self.root / "missing.json"))
        self.path.write_text("not json at all", encoding="utf-8")
        self.assertIsNone(self.dashboard._artifact(self.path))


class PluginEnvCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()
        self.plugin = load_package()
        self.env = self.home / ".env"
        self.env.write_text('HLJ_FEEDBACK_WEBHOOK_URL="https://example.invalid/hook"\n', encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_webhook_comes_from_the_file_and_follows_an_edit(self) -> None:
        with mock.patch.object(self.plugin, "_hermes_home", lambda: self.home):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HLJ_FEEDBACK_WEBHOOK_URL", None)
                self.assertEqual(self.plugin._configured_webhook("HLJ_FEEDBACK_WEBHOOK_URL"), "https://example.invalid/hook")
                self.env.write_text('HLJ_FEEDBACK_WEBHOOK_URL="https://example.invalid/other"\n', encoding="utf-8")
                self.assertEqual(self.plugin._configured_webhook("HLJ_FEEDBACK_WEBHOOK_URL"), "https://example.invalid/other")
                self.assertEqual(self.plugin._configured_webhook("HLJ_DEEP_WEBHOOK_URL"), "")

    def test_the_process_environment_wins(self) -> None:
        with mock.patch.object(self.plugin, "_hermes_home", lambda: self.home):
            with mock.patch.dict(os.environ, {"HLJ_FEEDBACK_WEBHOOK_URL": "https://example.invalid/env"}):
                self.assertEqual(self.plugin._configured_webhook("HLJ_FEEDBACK_WEBHOOK_URL"), "https://example.invalid/env")


if __name__ == "__main__":
    unittest.main()
