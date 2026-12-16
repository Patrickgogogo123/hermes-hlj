#!/usr/bin/env python3
"""Guards against re-introducing machine-specific values."""

from __future__ import annotations

import argparse
import ast
import builtins
import contextlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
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
EXCLUDED_DIRS = {".git", "tests", "__pycache__", "repos"}

# Built from pieces so this file does not match itself.
FORBIDDEN = (
    "/" + "Users" + r"/[A-Za-z0-9._-]+",
    "/" + "wang" + "/",
    r"43\.98\." + r"178\.166",
)

# Standard macOS app locations are install candidates, not machine couplings.
ALLOWED_APPLICATIONS = ("/Applications/ZCode.app", "/Applications/ChatGPT.app")


def load(relative: str) -> types.ModuleType:
    """Import a script from this repository under a throwaway module name."""
    import importlib.util

    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(f"hlj_test_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def files() -> list[Path]:
    result = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in EXCLUDED_DIRS for part in path.relative_to(ROOT).parts):
            continue
        result.append(path)
    return result


class PortabilityTest(unittest.TestCase):
    def test_no_machine_local_paths(self) -> None:
        offenders = []
        for path in files():
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for pattern in FORBIDDEN:
                for match in re.finditer(pattern, text):
                    offenders.append(f"{path.relative_to(ROOT)}: {match.group(0)}")
            for match in re.finditer(r"/Applications/[A-Za-z0-9][A-Za-z0-9._-]*", text):
                if not match.group(0).startswith(ALLOWED_APPLICATIONS):
                    offenders.append(f"{path.relative_to(ROOT)}: {match.group(0)}")
        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_env_example_has_no_secret_shape(self) -> None:
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\bsk-[A-Za-z0-9]{16,}", text))
        self.assertIsNone(re.search(r"\b[0-9a-f]{64}\b", text))

    def test_dry_run_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "setup_home.py"),
                 "--repo", str(ROOT), "--home", str(home), "--dry-run"],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("[write]", result.stdout)
            # Nothing at all, not even the home directory.
            self.assertFalse(home.exists(), sorted(p.name for p in home.iterdir()) if home.exists() else "")

    def test_no_chat_framework_is_left_in_the_code(self) -> None:
        # The old entry was a chat-framework plugin. Code must not grow a dependency on it again;
        # documentation may still name it when it tells readers how to migrate.
        token = "her" + "mes"
        offenders = []
        for path in files():
            if path.suffix in {".py", ".sh", ".yaml", ".yml"} or path.name == ".env.example":
                if token in path.read_text(encoding="utf-8", errors="ignore").lower():
                    offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_the_repository_holds_no_wecom_ids(self) -> None:
        id_pattern = re.compile(r"\b[wr]o[A-Za-z0-9]{18,}\b")
        for path in files():
            self.assertIsNone(id_pattern.search(path.read_text(encoding="utf-8", errors="ignore")), f"WeCom ID in {path.relative_to(ROOT)}")


class InstallerProbeTest(unittest.TestCase):
    """Probing an engine binary must stay cheap and must not outlive its timeout."""

    def test_timed_out_probe_kills_its_children(self) -> None:
        module = load("scripts/setup_home.py")
        module.PROBE_TIMEOUT_SECONDS = 1
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pid_file = root / "grandchild.pid"
            stub = root / "slow"
            # A launcher that starts a long-lived child of its own, then hangs.
            stub.write_text(
                "#!/bin/sh\nsleep 60 &\necho $! > \"" + str(pid_file) + "\"\nsleep 60\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)
            started = time.monotonic()
            self.assertFalse(module.works(str(stub), ["--version"]))
            self.assertLess(time.monotonic() - started, 30)
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and alive(pid):
                    time.sleep(0.1)
                self.assertFalse(alive(pid), f"child {pid} of the timed-out probe is still running")
            finally:
                if alive(pid):
                    with suppress(ProcessLookupError):
                        os.kill(pid, signal.SIGKILL)

    def test_engine_line_says_none_when_nothing_was_detected(self) -> None:
        module = load("scripts/setup_home.py")
        self.assertIn("[engine] none", module.engine_line("codex", ""))
        self.assertEqual(module.engine_line("codex", "/usr/bin/codex"), "[engine] codex")
        self.assertEqual(module.engine_line("zcode", ""), "[engine] zcode")


class DoctorTest(unittest.TestCase):
    def test_query_key_check_follows_the_key_file(self) -> None:
        module = load("scripts/doctor.py")
        fake_key = "ab" * 32  # the right shape, not a real key
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp).resolve()
            previous_home = os.environ.get("HOME")
            previous_key = os.environ.pop("AGENT_SCOPE_SLS_API_KEY", None)
            os.environ["HOME"] = str(fake_home)
            try:
                status, detail = module.query_key_status()
                self.assertEqual(status, "FAIL")
                self.assertIn("import", detail)
                self.assertNotIn(fake_key, detail)
                key_dir = fake_home / ".config" / "hlj-ai-agents"
                key_dir.mkdir(parents=True, mode=0o700)
                key_dir.chmod(0o700)
                key_file = key_dir / "agent-scope-sls-key"
                key_file.write_text(fake_key + "\n", encoding="ascii")
                key_file.chmod(0o600)
                status, detail = module.query_key_status()
                self.assertEqual(status, "PASS")
                self.assertNotIn(fake_key, detail)
            finally:
                if previous_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = previous_home
                if previous_key is not None:
                    os.environ["AGENT_SCOPE_SLS_API_KEY"] = previous_key

    @staticmethod
    def _clean_env(home: Path) -> dict[str, str]:
        # A stock PATH and a throwaway HOME, so nothing installed on this machine can answer for the home.
        (home / "userhome").mkdir(parents=True, exist_ok=True)
        return {"HOME": str(home / "userhome"), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"}

    def test_a_bare_home_fails_and_says_what_to_do(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "doctor.py"), "--home", str(home)],
                capture_output=True, text=True, timeout=120, env=self._clean_env(root),
            )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("FAIL  .env", result.stdout)
        self.assertIn("FAIL  install manifest", result.stdout)
        self.assertIn("run ./install.sh", result.stdout)
        self.assertIn("也没有可用的 Codex", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_an_installed_home_with_a_working_engine_has_no_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            (home / "hlj-team" / "repos").mkdir(parents=True)
            (home / "hlj-team" / "codex-home").mkdir(parents=True)
            stubs = root / "bin"
            stubs.mkdir()
            # Answers "--version" for both the Node and the ZCode CLI it starts.
            for name in ("node", "zcode.cjs", "codex"):
                (stubs / name).write_text('#!/bin/sh\necho "v26.0.0 CLI 0.18"\n', encoding="utf-8")
                (stubs / name).chmod(0o755)
            (home / "hlj-team" / "zcode-data").mkdir()
            (home / "hlj-team" / "zcode-data" / "provider_config.json").write_text("{}", encoding="utf-8")
            detected = {
                "HLJ_REPO_ROOT": str(home / "hlj-team" / "repos"), "HLJ_CODEX_BIN": str(stubs / "codex"),
                "HLJ_ZCODE_BIN": str(stubs / "zcode.cjs"), "HLJ_ZCODE_NODE_BIN": str(stubs / "node"),
            }
            (home / "hlj-team" / "install-manifest.json").write_text(json.dumps({"detected": detected}), encoding="utf-8")
            (home / ".env").write_text("HLJ_DWS_HOST=h\nHLJ_DWS_PORT=9030\nHLJ_DWS_USER=u\nHLJ_DWS_PASSWORD=p\n", encoding="utf-8")
            key_dir = root / "userhome" / ".config" / "hlj-ai-agents"
            key_dir.mkdir(parents=True, mode=0o700)
            key_dir.chmod(0o700)
            key_file = key_dir / "agent-scope-sls-key"
            key_file.write_text("ab" * 32 + "\n", encoding="ascii")
            key_file.chmod(0o600)
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "doctor.py"), "--home", str(home)],
                capture_output=True, text=True, timeout=120, env=self._clean_env(root),
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"PASS\s+worker engine\s+zcode")
        self.assertIn("PASS  warehouse lookup", result.stdout)
        self.assertEqual([line for line in result.stdout.splitlines() if line.startswith("FAIL")], [], result.stdout)
        self.assertNotIn("ab" * 32, result.stdout)


