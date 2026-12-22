#!/usr/bin/env python3
"""The launcher's live surface: config from the env file, readiness, snapshot checks."""

from __future__ import annotations

import importlib.util
import json
import os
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
    spec = importlib.util.spec_from_file_location(f"hlj_test_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


launcher = load("plugins/hlj-team/launcher.py")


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


class SourcesTest(unittest.TestCase):
    """Which outside sources a locator can read right now, and the line it is told that in."""

    def config(self, home: Path, **values: str) -> dict[str, Any]:
        (home / "hlj-team" / "repos" / "hplus").mkdir(parents=True)
        return {"home": home, "values": values, "repository_root": home / "hlj-team" / "repos"}

    def test_a_warehouse_without_its_variables_is_down_and_named_by_variable(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-sources-") as tmp:
            config = self.config(Path(tmp), HLJ_DWS_HOST="10.0.0.1")
            with mock.patch.object(launcher, "_has_log_query_key", return_value=True):
                rows = launcher.sources(config)
                line = launcher.sources_line(config)
        self.assertEqual([(row["id"], row["ok"]) for row in rows], [("sls", True), ("dws", False), ("code", True)])
        self.assertEqual(rows[1]["why"], "没有配置 HLJ_DWS_USER、HLJ_DWS_PASSWORD")
        self.assertIn("用不了：数仓（没有配置 HLJ_DWS_USER、HLJ_DWS_PASSWORD）", line)
        self.assertIn("unavailable", line)

    def test_everything_configured_reads_as_all_available(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-sources-") as tmp:
            config = self.config(Path(tmp), HLJ_DWS_HOST="10.0.0.1", HLJ_DWS_USER="reader", HLJ_DWS_PASSWORD="pw")
            with mock.patch.object(launcher, "_has_log_query_key", return_value=True):
                self.assertTrue(all(row["ok"] for row in launcher.sources(config)))
                self.assertEqual(launcher.sources_line(config), "此刻能查的数据源都可用：日志、数仓、代码快照。")

    def test_a_machine_without_a_snapshot_or_a_log_key_says_so(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hlj-sources-") as tmp:
            config = self.config(Path(tmp))
            config["repository_root"] = Path(tmp) / "nowhere"
            with mock.patch.object(launcher, "_has_log_query_key", return_value=False):
                line = launcher.sources_line(config)
        self.assertIn("一个都没有", line)
        self.assertIn("代码快照（这台机器上没有代码快照）", line)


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