class WorkerSlsKeyTest(unittest.TestCase):
    """The Worker queries SLS with HOME inside its sandbox, so the key must be handed over explicitly."""

    def setUp(self) -> None:
        # Whatever this machine has in its own environment must not leak into the test.
        self.saved = os.environ.pop("AGENT_SCOPE_SLS_API_KEY", None)

    def tearDown(self) -> None:
        if self.saved is not None:
            os.environ["AGENT_SCOPE_SLS_API_KEY"] = self.saved

    @staticmethod
    def _worker() -> types.ModuleType:
        import importlib.util

        spec = importlib.util.spec_from_file_location("hlj_worker_key_test", ROOT / "plugins" / "hlj-team" / "bin" / "worker.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module

    def test_key_comes_from_the_profile_env(self) -> None:
        module = self._worker()
        plugin = ROOT / "plugins" / "hlj-team"
        previous = os.environ.get("HOME")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp).resolve()
                (home / "nowhere").mkdir()
                os.environ["HOME"] = str(home / "nowhere")  # a machine without the key file
                # Assertions here only check presence: a real key must never end up in a failure message.
                self.assertFalse(module._with_sls_key({}, plugin, str(home)))
                (home / ".env").write_text("OTHER=x\nAGENT_SCOPE_SLS_API_KEY=" + "ab" * 32 + "\n", encoding="utf-8")
                self.assertEqual(module._with_sls_key({}, plugin, str(home)), {"AGENT_SCOPE_SLS_API_KEY": "ab" * 32})
        finally:
            if previous is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = previous
        os.environ["AGENT_SCOPE_SLS_API_KEY"] = "kept"
        self.assertEqual(module._with_sls_key({}, plugin, ""), {"AGENT_SCOPE_SLS_API_KEY": "kept"})

    def test_key_file_is_read_with_the_workers_own_home(self) -> None:
        module = self._worker()
        previous = os.environ.get("HOME")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["HOME"] = tmp  # a machine without the key file
                self.assertEqual(module._with_sls_key({}, ROOT / "plugins" / "hlj-team", ""), {})
                key_dir = Path(tmp) / ".config" / "hlj-ai-agents"
                key_dir.mkdir(parents=True, mode=0o700)
                key_file = key_dir / "agent-scope-sls-key"
                key_file.write_text("cd" * 32 + "\n", encoding="ascii")
                key_file.chmod(0o600)
                result = module._with_sls_key({}, ROOT / "plugins" / "hlj-team", "")
                self.assertEqual(sorted(result), ["AGENT_SCOPE_SLS_API_KEY"])
                self.assertTrue(result["AGENT_SCOPE_SLS_API_KEY"])
        finally:
            if previous is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = previous

    def test_a_blank_key_in_the_environment_does_not_hide_the_key_file(self) -> None:
        # The template's empty AGENT_SCOPE_SLS_API_KEY line must not reach a Worker as "set, but blank":
        # that read as a present key and left every query unauthorised.
        module = self._worker()
        previous = os.environ.get("HOME")
        try:
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"AGENT_SCOPE_SLS_API_KEY": ""}):
                os.environ["HOME"] = tmp
                key_dir = Path(tmp) / ".config" / "hlj-ai-agents"
                key_dir.mkdir(parents=True, mode=0o700)
                key_file = key_dir / "agent-scope-sls-key"
                key_file.write_text("cd" * 32 + "\n", encoding="ascii")
                key_file.chmod(0o600)
                result = module._with_sls_key({}, ROOT / "plugins" / "hlj-team", "")
                self.assertEqual(result, {"AGENT_SCOPE_SLS_API_KEY": "cd" * 32})
        finally:
            if previous is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = previous


    def test_worker_defines_every_function_it_calls(self) -> None:
        # The Worker is launched as a script of its own: a helper that exists
        # only in the Router plugin is invisible to it. That shipped once and
        # took both engines down at the model step.
        source = (ROOT / "plugins" / "hlj-team" / "bin" / "worker.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        top_level = {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef))}
        top_level |= {alias.asname or alias.name.split(".")[0] for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names}
        top_level |= {target.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign)) for target in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(target, ast.Name)}
        called = {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertEqual(sorted(called - top_level - set(dir(builtins))), [])

    def test_only_provider_credentials_are_passed_to_the_engine(self) -> None:
        module = self._worker()
        self.assertEqual(
            module._validated_auth_env(["GLM_API_KEY", "deepseek_api_key", "PATH", "SOME_OTHER_KEY", "HLJ_HPLUS_TOKEN", "GLM_API_KEY", "NOT_A_NAME "]),
            ["GLM_API_KEY", "HLJ_HPLUS_TOKEN"],
        )
        self.assertEqual(module._validated_auth_env("GLM_API_KEY"), [])


    def test_zcode_gets_a_node_that_can_start_it(self) -> None:
        module = load("scripts/setup_home.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            zcode = root / "zcode.cjs"
            zcode.write_text("#!/bin/sh\necho 0.18.0\n", encoding="utf-8")
            zcode.chmod(0o755)
            # A Node 20 that cannot start the CLI, and a newer one that can.
            old, new = root / "node-20", root / "node-26"
            old.write_text('#!/bin/sh\ncase "$*" in *zcode.cjs*) echo "Error: No such built-in module: node:sqlite" >&2; exit 1;; esac\necho v20.20.2\n', encoding="utf-8")
            new.write_text('#!/bin/sh\ncase "$*" in *zcode.cjs*) echo 0.18.0;; *) echo v26.12.1;; esac\n', encoding="utf-8")
            for stub in (old, new):
                stub.chmod(0o755)
            self.assertEqual(module.zcode_pair([str(zcode)], [str(old), str(new)]), (str(zcode), str(new), ""))
            # Nothing works: report what exists and why, so that doctor can explain.
            self.assertEqual(module.zcode_pair([str(zcode)], [str(old)])[0:2], (str(zcode), str(old)))
            self.assertIn("node:sqlite", module.zcode_pair([str(zcode)], [str(old)])[2])
            ok, detail = module.zcode_starts(str(old), str(zcode))
            self.assertFalse(ok)
            self.assertIn("v20.20.2", detail)
            self.assertIn("node:sqlite", detail)
            self.assertIn("22.13", detail)
            self.assertEqual(module.zcode_starts(str(new), str(zcode)), (True, "ZCode CLI 0.18.0 on Node v26.12.1"))


class WorkerDwsCredsTest(unittest.TestCase):
    """The read-only warehouse lookup gets its connection the way the log query gets its key."""

    def setUp(self) -> None:
        # Whatever this machine has in its own environment must not leak into the test.
        self.saved = {name: os.environ.pop(name, None) for name in ("HLJ_DWS_HOST", "HLJ_DWS_PORT", "HLJ_DWS_USER", "HLJ_DWS_PASSWORD")}

    def tearDown(self) -> None:
        for name, value in self.saved.items():
            if value is not None:
                os.environ[name] = value

    @classmethod
    def setUpClass(cls) -> None:
        cls.worker = load("plugins/hlj-team/bin/worker.py")

    def test_the_connection_is_handed_over_only_as_a_whole(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self.assertEqual(self.worker._with_dws_creds({}, str(home)), {})
            (home / ".env").write_text("HLJ_DWS_HOST=warehouse.example\nHLJ_DWS_USER=reader\n", encoding="utf-8")
            # No password: nothing is handed over, so the script says "未配置" instead of failing halfway.
            self.assertEqual(self.worker._with_dws_creds({}, str(home)), {})
            (home / ".env").write_text(
                "HLJ_DWS_HOST=warehouse.example\nHLJ_DWS_PORT=9030\nHLJ_DWS_USER=reader\nHLJ_DWS_PASSWORD=" + "pw" * 8 + "\n",
                encoding="utf-8")
            result = self.worker._with_dws_creds({"PATH": "/usr/bin"}, str(home))
            self.assertEqual(sorted(result), ["HLJ_DWS_HOST", "HLJ_DWS_PASSWORD", "HLJ_DWS_PORT", "HLJ_DWS_USER", "PATH"])
            self.assertEqual(len(result["HLJ_DWS_PASSWORD"]), 16)
            self.assertEqual(result["PATH"], "/usr/bin")

    def test_the_task_dir_gets_the_lookup_skill_and_the_prompt_names_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            plugin = root / "plugin"
            (plugin / "skills" / "sls-log-query").mkdir(parents=True)
            (plugin / "skills" / "sls-log-query" / "SKILL.md").write_text("---\nname: sls-log-query\n---\n", encoding="utf-8")
            workdir = root / "task"
            workdir.mkdir()
            self.worker._install_task_skill(workdir, plugin)
            # A deployment without the skill installs nothing and keeps working.
            self.assertFalse((workdir / "skills" / "hlj-db-query").exists())
            shutil.copytree(ROOT / "plugins/hlj-team/skills/hlj-db-query", plugin / "skills" / "hlj-db-query")
            self.worker._install_task_skill(workdir, plugin)
            script = workdir / "skills" / "hlj-db-query" / "scripts" / "dws_query.py"
            self.assertTrue(script.is_file())
            self.assertEqual(script.stat().st_mode & 0o777, 0o600)
        request = {"task_type": "auto", "environment": "prod", "service": "hplus", "trace_id": None,
                   "keyword": None, "minutes": 60, "limit": 20, "question": "这个客户进库了吗"}
        prompt = self.worker._prompt({"operation": "new", "request": request}, Path("."))
        self.assertIn("skills/hlj-db-query/SKILL.md 存在时", prompt)
        self.assertIn("当天的数据看不到", prompt)


class DbQueryGuardTest(unittest.TestCase):
    """The lookup script is the second lock: one SELECT on the warehouse copies, nothing else."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.script = load("plugins/hlj-team/skills/hlj-db-query/scripts/dws_query.py")
        cls.table = "emr_dlf.hlj_ods.a__b__c"

    def _refused(self, sql: str) -> str:
        with self.assertRaises(self.script.Refused) as caught:
            self.script.prepare(sql)
        return str(caught.exception)

    def test_one_select_on_the_copies_runs_with_a_limit_and_a_timeout(self) -> None:
        statement, tables, note = self.script.prepare(f"SELECT id FROM {self.table} WHERE id = 1")
        self.assertEqual(tables, [self.table])
        self.assertEqual(statement, f"SELECT /*+ SET_VAR(query_timeout=30) */ id FROM {self.table} WHERE id = 1 LIMIT 200")
        self.assertIn("已加上 LIMIT 200", note)
        statement, _, note = self.script.prepare(f"SELECT id FROM {self.table} LIMIT 5000;")
        self.assertTrue(statement.endswith(" LIMIT 200"), statement)
        self.assertIn("已从 5000 改为 200", note)

    def test_ordinary_select_shapes_pass(self) -> None:
        other = "emr_dlf.hlj_ods.x__y__z"
        for sql in (
            f"SELECT a.id, a.update_time FROM {self.table} AS a JOIN {other} z ON a.id = z.id WHERE a.name = 'x; DROP TABLE t' LIMIT 5",
            f"SELECT a.id, b.id FROM {self.table} a, {other} b WHERE a.id = b.id LIMIT 3",
            f"SELECT * FROM (SELECT id FROM {self.table} t WHERE t.id > 5) x WHERE x.id IN (SELECT u.id FROM {other} u)",
            f"WITH c AS (SELECT id FROM {self.table}) SELECT c.id FROM c LIMIT 10",
            f"SELECT EXTRACT(YEAR FROM created_at), SUBSTRING(name FROM 2 FOR 3), REPLACE(name, 'a', 'b') FROM {self.table} LIMIT 1",
            f"SELECT COALESCE((SELECT MAX(id) FROM {self.table} t), 0) FROM {other} u LIMIT 1",
            f"-- a note\nSELECT id FROM {self.table} /* block */ WHERE id = 1 LIMIT 10 OFFSET 20",
            f"SELECT `id`, `update` FROM {self.table} LIMIT 1",
            "SELECT 1",
        ):
            statement, tables, _ = self.script.prepare(sql)
            self.assertIn("/*+ SET_VAR(query_timeout=30) */", statement, sql)
            self.assertEqual(self.table in tables, self.table in sql, sql)
            self.assertEqual(other in tables, other in sql, sql)
        statement = self.script.prepare(f"SELECT id FROM {self.table} LIMIT 10 OFFSET 20")[0]
        self.assertTrue(statement.endswith("LIMIT 10 OFFSET 20"))
        # MySQL order: LIMIT offset, count.
        statement, _, note = self.script.prepare(f"SELECT id FROM {self.table} LIMIT 5, 5000")
        self.assertTrue(statement.endswith("LIMIT 5, 200"), statement)
        self.assertIn("已从 5000 改为 200", note)

    def test_anything_that_is_not_one_read_only_select_is_refused(self) -> None:
        for sql, fragment in (
            (f"DELETE FROM {self.table}", "只放行 SELECT"),
            (f"UPDATE {self.table} SET a = 1", "只放行 SELECT"),
            (f"DROP TABLE {self.table}", "只放行 SELECT"),
            ("SHOW TABLES", "只放行 SELECT"),
            (f"DESC {self.table}", "只放行 SELECT"),
            (f"SELECT 1; DELETE FROM {self.table}", "一条语句"),
            (f"SELECT id FROM {self.table}; -- done\nDELETE FROM {self.table}", "一条语句"),
            ("SELECT * FROM information_schema.tables", "表名要写全"),
            ("SELECT * FROM internal.mysql.user", "表名要写全"),
            (f"SELECT * FROM {self.table}, mysql.user", "表名要写全"),
            ("SELECT * FROM (SELECT * FROM mysql.user) x", "表名要写全"),
            ("SELECT COALESCE((SELECT MAX(id) FROM mysql.user t), 0)", "表名要写全"),
            (f"WITH c AS (SELECT 1) DELETE FROM {self.table}", "WITH 后面只能跟 SELECT"),
            (f"SELECT * FROM {self.table} INTO OUTFILE '/tmp/x'", "不允许的关键字"),
            ("SELECT SLEEP(100)", "不允许的关键字"),
            ("SELECT 1 /*! ; DELETE FROM t */", "可执行注释"),
            ("SELECT * FROM customer", "表名要写全"),
            (f"SELECT z.id FROM {self.table} a WHERE z.x = 1", "不是本语句里定义过的表别名"),
            ("SELECT * FROM emr_dlf.temp.t", "表名要写全"),
            ("SELECT * FROM emr_dlf.hlj_ods_bak.t", "表名要写全"),
            ("SELECT 'abc", "没闭合"),
            (f"SELECT * FROM {self.table} LIMIT 5000, 5", "OFFSET"),
            ("", "SQL 为空"),
        ):
            self.assertIn(fragment, self._refused(sql), sql)

    def test_output_masks_personal_numbers_and_secret_columns(self) -> None:
        self.assertEqual(self.script.mask_text("客户 13812345678，身份证 110101199003071234"), "客户 138****5678，身份证 1101**********1234")
        self.assertEqual(self.script.mask_text("update_time 2026-12-04 00:34:44"), "update_time 2026-12-04 00:34:44")
        rendered = self.script.render([(1, "abc", "x" * 500)], ["id", "password_hash", "remark"])
        self.assertIn("| 1 | *** | ", rendered)
        self.assertNotIn("abc", rendered)
        # A result too large to read is cut, row by row.
        cut = self.script.render([(n, "y" * self.script.MAX_CELL_CHARS, "z" * self.script.MAX_CELL_CHARS) for n in range(self.script.MAX_ROWS)],
                                 ["id", "text", "more"])
        self.assertIn("只显示前", cut)
        self.assertLess(len(cut), self.script.MAX_OUTPUT_CHARS + 300)

    def test_every_alias_is_a_tuple_of_prefixes(self) -> None:
        # A one-element alias written without its comma is a string, and iterates per character.
        for alias, prefixes in self.script.DB_ALIASES.items():
            self.assertIsInstance(prefixes, tuple, alias)
            for prefix in prefixes:
                self.assertTrue(prefix.endswith("__") and prefix.isascii(), (alias, prefix))

    def test_without_a_connection_nothing_is_sent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if not k.startswith("HLJ_DWS_")}
            result = subprocess.run(
                [sys.executable, str(ROOT / "plugins/hlj-team/skills/hlj-db-query/scripts/dws_query.py"), "query", "--sql", "SELECT 1"],
                cwd=tmp, capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(result.returncode, 3)
            self.assertIn("数仓连接未配置", result.stdout)
            # The per-task counter was still written, so repeated calls stay bounded.
            self.assertTrue((Path(tmp) / ".dws-usage.json").is_file())


class EnvSeedTest(unittest.TestCase):
    """An existing .env, whoever wrote it, still receives this project's keys."""

    @classmethod
    def setUpClass(cls) -> None:
        # The tests run the installer against a copy of the checkout and leave the checkout alone.
        cls.repo = Path(tempfile.mkdtemp()) / "repo"
        shutil.copytree(ROOT, cls.repo, ignore=shutil.ignore_patterns(".git", "tests", "__pycache__"))

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.repo.parent, ignore_errors=True)

    @classmethod
    def _install(cls, root: Path, *extra: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        # Stock PATH and a throwaway HOME: nothing installed on this machine answers for the install.
        (root / "userhome").mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HLJ_") and k not in {"GLM_API_KEY", "DEEPSEEK_API_KEY", "ZCODE_PROVIDER_SOURCE"}}
        env.update(DoctorTest._clean_env(root))
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "setup_home.py"),
             "--repo", str(cls.repo), "--home", str(root / "home"), *extra],
            capture_output=True, text=True, timeout=120, env=env,
        )

    @staticmethod
    def _module() -> types.ModuleType:
        return load("scripts/setup_home.py")

    def test_keys_missing_from_an_existing_env_are_added(self) -> None:
        module = self._module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            env_file = root / "home" / ".env"
            env_file.parent.mkdir()
            # What some other tool leaves behind: its own keys, none of ours.
            env_file.write_text("# written by someone else\nOPENAI_API_KEY=\nHLJ_SOMETHING_ELSE=my-own-value\n", encoding="utf-8")
            result = self._install(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            # What was there stays, byte for byte, at the top.
            self.assertTrue(env_file.read_text(encoding="utf-8").startswith(
                "# written by someone else\nOPENAI_API_KEY=\nHLJ_SOMETHING_ELSE=my-own-value\n"))
            values = module.load_dotenv(env_file)
            self.assertEqual(values["HLJ_SOMETHING_ELSE"], "my-own-value")
            self.assertEqual(values["OPENAI_API_KEY"], "")
            for key in ("HLJ_RELAY_BASE_URL", "GLM_API_KEY", "DEEPSEEK_API_KEY", "HLJ_PANEL_HOST", "HLJ_PANEL_PORT", "HLJ_MCODE_ESCALATION"):
                self.assertIn(key, values)
            self.assertEqual(values["HLJ_PANEL_HOST"], "127.0.0.1")
            self.assertEqual(values["HLJ_WORKER_TIMEOUT"], "2700")
            self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)
            self.assertIn("[update]", result.stdout)

    def test_dry_run_leaves_an_existing_env_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            env_file = root / "home" / ".env"
            env_file.parent.mkdir()
            env_file.write_text("OPENAI_API_KEY=\n", encoding="utf-8")
            before = env_file.read_bytes()
            result = self._install(root, "--dry-run")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(env_file.read_bytes(), before)
            self.assertIn("[dry-run] add to", result.stdout)

    def test_nothing_is_added_when_every_key_is_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            env_file = root / "home" / ".env"
            env_file.parent.mkdir()
            shutil.copyfile(ROOT / ".env.example", env_file)
            before = env_file.read_bytes()
            result = self._install(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(env_file.read_bytes(), before)
            self.assertIn(f"[skip] {env_file} exists", result.stdout)


DESKTOP_SETTINGS = {
    "schemaVersion": 1,
    "config": {
        "providerOrder": ["bigmodel-api", "bigmodel-api-3"],
        "providerConfigRules": {"providerRules": [
            {"providerId": "bigmodel-api", "providerName": "Coding Plan", "config": {"access": {"type": "api-key", "apiKey": "k-live"}, "personalModelIds": ["glm-5.4", "glm-5.3-flash"]}},
            {"providerId": "bigmodel-api-3", "providerName": "Expired", "config": {"access": {"type": "api-key", "apiKey": "k-expired"}, "personalModelIds": ["glm-5.3"]}},
        ]},
        "modelConfigRules": {
            "providerModelRules": [{"providerId": "bigmodel-api", "modelId": "glm-5.4"}, {"providerId": "bigmodel-api-3", "modelId": "glm-5.3"}],
            "manualProviderModelRules": [{"providerId": "bigmodel-api", "modelId": "glm-5.3-flash"}],
        },
        "defaultModelSelection": {"providerId": "bigmodel-api", "modelId": "glm-5.4", "options": {"reasoningLevel": "max"}},
    },
}


class AdoptProviderTest(unittest.TestCase):
    """With no relay of its own, the Worker answers with the desktop ZCode's model settings."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load("scripts/setup_home.py")

    def test_one_provider_is_kept_with_its_own_models_and_rules(self) -> None:
        slim = self.module.slim_provider(DESKTOP_SETTINGS, "bigmodel-api", "", "")
        config = slim["config"]
        self.assertEqual([rule["providerId"] for rule in config["providerConfigRules"]["providerRules"]], ["bigmodel-api"])
        self.assertEqual([rule["modelId"] for rule in config["modelConfigRules"]["manualProviderModelRules"]], ["glm-5.3-flash"])
        self.assertEqual(config["defaultModelSelection"], {"providerId": "bigmodel-api", "modelId": "glm-5.4", "options": {"reasoningLevel": "max"}})

    def test_a_model_the_provider_does_not_offer_falls_back_to_the_desktop_choice(self) -> None:
        selection = self.module.slim_provider(DESKTOP_SETTINGS, "bigmodel-api", "glm-9", "low")["config"]["defaultModelSelection"]
        self.assertEqual(selection, {"providerId": "bigmodel-api", "modelId": "glm-5.4", "options": {"reasoningLevel": "low"}})

    def test_an_offered_model_and_level_are_honoured(self) -> None:
        selection = self.module.slim_provider(DESKTOP_SETTINGS, "bigmodel-api", "glm-5.3-flash", "low")["config"]["defaultModelSelection"]
        self.assertEqual(selection, {"providerId": "bigmodel-api", "modelId": "glm-5.3-flash", "options": {"reasoningLevel": "low"}})

    def test_a_provider_the_settings_do_not_have_is_refused_rather_than_guessed(self) -> None:
        self.assertIsNone(self.module.slim_provider(DESKTOP_SETTINGS, "nope", "", ""))
        self.assertIsNone(self.module.slim_provider({"config": "broken"}, "bigmodel-api", "", ""))

    def test_the_adopted_file_holds_one_key_is_private_and_an_existing_one_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "desktop.json"
            source.write_text(json.dumps(DESKTOP_SETTINGS), encoding="utf-8")
            destination = root / "zcode-data" / "provider_config.json"
            detail = self.module.adopt_zcode_provider(source, destination, "bigmodel-api", "", "", False, False)
            self.assertIn("model glm-5.4", detail)
            text = destination.read_text(encoding="utf-8")
            self.assertEqual(text.count("k-live"), 1)
            self.assertNotIn("k-expired", text)
            self.assertNotIn("k-live", detail)
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
            destination.write_text("{}\n", encoding="utf-8")
            self.assertEqual(self.module.adopt_zcode_provider(source, destination, "bigmodel-api", "", "", False, False), "kept")
            self.assertEqual(destination.read_text(encoding="utf-8"), "{}\n")
            other = root / "elsewhere.json"
            self.module.adopt_zcode_provider(source, other, "bigmodel-api", "", "", False, True)
            self.assertFalse(other.exists())

    def test_without_a_source_file_nothing_is_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp).resolve() / "provider_config.json"
            self.assertEqual(self.module.adopt_zcode_provider(Path(tmp) / "missing.json", destination, "bigmodel-api", "", "", False, False), "")
            self.assertFalse(destination.exists())


class AdoptHomeTest(unittest.TestCase):
    """--adopt-from moves an older home's settings and task history; it never changes the old home."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.module = load("scripts/setup_home.py")

    def test_values_travel_only_for_keys_the_new_env_leaves_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            example = root / ".env.example"
            example.write_text("A=\n# a comment\nB=\nC=\n", encoding="utf-8")
            old = root / "old"
            old.mkdir()
            (old / ".env").write_text("A=old-a\nB=old-b\nD=old-d\n", encoding="utf-8")
            home = root / "home"
            home.mkdir()
            (home / ".env").write_text("B=new-b\n", encoding="utf-8")
            self.assertEqual(self.module.adopt_env(example, old, home, False), ["A"])
            values = self.module.load_dotenv(home / ".env")
            self.assertEqual(values, {"B": "new-b", "A": "old-a"})
            self.assertEqual((old / ".env").read_text(encoding="utf-8"), "A=old-a\nB=old-b\nD=old-d\n")
            self.assertEqual((home / ".env").stat().st_mode & 0o777, 0o600)

    def test_an_adopted_value_fills_the_empty_line_so_the_worker_sees_it(self) -> None:
        # The Worker and the launcher read a key's first definition; a value appended after
        # the template's empty line would sit behind it and never be read.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            example = root / ".env.example"
            example.write_text("A=\nB=\n", encoding="utf-8")
            old = root / "old"
            old.mkdir()
            (old / ".env").write_text("A=old-a\nB=old-b\n", encoding="utf-8")
            home = root / "home"
            home.mkdir()
            (home / ".env").write_text("# template\nexport A=\nB=\n\nB=\n", encoding="utf-8")
            self.assertEqual(self.module.adopt_env(example, old, home, False), ["A", "B"])
            self.assertEqual((home / ".env").read_text(encoding="utf-8"), "# template\nA=old-a\nB=old-b\n\nB=\n")
            worker = load("plugins/hlj-team/bin/worker.py")
            self.assertEqual(worker._dotenv_values(str(home)), {"A": "old-a", "B": "old-b"})
            self.assertEqual(load("plugins/hlj-team/launcher.py").load_env(home / ".env"), {"A": "old-a", "B": "old-b"})

    def test_an_older_choice_wins_over_an_untouched_default_but_not_over_a_new_choice(self) -> None:
        # A key the template gives a default is not "empty": left alone, a model name or timeout
        # the older home chose by hand would quietly fall back to the template's.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            example = root / ".env.example"
            example.write_text('M=glm-default\nT="2700"\nS=same-both-sides\nQ="x"\n', encoding="utf-8")
            old = root / "old"
            old.mkdir()
            (old / ".env").write_text("M=glm-chosen\nT=3600\nS=same-both-sides\nQ=y\n", encoding="utf-8")
            home = root / "home"
            home.mkdir()
            # M is still the template's default, so the older choice wins; T was changed by hand here and stays.
            # Q differs from the template only in quoting, which is no choice at all; S already holds the same value.
            (home / ".env").write_text("M=glm-default\nT=900\nS=same-both-sides\nQ=x\n\nM=glm-default\n", encoding="utf-8")
            self.assertEqual(self.module.adopt_env(example, old, home, False), ["M", "Q"])
            self.assertEqual((home / ".env").read_text(encoding="utf-8"), "M=glm-chosen\nT=900\nS=same-both-sides\nQ=y\n\nM=glm-default\n")

    def test_a_key_written_twice_is_read_the_same_way_by_everyone(self) -> None:
        # The engine configuration is generated from what the installer reads; it must be the value the Worker gets.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home / ".env").write_text("A=first\nA=second\n", encoding="utf-8")
            self.assertEqual(self.module.load_dotenv(home / ".env"), {"A": "first"})
            self.assertEqual(load("plugins/hlj-team/bin/worker.py")._dotenv_values(str(home)), {"A": "first"})

    def test_a_dry_run_names_what_would_travel_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            example = root / ".env.example"
            example.write_text("A=\n", encoding="utf-8")
            old = root / "old"
            old.mkdir()
            (old / ".env").write_text("A=old-a\n", encoding="utf-8")
            home = root / "home"
            home.mkdir()
            (home / ".env").write_text("", encoding="utf-8")
            self.assertEqual(self.module.adopt_env(example, old, home, True), ["A"])
            self.assertEqual((home / ".env").read_text(encoding="utf-8"), "")

    def test_task_history_is_copied_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            old, home = root / "old", root / "home"
            (old / "hlj-team" / "work" / "HLJ-1").mkdir(parents=True)
            (old / "hlj-team" / "work" / "HLJ-1" / "request.json").write_text("{}", encoding="utf-8")
            (old / "hlj-team" / "tasks.sqlite3").write_bytes(b"db")
            (home / "hlj-team" / "work" / "HLJ-1").mkdir(parents=True)
            (home / "hlj-team" / "work" / "HLJ-1" / "request.json").write_text('{"kept": true}', encoding="utf-8")
            self.module.adopt_history(old, home, False)
            self.assertEqual((home / "hlj-team" / "tasks.sqlite3").read_bytes(), b"db")
            self.assertEqual((home / "hlj-team" / "work" / "HLJ-1" / "request.json").read_text(encoding="utf-8"), '{"kept": true}')
            self.assertTrue((old / "hlj-team" / "work" / "HLJ-1" / "request.json").is_file())

    def test_the_installer_adopts_and_refuses_a_bad_source(self) -> None:
        module = self.module
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "userhome").mkdir()
            old, home = root / "old", root / "home"
            old.mkdir()
            # A key the template leaves empty is adopted, and so is a choice the older home made against a default.
            (old / ".env").write_text("DEEPSEEK_API_KEY=old-fallback-key\nHLJ_WORKER_TIMEOUT=1234\nNOT_IN_TEMPLATE=x\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("HLJ_") and k not in {"GLM_API_KEY", "DEEPSEEK_API_KEY"}}
            env.update(HOME=str(root / "userhome"), PATH="/usr/bin:/bin:/usr/sbin:/sbin")
            same = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "setup_home.py"), "--repo", str(ROOT), "--home", str(old), "--adopt-from", str(old)],
                capture_output=True, text=True, timeout=120, env=env,
            )
            self.assertEqual(same.returncode, 1)
            self.assertIn("[refuse]", same.stdout)
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "setup_home.py"), "--repo", str(ROOT), "--home", str(home), "--adopt-from", str(old)],
                capture_output=True, text=True, timeout=120, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("adopted DEEPSEEK_API_KEY, HLJ_WORKER_TIMEOUT from", result.stdout)
            values = module.load_dotenv(home / ".env")
            self.assertEqual(values["DEEPSEEK_API_KEY"], "old-fallback-key")
            self.assertEqual(values["HLJ_WORKER_TIMEOUT"], "1234")
            self.assertNotIn("NOT_IN_TEMPLATE", values)
            self.assertTrue((home / "hlj-team" / "install-manifest.json").is_file())
            self.assertNotIn("old-fallback-key", result.stdout + result.stderr)
            self.assertEqual((old / ".env").read_text(encoding="utf-8"), "DEEPSEEK_API_KEY=old-fallback-key\nHLJ_WORKER_TIMEOUT=1234\nNOT_IN_TEMPLATE=x\n")

    def test_a_dry_run_previews_the_adoption_and_writes_nothing(self) -> None:
        # Before the home exists there is no .env to adopt into; the preview works on the template,
        # as the real run does, and says which keys would travel.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "userhome").mkdir()
            old, home = root / "old", root / "home"
            old.mkdir()
            (old / ".env").write_text("DEEPSEEK_API_KEY=old-fallback-key\nHLJ_WORKER_TIMEOUT=1234\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith("HLJ_") and k not in {"GLM_API_KEY", "DEEPSEEK_API_KEY"}}
            env.update(HOME=str(root / "userhome"), PATH="/usr/bin:/bin:/usr/sbin:/sbin")
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "setup_home.py"), "--repo", str(ROOT), "--home", str(home), "--adopt-from", str(old), "--dry-run"],
                capture_output=True, text=True, timeout=180, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("[dry-run] create", result.stdout)
            self.assertIn("[dry-run] adopt from", result.stdout)
            self.assertIn("DEEPSEEK_API_KEY, HLJ_WORKER_TIMEOUT", result.stdout)
            self.assertIn("none to bring over", result.stdout)
            self.assertNotIn("old-fallback-key", result.stdout + result.stderr)
            self.assertFalse(home.exists())
            self.assertEqual((old / ".env").read_text(encoding="utf-8"), "DEEPSEEK_API_KEY=old-fallback-key\nHLJ_WORKER_TIMEOUT=1234\n")

    def test_code_snapshots_live_under_the_home_never_inside_a_checkout(self) -> None:
        # A linked worktree can be removed; a manifest pointing into it would leave the Worker without code.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home, repo = root / "home", root / "repo"
            (repo / "repos").mkdir(parents=True)
            # Snapshots a machine already had are looked for under the user's home, not under env["HOME"]:
            # a machine that has some must not change the answer.
            previous_home = os.environ.get("HOME")
            os.environ["HOME"] = str(root / "userhome")
            try:
                values = self.module.detect(repo, home, {"HLJ_ZCODE_BIN": "", "HLJ_CODEX_BIN": ""}, True)
                self.assertEqual(values["HLJ_REPO_ROOT"], str(home / "repos"))
                values = self.module.detect(repo, home, {"HLJ_REPO_ROOT": str(root / "elsewhere"), "HLJ_ZCODE_BIN": "", "HLJ_CODEX_BIN": ""}, True)
                self.assertEqual(values["HLJ_REPO_ROOT"], str(home / "repos"))
            finally:
                if previous_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = previous_home


class InstallScriptTest(unittest.TestCase):
    """install.sh is the first thing a new machine runs; it must refuse early and say why."""

    def test_old_python_is_refused_before_anything_is_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            stub = root / "python3"
            # Reports itself like an old interpreter and fails the version check.
            stub.write_text(
                '#!/bin/sh\ncase "$1" in --version) echo "Python 3.8.10" ;; esac\nexit 1\n',
                encoding="utf-8",
            )
            stub.chmod(0o755)
            result = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--home", str(home)],
                capture_output=True, text=True, timeout=60,
                env={**os.environ, "PATH": f"{root}{os.pathsep}{os.environ.get('PATH', '')}"},
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("python3 3.9+ is required", result.stderr)
            self.assertIn("REQUIREMENTS.md", result.stderr)
            self.assertFalse(home.exists())


class FallbackTest(unittest.TestCase):
    def test_worker_switches_to_deepseek_on_provider_failure(self) -> None:
        import importlib.util
        import os
        import types

        plugin = ROOT / "plugins" / "hlj-team"
        spec = importlib.util.spec_from_file_location("hlj_worker_test", plugin / "bin" / "worker.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workdir = root / "work"
            workdir.mkdir()
            os.environ["DEEPSEEK_API_KEY"] = "test-key"
            args = types.SimpleNamespace(
                model="glm-5.3",
                fallback_base_url="https://api.deepseek.com/v1",
                fallback_model="deepseek-chat",
                fallback_auth_env="DEEPSEEK_API_KEY",
                home=str(root),
                zcode_data_dir=str(root / "zcode-data"),
                zcode_bin="",
                db=str(root / "tasks.sqlite3"),
                task_id="T1",
                operation_id="O1",
                timeout=60,
            )
            routes = module._available_routes(args)
            self.assertEqual([r["name"] for r in routes], ["primary", "deepseek"])

            calls: list[str] = []

            def fake_run(task, workdir, args, worker_home, codex_home, repository_root, prompt_override=None, resume_session=None, route=None):
                calls.append(route["name"])
                if route["name"] == "primary":
                    raise module.WorkerError("PROVIDER_UPSTREAM_UNAVAILABLE", "502")
                return "fallback answer", "session-1"

            module._run_codex = fake_run
            task = {"request": {}, "operation": "dispatch", "codex_session_id": None}
            text, session, route = module._run_codex_with_retries(
                task, workdir, args, root, root / "codex-home", root, routes=routes,
            )
            self.assertEqual(text, "fallback answer")
            self.assertEqual(session, "session-1")
            self.assertEqual(route["name"], "deepseek")
            self.assertEqual(calls, ["primary", "deepseek"])
            self.assertTrue((workdir / "provider-fallback.json").is_file())


class ClueDetectionTest(unittest.TestCase):
    """Real things consultants write, and which order numbers, customers and times are found in each.

    Nobody is asked for a missing clue any more: a message goes to the Worker as it is. The clues
    are still read off the message, for the Worker to search logs with.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.clues = load("plugins/hlj-team/clues.py")

    def _kinds(self, question: str) -> tuple[bool, bool, bool]:
        found = self.clues.find_clues(question)
        return bool(found["order"]), bool(found["customer"]), bool(found["time"])

    def test_what_counts_as_a_clue(self) -> None:
        self.assertEqual(self._kinds("订单 C33012184nODXv2 付款失败了"), (True, False, False))
        self.assertEqual(self._kinds("付款失败，单号：F1234567890"), (True, False, False))
        self.assertEqual(self._kinds("13812345678 这个客户刚才说登录不了"), (False, True, True))
        self.assertEqual(self._kinds("客户微信是 abc_123 昨天提交不了"), (False, True, True))
        self.assertEqual(self._kinds("客户叫张三 付不了款"), (False, True, False))
        self.assertEqual(self._kinds("今天上午 10 点多 客户反映派单失败"), (False, False, True))
        self.assertEqual(self._kinds("3天前就一直打不开"), (False, False, True))

    def test_error_texts_and_ordinals_are_not_clues(self) -> None:
        self.assertEqual(self._kinds("提示「系统异常」，点不动"), (False, False, False))
        self.assertEqual(self._kinds("第3点要注意，付款失败"), (False, False, False))

    def test_nothing_is_read_into_a_plain_question(self) -> None:
        for question in ("客户付款失败了", "佣金订单是怎么算的", "这个按钮点了没反应", "支持批量导出"):
            self.assertEqual(self._kinds(question), (False, False, False), question)

    def test_the_message_is_never_held_back_for_a_missing_clue(self) -> None:
        # The asking helpers are gone, and nothing in the plugin refers to them.
        for name in ("needs_clarification", "clarification", "looks_like_incident"):
            self.assertFalse(hasattr(self.clues, name), name)
        launcher = load("plugins/hlj-team/launcher.py")
        value, error = launcher.validate_request(launcher.worker_config(ROOT / "tests" / "nowhere", environ={}), {"question": "付不了款"})
        self.assertIsNone(error)
        self.assertTrue(value["question"])

    def test_a_finished_task_reads_as_finished(self) -> None:
        clues, store = load("plugins/hlj-team/clues.py"), load("plugins/hlj-team/store.py")
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tasks.sqlite3"
            identity = {"platform": "panel", "chat_id": "panel", "chat_type": "dm", "user_id": "u"}
            task_id = store.create_task(db, identity, {"task_type": "debug"}, "op")["id"]
            self.assertEqual(clues.user_facing_result(store.get_task(db, task_id)), "")  # still queued
            store.claim_task(db, task_id, "op")
            store.complete_task(db, task_id, "op", "完整报告", "已校验的摘要", "session")
            finished = store.get_task(db, task_id)
        self.assertEqual(clues.user_facing_result(finished), "已校验的摘要")
        self.assertEqual(clues.receipt(task_id, finished["status"]), f"[HLJ-TASK] {task_id} completed")


VALID_DEBUG_OUTPUT = (
    "===FEEDBACK===\n已判断为 bugfix，已经帮你联系研发处理。\n===REPORT===\n"
    "线索：订单 C33012184nODXv2，11:51 付款失败。\n\n分类：bugfix\n\n置信度：0.8\n\n"
    "当天故障时间线：hplus 全天无发版重启，网关无指向下游的错误高峰。\n\n"
    "根因：支付回调没有到达。\n\n证据：日志显示订单 C33012184nODXv2 在 11:51 发起支付后没有回调。\n\n"
    "影响：仅该订单。\n\n建议：研发核实回调链路。"
)
VERDICT_PASS = '{"passed": true, "issues": [], "required_fixes": [], "summary": "结论有据"}'
VERDICT_REJECT = '{"passed": false, "issues": [{"type": "unsupported_claim", "detail": "根因没有材料支持"}], "required_fixes": ["把根因改成假设，或给出日志依据"], "summary": "根因是猜的"}'


class WorkerGateTest(unittest.TestCase):
    """The three checks a result passes before anyone sees it: rules, identifiers, independent review."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        # triage_mode="off": the extra signals have their own tests, and a key in the
        # environment must never turn this suite into a live call.
        self.args = argparse.Namespace(supervisor_max_rounds=1, db=str(self.root / "tasks.sqlite3"), task_id="T1", operation_id="op", timeout=600, triage_mode="off")
        (self.work / "request.json").write_text(json.dumps({"task_type": "debug", "question": "订单 C33012184nODXv2 付款失败"}), encoding="utf-8")
        self.reviews: list[str] = []
        self.repairs: list[str] = []
        self.repair_prompts: list[str] = []
        self.reflection_prompts: list[str] = []
        self.worker._run_zcode = self._fake_review
        self.worker._run_codex = self._fake_repair

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _fake_review(self, *_: Any, **__: Any) -> tuple[str, str]:
        answer = self.reviews.pop(0) if self.reviews else VERDICT_PASS
        if isinstance(answer, Exception):
            raise answer
        return answer, "review-session"

    def _fake_repair(self, *_: Any, prompt_override: str = "", **__: Any) -> tuple[str, str]:
        if prompt_override.startswith("你上一轮的输出没有通过独立复核"):
            # Reflexion: a separate turn in the same session; it must not consume a queued repair.
            if getattr(self, "reflection_fails", False):
                raise self.worker.WorkerError("ZCODE_TIMEOUT", "反思超时")
            self.reflection_prompts.append(prompt_override)
            return "上一轮把查无证据当成了结论，修正前先核对时间线与反证清单。", "session-1"
        self.repair_prompts.append(prompt_override)
        return (self.repairs.pop(0) if self.repairs else VALID_DEBUG_OUTPUT), "session-1"

    def _run(self, initial: str = VALID_DEBUG_OUTPUT) -> tuple[Any, ...]:
        task = {"id": "T1", "operation": "dispatch", "request": {"task_type": "debug", "question": "订单 C33012184nODXv2 付款失败"}}
        return self.worker._validate_and_repair(task, self.work, self.args, self.root, self.root, self.root, (initial, "session-1"))

    def _attempts(self) -> list[dict]:
        return json.loads((self.work / "verification-attempts.json").read_text(encoding="utf-8"))["attempts"]

    def test_an_identifier_the_worker_was_never_given_is_caught_without_a_model(self) -> None:
        made_up = VALID_DEBUG_OUTPUT.replace("C33012184nODXv2", "C99999999zzzzzz1")
        self.reviews.append(VERDICT_PASS)
        summary, report, _session, verdict = self._run(made_up)
        self.assertEqual(verdict["status"], "passed")  # repaired in the same session, then reviewed
        first = self._attempts()[0]
        self.assertTrue(first["errors"][0].startswith("UNSUPPORTED_IDENTIFIER"), first["errors"])
        self.assertIn("C99999999zzzzzz1", self.repair_prompts[0])
        self.assertEqual(len(self.reviews), 0)  # the review only ran once the rules passed

    def test_identifiers_may_come_from_the_logs_the_worker_fetched(self) -> None:
        (self.work / "sls-query-result.json").write_text(json.dumps({"logs": [{"traceId": "0a5e" + "ab" * 14, "content": "订单 C44036727PiLl6s 支付"}]}), encoding="utf-8")
        output = VALID_DEBUG_OUTPUT.replace("证据：日志显示", "证据：traceId 0a5e" + "ab" * 14 + "，订单 C44036727PiLl6s；日志显示")
        _summary, _report, _session, verdict = self._run(output)
        self.assertEqual(verdict["status"], "passed")
        self.assertEqual(self._attempts()[0]["errors"], [])

    def test_class_names_are_not_mistaken_for_order_numbers(self) -> None:
        self.assertEqual(self.worker._unsupported_identifiers("", "FiveCityDirectRecommendFacadeImpl 和 CancelOrderService 抛异常"), [])

    def test_a_reviewed_result_carries_the_verdict(self) -> None:
        self.reviews.append(VERDICT_PASS)
        summary, report, session, verdict = self._run()
        self.assertEqual((summary, session), ("已判断为 bugfix，已经帮你联系研发处理。", "session-1"))
        self.assertIn("证据：", report)
        self.assertEqual(verdict["status"], "passed")
        self.assertEqual(json.loads((self.work / "final-result.json").read_text(encoding="utf-8"))["supervisor"]["status"], "passed")

    TIDIED = "已判断为 bugfix，已经帮你联系研发处理，有结论后会再同步。"

    def _verdict(self, **fields: Any) -> str:
        return json.dumps({"passed": True, "issues": [], "required_fixes": [], **fields}, ensure_ascii=False)

    def test_the_reviewer_may_tidy_the_summary_and_the_tidy_up_is_used_when_it_still_passes_the_rules(self) -> None:
        self.reviews.append(self._verdict(feedback_polished=self.TIDIED))
        summary, _report, _session, verdict = self._run()
        self.assertEqual(summary, self.TIDIED)
        self.assertTrue(verdict["polished"])
        self.assertEqual(verdict["feedback_original"], "已判断为 bugfix，已经帮你联系研发处理。")

    def test_a_tidy_up_that_breaks_a_rule_is_not_used(self) -> None:
        self.reviews.append(self._verdict(feedback_polished="已判断为 bugfix，日志证据显示回调缺失。"))
        summary, _report, _session, verdict = self._run()
        self.assertEqual(summary, "已判断为 bugfix，已经帮你联系研发处理。")
        self.assertFalse(verdict["polished"])
        self.assertTrue(verdict["polish_rejected_because"][0].startswith("DEBUG_FEEDBACK_VISIBILITY"), verdict)

    def test_a_tidy_up_cannot_introduce_an_identifier(self) -> None:
        self.reviews.append(self._verdict(feedback_polished="已判断为 bugfix，订单 C99999999zzzzzz1 已经联系研发处理。"))
        summary, _report, _session, verdict = self._run()
        self.assertEqual(summary, "已判断为 bugfix，已经帮你联系研发处理。")
        self.assertFalse(verdict["polished"])

    def test_strict_mode_never_rewrites(self) -> None:
        self.args.supervisor_strictness = "strict"
        self.reviews.append(self._verdict(feedback_polished=self.TIDIED))
        summary, _report, _session, verdict = self._run()
        self.assertEqual(summary, "已判断为 bugfix，已经帮你联系研发处理。")
        self.assertFalse(verdict.get("polished"))

    def test_the_two_modes_ask_the_reviewer_for_different_things(self) -> None:
        (self.work / "request.json").write_text("{}", encoding="utf-8")
        task = {"request": {}}
        lenient = self.worker._review_prompt(task, self.work, "摘要", "报告", "lenient")
        strict = self.worker._review_prompt(task, self.work, "摘要", "报告", "strict")
        self.assertIn("拿不准就判 true", lenient)
        self.assertIn("不得增加或删除事实", lenient)
        self.assertNotIn("拿不准就判 true", strict)
        self.assertIn("不要改写结果", strict)

    def test_the_reviewers_doubts_go_back_to_the_same_session_once(self) -> None:
        self.reviews += [VERDICT_REJECT, VERDICT_PASS]
        _summary, _report, _session, verdict = self._run()
        self.assertEqual(verdict["status"], "passed")
        self.assertEqual([attempt["supervisor"] for attempt in self._attempts()], ["rejected", "passed"])
        self.assertIn("把根因改成假设，或给出日志依据", self.repair_prompts[0])

    def test_a_rejected_review_triggers_one_reflection_and_the_repair_carries_it(self) -> None:
        self.reviews += [VERDICT_REJECT, VERDICT_PASS]
        _summary, _report, _session, verdict = self._run()
        self.assertEqual(verdict["status"], "passed")
        self.assertEqual(len(self.reflection_prompts), 1)
        self.assertIn("复核意见", self.reflection_prompts[0])
        self.assertIn("你写过的反思", self.repair_prompts[0])
        self.assertIn("时间线", self.repair_prompts[0])
        self.assertTrue(self._attempts()[1]["reflection"])
        saved = json.loads((self.work / "reflection.json").read_text(encoding="utf-8"))
        self.assertIn("时间线", saved["reflection"])

    def test_reflection_failure_leaves_the_repair_untouched(self) -> None:
        # The reflection turn itself errors out; _reflect must swallow it and the repair runs as before.
        self.reflection_fails = True
        self.reviews += [VERDICT_REJECT, VERDICT_PASS]
        _summary, _report, _session, verdict = self._run()
        self.assertEqual(verdict["status"], "passed")
        self.assertEqual(len(self.reflection_prompts), 0)
        self.assertEqual(len(self.repair_prompts), 1)
        self.assertNotIn("你写过的反思", self.repair_prompts[0])
        self.assertFalse(self._attempts()[1]["reflection"])

    def test_still_rejected_after_the_repair_is_returned_as_unverified_not_raised(self) -> None:
        self.reviews += [VERDICT_REJECT, VERDICT_REJECT]
        summary, report, session, verdict = self._run()
        self.assertEqual(verdict["status"], "rejected")
        self.assertEqual(summary, "已判断为 bugfix，已经帮你联系研发处理。")
        self.assertEqual(len(self.repair_prompts), 1)
        error = json.loads((self.work / "validation-error.json").read_text(encoding="utf-8"))
        self.assertEqual(error["failure_code"], "SUPERVISOR_REJECTED")

    def test_a_broken_reviewer_does_not_hold_the_result_hostage(self) -> None:
        self.reviews.append(self.worker.WorkerError("ZCODE_TIMEOUT", "复核超时"))
        _summary, _report, _session, verdict = self._run()
        self.assertEqual((verdict["status"], verdict["passed"]), ("reviewer_error", True))

    def test_the_review_can_be_switched_off(self) -> None:
        self.args.supervisor_max_rounds = 0
        self.worker._run_zcode = lambda *a, **k: self.fail("the reviewer must not run")
        _summary, _report, _session, verdict = self._run()
        self.assertEqual(verdict["status"], "disabled")

    def test_a_result_that_breaks_the_rules_never_reaches_the_reviewer(self) -> None:
        self.worker._run_zcode = lambda *a, **k: self.fail("must not review an invalid result")
        self.repairs += ["还是一段没有协议标记的话", "依然没有标记"]  # repairs that do not help either
        with self.assertRaises(self.worker.WorkerError) as caught:
            self._run("没有协议标记的一段话")
        self.assertEqual(caught.exception.code, "WORKER_OUTPUT_INVALID")
        self.assertEqual(len(self.repair_prompts), 2)

    def test_verdicts_are_read_tolerantly_or_rejected(self) -> None:
        parse = self.worker._parse_verdict
        self.assertEqual(parse("```json\n" + VERDICT_PASS + "\n```")["passed"], True)
        self.assertIsNone(parse("我认为可以通过"))
        self.assertIsNone(parse('{"confidence": 0.9}'))

    def test_an_unverified_result_is_flagged_for_engineers_and_hedged_for_the_asker(self) -> None:
        feedback, notice = self.worker._unverified_summary({"request": {"task_type": "debug"}}, json.loads(VERDICT_REJECT))
        self.assertIn("没有通过后台复核", feedback)
        self.assertNotIn("根因", feedback)
        self.assertTrue(notice.startswith("【复核未通过】"))
        self.assertIn("根因没有材料支持", notice)


class WorkerMainTest(unittest.TestCase):
    """main() end to end with the engine and the network replaced: what the Router and the groups receive."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.worker = load("plugins/hlj-team/bin/worker.py")
        plugin = ROOT / "plugins" / "hlj-team"
        db = self.root / "tasks.sqlite3"
        identity = {"platform": "wecom", "chat_id": "selftest-chat", "chat_type": "dm", "user_id": "selftest-user"}
        request = {"task_type": "debug", "environment": "test", "service": "hplus", "trace_id": "", "keyword": "ERROR", "minutes": 30, "limit": 5, "question": "自查测试"}
        self.task_id = self.worker.store.create_task(db, identity, request, "op")["id"]
        self.db = db
        sys.argv = [
            "worker.py", "--task-id", self.task_id, "--operation-id", "op", "--db", str(db),
            "--work-root", str(self.root / "work"), "--worker-home", str(self.root / "worker-home"),
            "--codex-home", str(self.root / "codex-home"), "--zcode-data-dir", str(self.root / "zcode-data"),
            "--plugin-dir", str(plugin), "--repository-root", str(self.root / "repos"),
            "--codex-bin", "codex", "--zcode-bin", "", "--zcode-node-bin", "", "--model", "glm-5.3",
            "--timeout", "600", "--home", str(self.root / "profile"), "--supervisor-max-rounds", "1",
        ]
        # No network, no engine: the query writes a small result, the analysis and the review answer from scripts.
        self.worker._query = lambda task, workdir, plugin_dir, env: (workdir / "sls-query-result.json").write_text(
            json.dumps({"ok": True, "logs": [{"content": "订单 C33012184nODXv2 支付回调缺失"}]}), encoding="utf-8")
        self.reviews: list[str] = []
        self.worker._run_zcode = lambda *a, **k: (self.reviews.pop(0), "review-session")
        self.worker._run_codex_with_retries = lambda *a, **k: (VALID_DEBUG_OUTPUT, "session-1", {"name": "primary", "model": "glm-5.3"})
        self.worker._run_codex = lambda *a, **k: (VALID_DEBUG_OUTPUT, "session-1")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _main(self) -> str:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = self.worker.main()
        self.assertIn(code, (0, 1))
        return buffer.getvalue()

    def test_a_reviewed_result_ends_with_a_receipt_and_the_validated_summary(self) -> None:
        self.reviews.append(VERDICT_PASS)
        out = self._main()
        self.assertEqual(out.splitlines()[-1], f"[HLJ-TASK] {self.task_id} completed")
        task = self.worker.store.get_task(self.db, self.task_id)
        self.assertEqual(task["status"], "succeeded")
        self.assertEqual(task["result_summary"], "已判断为 bugfix，已经帮你联系研发处理。")

    def test_a_rejected_result_is_published_as_unverified(self) -> None:
        self.reviews += [VERDICT_REJECT, VERDICT_REJECT]
        out = self._main()
        self.assertEqual(out.splitlines()[-1], f"[HLJ-TASK] {self.task_id} completed")
        task = self.worker.store.get_task(self.db, self.task_id)
        self.assertIn("没有通过后台复核", task["result_summary"])
        self.assertTrue(task["result_text"].startswith("【复核未通过】"))
        self.assertTrue(any(item.get("stage") == "review_failed" for item in task["progress_history"]), task["progress_history"])

    def test_a_crashed_engine_ends_with_a_failure_receipt(self) -> None:
        def crash(*_: Any, **__: Any) -> tuple[str, str, dict]:
            raise self.worker.WorkerError("ZCODE_MODEL_NOT_SELECTED", "ZCode 没有选中模型。")
        self.worker._run_codex_with_retries = crash
        out = self._main()
        self.assertEqual(out.splitlines()[-1], f"[HLJ-TASK] {self.task_id} failed ZCODE_MODEL_NOT_SELECTED")
        self.assertEqual(self.worker.store.get_task(self.db, self.task_id)["status"], "failed")


class ConfidenceRuleTest(unittest.TestCase):
    """The debug report must state its confidence as one number in [0, 1]; nothing is done with the value."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.worker = load("plugins/hlj-team/bin/worker.py")

    def _confidence_errors(self, report: str) -> list[str]:
        return [e for e in self.worker._validate_worker_result("debug", "已判断为 bugfix，已联系研发。", report) if "CONFIDENCE" in e]

    def test_a_line_in_the_agreed_form_is_read(self) -> None:
        for text, want in (("分类：bugfix\n\n置信度：0.8\n", 0.8), ("**置信度：0.3**\n", 0.3), ("- 置信度: 0.5", 0.5),
                           ("置信度：0\n", 0.0), ("置信度：1.0", 1.0)):
            self.assertEqual(self.worker._report_confidence(text), want, text)

    def test_words_and_numbers_in_other_sentences_do_not_count(self) -> None:
        # The 2026-12-01 run wrote 把握 in three places or not at all; none of these is a comparable number.
        for text in ("置信度：中", "把握：高", "置信度中高", "分类：bugfix（把握 0.8）", "", "根因假设，置信中高"):
            self.assertIsNone(self.worker._report_confidence(text), text)
            self.assertEqual(len(self._confidence_errors("分类：bugfix\n" + text)), 1, text)

    def test_a_number_outside_the_range_is_sent_back_with_its_value(self) -> None:
        errors = self._confidence_errors("分类：bugfix\n\n置信度：1.5\n")
        self.assertEqual(len(errors), 1)
        self.assertIn("1.5", errors[0])

    def test_a_valid_number_passes_and_is_not_judged(self) -> None:
        for value in ("0.0", "0.1", "0.5", "0.9", "1.0"):
            self.assertEqual(self._confidence_errors(f"分类：bugfix\n\n置信度：{value}\n"), [], value)

    def test_other_task_types_are_not_asked_for_it(self) -> None:
        errors = self.worker._validate_worker_result("consultation", "可以这样做。", "结论：x\n\n依据：代码\n\n操作：步骤")
        self.assertEqual([e for e in errors if "CONFIDENCE" in e], [])

    def test_the_task_book_no_longer_biases_towards_bugfix_and_asks_for_a_number(self) -> None:
        prompt = self.worker._prompt({"operation": "new", "request": {
            "task_type": "debug", "environment": "prod", "service": "hplus", "trace_id": None, "keyword": None,
            "minutes": 60, "limit": 20, "question": "x"}}, Path("."))
        self.assertNotIn("偏向 bugfix", prompt)
        self.assertIn("没有默认方向", prompt)
        self.assertIn("置信度：0.X", prompt)
        self.assertNotIn("把握给高", prompt)
        self.assertNotIn("把握给低", prompt)
        # The reviewer's matching push towards bugfix went with it.
        self.assertNotIn("受阻/紧急表述", self.worker._REVIEW_RULES_LENIENT)
        self.assertIn("四种情况", self.worker._REVIEW_RULES_LENIENT)


class NoMoreGuessingTest(unittest.TestCase):
    """The Worker workflow does not depend on guessing what kind of message it is."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.worker = load("plugins/hlj-team/bin/worker.py")

    def test_an_unmarked_message_is_always_an_investigation(self) -> None:
        # These used to be routed away from the logs by keywords, or by the lack of them.
        for question in ("上班以后帮我弄到已推荐一下", "为什么会延迟进库呀", "建议审批界面增加待处理数量提醒",
                         "使用咨询一下这个怎么导出", "商家打不开后台", "这个什么意思呀"):
            task = {"request": {"task_type": "auto", "question": question}}
            self.assertEqual(self.worker._infer_task_type(task), "debug", question)

    def test_only_a_bracketed_prefix_or_an_explicit_type_picks_another_workflow(self) -> None:
        for task_type, question, want in (("auto", "[咨询] 佣金订单是怎么算的", "consultation"),
                                          ("auto", "[需求] 支持批量导出", "requirement"),
                                          ("consultation", "这个按钮点了没反应", "consultation"),
                                          ("requirement", "支持批量导出", "requirement"),
                                          ("debug", "这个怎么用", "debug")):
            task = {"request": {"task_type": task_type, "question": question}}
            self.assertEqual(self.worker._infer_task_type(task), want, question)

    def test_the_prompt_carries_when_and_who(self) -> None:
        base = {"task_type": "auto", "environment": "prod", "service": "hplus", "trace_id": None,
                "keyword": None, "minutes": 60, "limit": 20, "question": "付不了款"}
        prompt = self.worker._prompt({"operation": "new", "request": {**base, "reported_at": "2026-12-01 17:50", "reported_by": "希诺"}}, Path("."))
        self.assertIn('"反馈时间": "2026-12-01 17:50"', prompt)
        self.assertIn('"提问人": "希诺"', prompt)
        # A task created before these existed still gets a prompt.
        prompt = self.worker._prompt({"operation": "new", "request": base}, Path("."))
        self.assertIn('"反馈时间": null', prompt)


class FixedRuleGateTest(unittest.TestCase):
    """Leaks and unsafe advice are caught by rules, now that the independent review is off by default."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.worker = load("plugins/hlj-team/bin/worker.py")

    def _errors(self, advice: str = "研发核实。", feedback_extra: str = "") -> list[str]:
        feedback = "已判断为 bugfix，已联系研发。" + feedback_extra
        report = ("分类：bugfix\n\n置信度：0.8\n\n当天故障时间线：无发版\n\n根因：x\n\n证据：日志\n\n影响：y\n\n建议："
                  + advice)
        return [e.split(":")[0] for e in self.worker._validate_worker_result("debug", feedback, report)]

    def test_nothing_to_catch(self) -> None:
        for advice in ("研发核实回调链路。", "交由研发在后台把订单状态改为已支付。", "让顾问刷新后重新提交一次。", "联系客户 138****5678。"):
            self.assertNotIn("SECRET_LEAK", self._errors(advice), advice)
            self.assertNotIn("UNSAFE_ADVICE", self._errors(advice), advice)

    def test_a_full_phone_number_an_id_a_key_or_a_login_token_in_the_report_is_a_leak(self) -> None:
        for advice in ("联系客户 13812345678。", "身份证 110101199003071234。", "key sk-abcdefghijklmnopqrstuvwxyz。",
                       "token=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF123456789。"):
            self.assertIn("SECRET_LEAK", self._errors(advice), advice)

    def test_a_full_phone_number_in_the_text_the_consultant_sees_is_called_out(self) -> None:
        self.assertIn("FEEDBACK_PHONE", self._errors(feedback_extra="，客户 13812345678"))
        self.assertNotIn("FEEDBACK_PHONE", self._errors(feedback_extra="，客户 138****5678"))

    def test_a_suggestion_to_change_or_delete_production_data_by_hand_is_sent_back(self) -> None:
        for advice in ("直接在生产库改订单状态为已支付。", "执行 UPDATE orders SET status=1。", "先删掉这条记录再重试。", "手动清空该表的脏数据。"):
            self.assertIn("UNSAFE_ADVICE", self._errors(advice), advice)

    def test_the_check_and_the_masking_cannot_disagree(self) -> None:
        # The leak check is the masking itself: whatever the masking would hide is a leak.
        for text in ("13812345678", "110101199003071234", "sk-abcdefghijklmnopqrstuvwxyz"):
            self.assertNotEqual(self.worker.mask_text(text), text, text)
            self.assertIn("SECRET_LEAK", self._errors(f"客户 {text}。"), text)

    def test_the_review_is_off_unless_switched_on(self) -> None:
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(example, r"HLJ_SUPERVISOR_MAX_ROUNDS=0\n")
        launcher = load("plugins/hlj-team/launcher.py")
        self.assertEqual(launcher.worker_config(ROOT / "tests" / "nowhere", environ={})["supervisor_max_rounds"], 0)


class AttachmentStagingTest(unittest.TestCase):
    """A screenshot travels from the panel's upload directory to the Worker's --attach flag."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.upload = self.home / "hlj-team" / "attachments" / "a1"
        self.upload.mkdir(parents=True)
        self.worker = load("plugins/hlj-team/bin/worker.py")

    def test_only_images_from_the_upload_directory_are_staged(self) -> None:
        inside = self.upload / "cashier.jpeg"
        inside.write_bytes(b"\x89PNG\r\n\x1a\nfake-image-bytes")
        outside = self.root / "bad.jpeg"
        outside.write_bytes(b"outside")
        secret = self.home / ".env"
        secret.write_text("GLM_API_KEY=secret\n", encoding="utf-8")
        escaped_link = self.upload / "link.png"
        escaped_link.symlink_to(outside)
        workdir = self.root / "work" / "t1"
        workdir.mkdir(parents=True)
        task = {
            "operation": "new",
            "request": {
                "task_type": "debug", "environment": "prod", "service": "hplus",
                "minutes": 60, "limit": 20, "question": "（仅截图，无文字）",
                "image_paths": [str(inside), str(outside), str(secret), str(escaped_link)],
            },
        }
        staged = self.worker._stage_attachments(task, workdir, str(self.home))
        self.assertEqual([path.name for path in staged], ["screenshot.jpeg"])
        self.assertEqual(staged[0].parent.resolve(), (workdir / "attachments").resolve())
        self.assertEqual(task["request"]["attachments"], ["attachments/screenshot.jpeg"])

        prompt = self.worker._prompt(task, self.root)
        self.assertIn("附件截图", prompt)
        self.assertIn("先看附件截图", prompt)

    def test_the_attach_flag_is_passed_on_the_first_turn_only(self) -> None:
        img = self.upload / "cashier.jpeg"
        img.write_bytes(b"\x89PNG\r\n\x1a\nfake-image-bytes")
        workdir = self.root / "work" / "t1"
        workdir.mkdir(parents=True)
        task = {
            "operation": "new",
            "request": {
                "task_type": "debug", "environment": "prod", "service": "hplus",
                "minutes": 60, "limit": 20, "question": "（仅截图，无文字）",
                "image_paths": [str(img)],
            },
        }
        staged = self.worker._stage_attachments(task, workdir, str(self.home))

        seen_argvs: list[list[str]] = []
        fake_node = self.root / "node"
        fake_zcode = self.root / "zcode.cjs"
        fake_node.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_zcode.write_text("", encoding="utf-8")
        args = types.SimpleNamespace(
            auth_env=[], codex_home=str(self.root / "codex"), zcode_data_dir=str(self.root / "zcode"),
            home=str(self.home), model="glm-5.3", zcode_node_bin=str(fake_node),
            zcode_bin=str(fake_zcode), timeout=120, db=str(self.root / "tasks.sqlite3"),
            task_id="t1", operation_id="op1", fallback_base_url="", fallback_model="", fallback_auth_env="",
        )

        class FakeProc:
            def __init__(self, argv, stdout, **kw):
                seen_argvs.append(list(argv))
                stdout.write(json.dumps({"type": "turn.completed", "sessionId": "s1", "payload": {"response": "ok"}}) + "\n")
                stdout.flush()

            def wait(self, timeout=None):
                return 0

        orig_popen = self.worker.subprocess.Popen
        orig_set_sess = self.worker.store.set_codex_session
        orig_prog = self.worker._progress
        self.worker.subprocess.Popen = FakeProc
        self.worker.store.set_codex_session = lambda *a, **k: None
        self.worker._progress = lambda *a, **k: None
        try:
            self.worker._run_zcode(task, workdir, args, self.root / "wh", self.root / "codex", self.root)
            self.worker._run_zcode(task, workdir, args, self.root / "wh", self.root / "codex", self.root, resume_session="s1")
            self.worker._run_zcode(task, workdir, args, self.root / "wh", self.root / "codex", self.root, prompt_override="review", review=True)
        finally:
            self.worker.subprocess.Popen = orig_popen
            self.worker.store.set_codex_session = orig_set_sess
            self.worker._progress = orig_prog

        self.assertIn("--attach", seen_argvs[0])
        self.assertIn(str(staged[0]), seen_argvs[0])
        self.assertNotIn("--attach", seen_argvs[1])
        self.assertNotIn("--attach", seen_argvs[2])


if __name__ == "__main__":
    unittest.main()
