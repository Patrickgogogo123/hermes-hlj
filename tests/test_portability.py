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

    def test_config_template_keeps_placeholders(self) -> None:
        text = (ROOT / "config" / "config.yaml.tpl").read_text(encoding="utf-8")
        for placeholder in (
            "@HLJ_REPO_ROOT@",
            "@HLJ_CODEX_BIN@",
            "@HLJ_ZCODE_BIN@",
            "@HLJ_ZCODE_NODE_BIN@",
            "@HLJ_HERMES_BIN@",
        ):
            self.assertIn(placeholder, text)
        self.assertNotIn("43." + "98." + "178." + "166", text)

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
            # Nothing at all. Probing a hermes binary used to make Hermes
            # provision the target profile here (hundreds of MB), which is why
            # this test took 95 seconds and raced its own cleanup on a Mac
            # that has Hermes.
            self.assertFalse(home.exists(), sorted(p.name for p in home.iterdir()) if home.exists() else "")


class InstallerProbeTest(unittest.TestCase):
    """Probing a hermes binary must stay cheap and must not outlive its timeout."""

    def test_timed_out_probe_kills_its_children(self) -> None:
        module = load("scripts/setup_home.py")
        module.PROBE_TIMEOUT_SECONDS = 1
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pid_file = root / "grandchild.pid"
            stub = root / "hermes"
            # A launcher that starts a long-lived child of its own, then hangs.
            stub.write_text(
                "#!/bin/sh\nsleep 60 &\necho $! > \"" + str(pid_file) + "\"\nsleep 60\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)
            started = time.monotonic()
            self.assertFalse(module.works(str(stub), ["plugins", "list"], None))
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

    def test_only_an_install_probes_hermes_and_it_does_so_in_the_target(self) -> None:
        module = load("scripts/setup_home.py")
        calls = []
        module.first_working = lambda candidates, args, home=None: calls.append((tuple(args), home)) or ""
        env = {"HLJ_HERMES_BIN": "/nonexistent/hermes"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target = root / "target"
            stub = root / "hermes"
            stub.write_text("", encoding="utf-8")
            env = {"HLJ_HERMES_BIN": str(stub)}
            # A dry run executes nothing for hermes: `plugins list` makes
            # Hermes provision the profile it is given.
            detected = module.detect(root, target, env, dry_run=True)
            self.assertEqual(detected["HLJ_HERMES_BIN"], str(stub))
            self.assertEqual({args for args, _ in calls}, {("--version",)})
            # An install has to probe in the profile being installed: the pm
            # launcher refuses a profile it has not provisioned, the venv
            # binary works in any, so only the target tells them apart.
            module.detect(root, target, env)
            self.assertEqual(calls[-1], (("plugins", "list"), target))

    def test_engine_line_says_none_when_nothing_was_detected(self) -> None:
        module = load("scripts/setup_home.py")
        self.assertIn("[engine] none", module.engine_line("codex", ""))
        self.assertEqual(module.engine_line("codex", "/usr/bin/codex"), "[engine] codex")
        self.assertEqual(module.engine_line("zcode", ""), "[engine] zcode")


class DoctorTest(unittest.TestCase):
    def test_empty_config_values_do_not_read_the_next_line(self) -> None:
        module = load("scripts/doctor.py")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(
                "        worker:\n"
                "          codex_bin: \n"
                "          # a comment between empty values\n"
                "          zcode_bin: \n"
                "          zcode_node_bin: \n"
                "          zcode_data_dir: /x/zcode-data\n"
                "          hermes_bin: \n"
                "        response_policy: {}\n",
                encoding="utf-8",
            )
            values = module.config_values(path)
        self.assertEqual(values["codex_bin"], "")
        self.assertEqual(values["zcode_bin"], "")
        self.assertEqual(values["zcode_node_bin"], "")
        self.assertEqual(values["hermes_bin"], "")
        # Not a key doctor reads; it must not leak into a neighbouring value.
        self.assertNotIn("zcode_data_dir", values)
        self.assertNotIn("/x/zcode-data", values.values())
        self.assertNotIn("repository_root", values)

    def test_query_key_check_follows_the_key_file(self) -> None:
        module = load("scripts/doctor.py")
        helper_name = Path("plugins") / "hlj-team" / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_key.py"
        fake_key = "ab" * 32  # the right shape, not a real key
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp).resolve()
            helper = fake_home / "plugins" / "hlj-team" / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_key.py"
            helper.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / helper_name, helper)
            previous_home = os.environ.get("HOME")
            previous_key = os.environ.pop("AGENT_SCOPE_SLS_API_KEY", None)
            os.environ["HOME"] = str(fake_home)
            try:
                status, detail = module.query_key_status(fake_home)
                self.assertEqual(status, "FAIL")
                self.assertIn("import", detail)
                self.assertNotIn(fake_key, detail)
                key_dir = fake_home / ".config" / "hlj-ai-agents"
                key_dir.mkdir(parents=True, mode=0o700)
                key_dir.chmod(0o700)
                key_file = key_dir / "agent-scope-sls-key"
                key_file.write_text(fake_key + "\n", encoding="ascii")
                key_file.chmod(0o600)
                status, detail = module.query_key_status(fake_home)
                self.assertEqual(status, "PASS")
                self.assertNotIn(fake_key, detail)
            finally:
                if previous_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = previous_home
                if previous_key is not None:
                    os.environ["AGENT_SCOPE_SLS_API_KEY"] = previous_key

    def test_roster_check_reads_the_install_manifest(self) -> None:
        module = load("scripts/doctor.py")
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self.assertIsNone(module.placeholder_parts(home))  # nothing installed
            (home / "hlj-team").mkdir()
            manifest = home / "hlj-team" / "install-manifest.json"
            manifest.write_text("{}", encoding="utf-8")
            self.assertIsNone(module.placeholder_parts(home))  # install predates the check
            manifest.write_text('{"placeholder_parts": ["response_policy"]}', encoding="utf-8")
            self.assertEqual(module.placeholder_parts(home), ["response_policy"])
            manifest.write_text('{"placeholder_parts": []}', encoding="utf-8")
            self.assertEqual(module.placeholder_parts(home), [])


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
            module._validated_auth_env(["GLM_API_KEY", "deepseek_api_key", "PATH", "HERMES_HOME", "HLJ_HPLUS_TOKEN", "GLM_API_KEY", "NOT_A_NAME "]),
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


class PrivatePartsTest(unittest.TestCase):
    """The roster and WeCom IDs are not in the repository; the installer splices them back in."""

    @staticmethod
    def _repo(root: Path) -> tuple[Path, Path, types.ModuleType]:
        module = load("scripts/setup_home.py")
        repo = root / "repo"
        parts = repo / "config" / "private"
        parts.mkdir(parents=True)
        template = repo / "config" / "config.yaml.tpl"
        template.write_text(
            "plugins:\n  entries:\n    hlj-team:\n      settings:\n        response_policy:\n"
            "          @HLJ_INCLUDE response_policy@\n"
            "platforms:\n  wecom:\n    home_channel:\n"
            "      @HLJ_INCLUDE home_channel@\n",
            encoding="utf-8",
        )
        (parts / "response_policy.example.yaml").write_text("# example\nfull_answer_user_ids:\n  - wo-EXAMPLE\n", encoding="utf-8")
        (parts / "home_channel.example.yaml").write_text("platform: wecom\nchat_id: wr-EXAMPLE\n", encoding="utf-8")
        return repo, template, module

    def test_parts_land_under_their_marker(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, template, module = self._repo(Path(tmp).resolve())
            text, leftovers = module.render_template(template, repo, {})
            self.assertEqual(leftovers, [])
            self.assertIn("        response_policy:\n          # example\n          full_answer_user_ids:\n            - wo-EXAMPLE\n", text)
            self.assertIn("    home_channel:\n      platform: wecom\n      chat_id: wr-EXAMPLE\n", text)

    def test_a_fresh_clone_previews_from_the_examples_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, template, module = self._repo(Path(tmp).resolve())
            names = module.include_names(template)
            self.assertEqual(names, ["response_policy", "home_channel"])
            # Rendering is a preview: it falls back to the examples and creates no file.
            module.render_template(template, repo, {})
            self.assertEqual(
                sorted(p.name for p in (repo / "config" / "private").iterdir()),
                ["home_channel.example.yaml", "response_policy.example.yaml"],
            )
            module.ensure_private_parts(repo, names)
            self.assertEqual(module.placeholder_parts(repo, names), ["response_policy", "home_channel"])

    def test_private_values_win_and_editing_them_changes_the_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, template, module = self._repo(Path(tmp).resolve())
            names = module.include_names(template)
            module.ensure_private_parts(repo, names)
            before = module.config_fingerprint(repo, template, names)
            (repo / "config" / "private" / "response_policy.yaml").write_text(
                "full_answer_user_ids:\n  - wo-SOMEONE-ELSE\n", encoding="utf-8")
            text, _ = module.render_template(template, repo, {})
            self.assertIn("            - wo-SOMEONE-ELSE\n", text)
            self.assertNotIn("wo-EXAMPLE", text.split("home_channel:")[0])
            self.assertEqual(module.placeholder_parts(repo, names), ["home_channel"])
            self.assertNotEqual(module.config_fingerprint(repo, template, names), before)

    def test_the_repository_holds_no_wecom_ids(self) -> None:
        module = load("scripts/setup_home.py")
        for name in module.include_names(ROOT / "config" / "config.yaml.tpl"):
            self.assertTrue((ROOT / "config" / "private" / f"{name}.example.yaml").is_file(), f"config/private/{name}.example.yaml is missing")
        # config/private/<name>.yaml is gitignored and may sit in a checkout with
        # the real values; everything else must be free of WeCom IDs.
        id_pattern = re.compile(r"\b[wr]o[A-Za-z0-9]{18,}\b")
        for path in files():
            if path.parent == ROOT / "config" / "private" and path.name.endswith(".yaml"):
                continue
            self.assertIsNone(id_pattern.search(path.read_text(encoding="utf-8", errors="ignore")), f"WeCom ID in {path.relative_to(ROOT)}")


class EnvSeedTest(unittest.TestCase):
    """A .env written by the Hermes installer must still receive this project's keys."""

    @classmethod
    def setUpClass(cls) -> None:
        # The installer writes into its --repo (config/private/*.yaml), so the tests
        # run it against a copy and leave the checkout alone.
        cls.repo = Path(tempfile.mkdtemp()) / "repo"
        shutil.copytree(ROOT, cls.repo, ignore=shutil.ignore_patterns(".git", "tests", "__pycache__"))

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.repo.parent, ignore_errors=True)

    @classmethod
    def _install(cls, root: Path, *extra: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        # Stock PATH and a throwaway HOME: no hermes binary is visible, so the
        # installer cannot start provisioning the profile.
        fake_home = root / "userhome"
        fake_home.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HLJ_") and k not in {"GLM_API_KEY", "DEEPSEEK_API_KEY"}}
        env.update(HOME=str(fake_home), PATH="/usr/bin:/bin:/usr/sbin:/sbin")
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "setup_home.py"),
             "--repo", str(cls.repo), "--home", str(root / "home"), *extra],
            capture_output=True, text=True, timeout=120, env=env,
        )

    def test_a_changed_binary_reaches_the_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name in ("node-a", "node-b"):
                (root / name).write_text("#!/bin/sh\necho v26.0.0\n", encoding="utf-8")
                (root / name).chmod(0o755)
            config = root / "home" / "config.yaml"

            def backups() -> list[Path]:
                return sorted(config.parent.glob("config.yaml.bak.*"))

            first = self._install(root, env_extra={"HLJ_ZCODE_NODE_BIN": str(root / "node-a")})
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn(f"zcode_node_bin: {root / 'node-a'}\n", config.read_text(encoding="utf-8"))
            # Same detection again: the rendered config is left alone.
            self.assertEqual(self._install(root, env_extra={"HLJ_ZCODE_NODE_BIN": str(root / "node-a")}).returncode, 0)
            self.assertEqual(backups(), [])
            # A different Node: re-rendered, previous copy kept.
            second = self._install(root, env_extra={"HLJ_ZCODE_NODE_BIN": str(root / "node-b")})
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn(f"zcode_node_bin: {root / 'node-b'}\n", config.read_text(encoding="utf-8"))
            self.assertEqual(len(backups()), 1)
            self.assertIn("[update]", second.stdout)

    @staticmethod
    def _module() -> types.ModuleType:
        return load("scripts/setup_home.py")

    def test_keys_missing_from_an_existing_env_are_added(self) -> None:
        module = self._module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            env_file = root / "home" / ".env"
            env_file.parent.mkdir()
            # What the Hermes installer leaves behind: its own keys, none of ours.
            env_file.write_text("# written by the hermes installer\nOPENAI_API_KEY=\nHLJ_ROUTER_MODEL=my-own-model\n", encoding="utf-8")
            result = self._install(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            # What was there stays, byte for byte, at the top.
            self.assertTrue(env_file.read_text(encoding="utf-8").startswith(
                "# written by the hermes installer\nOPENAI_API_KEY=\nHLJ_ROUTER_MODEL=my-own-model\n"))
            values = module.load_dotenv(env_file)
            self.assertEqual(values["HLJ_ROUTER_MODEL"], "my-own-model")
            self.assertEqual(values["OPENAI_API_KEY"], "")
            for key in ("HLJ_RELAY_BASE_URL", "GLM_API_KEY", "WECOM_BOT_ID", "WECOM_SECRET", "WECOM_DM_POLICY", "GATEWAY_ALLOW_ALL_USERS"):
                self.assertIn(key, values)
            self.assertEqual(values["WECOM_DM_POLICY"], "open")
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


class InstallerLinkTest(unittest.TestCase):
    """setup_home.py must stop before writing when a managed path is a link."""

    @staticmethod
    def _module() -> types.ModuleType:
        import importlib.util
        import types

        spec = importlib.util.spec_from_file_location("hlj_setup_home_test", ROOT / "scripts" / "setup_home.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module

    @staticmethod
    def _layout(tmp: str) -> tuple[Path, Path, Path]:
        root = Path(tmp).resolve()
        repo, home, old = root / "repo", root / "home", root / "old-plugin"
        (repo / "plugins" / "hlj-team" / "skills" / "sls-log-query").mkdir(parents=True)
        (repo / "plugins" / "hlj-team" / "plugin.yaml").write_text("name: hlj-team\n", encoding="utf-8")
        (repo / "skills" / "technical-writing").mkdir(parents=True)
        old.mkdir()
        (old / "old.txt").write_text("old plugin", encoding="utf-8")
        return repo, home, old

    def _blocked(self, repo: Path, home: Path) -> list[Path]:
        module = self._module()
        return module.blocked_links(module.sync_plan(repo, home), home)

    def test_link_to_elsewhere_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, home, old = self._layout(tmp)
            (home / "plugins").mkdir(parents=True)
            (home / "plugins" / "hlj-team").symlink_to(old, target_is_directory=True)
            self.assertEqual(self._blocked(repo, home), [home / "plugins" / "hlj-team"])

    def test_link_in_a_parent_directory_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, home, old = self._layout(tmp)
            home.mkdir()
            (home / "plugins").symlink_to(old, target_is_directory=True)
            self.assertEqual(self._blocked(repo, home), [home / "plugins"])

    def test_link_to_the_repository_copy_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo, home, _ = self._layout(tmp)
            (home / "plugins").mkdir(parents=True)
            (home / "plugins" / "hlj-team").symlink_to(repo / "plugins" / "hlj-team", target_is_directory=True)
            module = self._module()
            plan = module.sync_plan(repo, home)
            self.assertEqual(module.blocked_links(plan, home), [])
            for source, destination in plan:
                module.sync_tree(source, destination, False)
            self.assertTrue((home / "plugins" / "hlj-team").is_symlink())
            self.assertTrue((repo / "plugins" / "hlj-team" / "plugin.yaml").is_file())
            self.assertTrue((home / "skills" / "technical-writing").is_dir())

    def test_install_stops_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home, old = root / "home", root / "old-plugin"
            old.mkdir()
            (old / "old.txt").write_text("old plugin", encoding="utf-8")
            (home / "plugins").mkdir(parents=True)
            (home / "config.yaml").write_text("someone's own config", encoding="utf-8")
            (home / "plugins" / "hlj-team").symlink_to(old, target_is_directory=True)
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "setup_home.py"),
                 "--repo", str(ROOT), "--home", str(home)],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("[refuse]", result.stdout)
            self.assertIn("--home", result.stdout)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse((home / ".env").exists())
            self.assertFalse((home / "hlj-team").exists())
            self.assertEqual((home / "config.yaml").read_text(encoding="utf-8"), "someone's own config")
            self.assertTrue((home / "plugins" / "hlj-team").is_symlink())
            self.assertTrue((old / "old.txt").is_file())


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
                hermes_home=str(root),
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


def load_package() -> types.ModuleType:
    """The Router plugin the way Hermes loads it: as a package, so its relative imports work."""
    import importlib.util

    name = "hlj_team_under_test"
    if name not in sys.modules:
        location = ROOT / "plugins" / "hlj-team"
        spec = importlib.util.spec_from_file_location(name, location / "__init__.py", submodule_search_locations=[str(location)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


class RouterHarness:
    """A minimal Hermes plugin context plus a fake WeCom session: enough to drive the tool handlers."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.tools: dict[str, dict] = {}
        self.hooks: dict[str, object] = {}
        self.dispatches: list[tuple[str, dict]] = []
        self.session = {
            "HERMES_SESSION_PLATFORM": "wecom", "HERMES_SESSION_CHAT_ID": "chat-1",
            "HERMES_SESSION_CHAT_TYPE": "group", "HERMES_SESSION_USER_ID": "user-1",
        }

    def get_config(self, key: str, default: Any = None) -> Any:
        values = {
            "worker.database": self.root / "tasks.sqlite3", "worker.workspace_root": self.root / "work",
            "worker.home": self.root / "worker-home", "worker.codex_home": self.root / "codex-home",
            "worker.zcode_data_dir": self.root / "zcode-data",
        }
        return values.get(key, default)

    def register_hook(self, name: str, handler: object, **_: Any) -> None:
        self.hooks[name] = handler

    def register_tool(self, **kwargs: Any) -> None:
        self.tools[kwargs["name"]] = kwargs

    def dispatch_tool(self, name: str, args: dict, **_: Any) -> dict:
        self.dispatches.append((name, args))
        return {"session_id": "term-1"}


class RouterDispatchTest(unittest.TestCase):
    """What the Router does with a message: hand it to the Worker as it is, with when and who."""

    def setUp(self) -> None:
        self.saved = {name: sys.modules.get(name) for name in ("gateway", "gateway.session_context")}
        gateway, session = types.ModuleType("gateway"), types.ModuleType("gateway.session_context")
        session.get_session_env = lambda key, _default=None: self.ctx.session.get(key, "")
        session.async_delivery_supported = lambda: True
        gateway.session_context = session
        sys.modules["gateway"], sys.modules["gateway.session_context"] = gateway, session
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = RouterHarness(Path(self.tmp.name).resolve())
        self.plugin = load_package()
        self.plugin.register(self.ctx)
        self.started: list[str] = []
        # The plugin module is shared across tests; keep the real launcher from the first load.
        if not hasattr(self.plugin, "_real_start_worker"):
            self.plugin._real_start_worker = self.plugin._start_worker
        self.real_start_worker = self.plugin._real_start_worker
        self.plugin._start_worker = lambda ctx, config, task_id, operation_id, session_id: self.started.append(task_id) or (True, "term-1", "")

    def tearDown(self) -> None:
        for name, module in self.saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        self.tmp.cleanup()

    def _dispatch(self, **args: Any) -> dict:
        return json.loads(self.ctx.tools["team_dispatch"]["handler"](args, task_id="t", session_id="s"))

    def _last_request(self) -> dict[str, Any]:
        return self.plugin.store.get_task(self.ctx.root / "tasks.sqlite3", self.started[-1])["request"]

    def test_a_message_without_any_clue_goes_straight_to_the_worker(self) -> None:
        # Nobody is asked for an order number or a time first. On the 2026-12-01 run the questions
        # that carried an order number were right less often than the ones that did not (3/9 vs 65/108).
        for question in ("客户付款失败了", "商家打不开后台", "上班以后帮我弄到已推荐一下", "佣金订单是怎么算的"):
            result = self._dispatch(question=question)
            self.assertTrue(result["ok"], (question, result))
            self.assertNotIn("needs_info", result)
        self.assertEqual(len(self.started), 4)

    def test_the_worker_is_told_when_the_message_arrived_and_who_sent_it(self) -> None:
        # The words rarely carry a time, so the Worker anchors on this. It is the dispatch moment:
        # Hermes does not expose the message's own timestamp.
        self.assertTrue(self._dispatch(question="客户付款失败了")["ok"])
        request = self._last_request()
        self.assertRegex(request["reported_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        self.assertTrue(request["reported_by"] == "" or isinstance(request["reported_by"], str))

    def test_the_type_is_not_guessed_from_the_words(self) -> None:
        # "为什么…" and a wish for a new feature both used to be routed away from the logs.
        for question, explicit in (("为什么会延迟进库呀", None), ("建议审批界面增加待处理数量提醒", None),
                                   ("使用咨询一下这个怎么导出", None), ("付不了款", "auto")):
            self._dispatch(question=question, **({"task_type": explicit} if explicit else {}))
            self.assertEqual(self._last_request()["task_type"], "debug", question)
            self.assertEqual(self.plugin._normalize_task_type(explicit, question), "debug", question)

    def test_only_a_bracketed_prefix_written_by_a_person_changes_the_path(self) -> None:
        normalize = self.plugin._normalize_task_type
        self.assertEqual(normalize("auto", "[咨询] 佣金订单是怎么算的"), "consultation")
        self.assertEqual(normalize("auto", "[需求] 支持批量导出"), "requirement")
        self.assertEqual(normalize("auto", "[排障] 这个按钮点了没反应"), "debug")
        self.assertEqual(normalize("consultation", "这个按钮点了没反应"), "consultation")  # the caller's explicit choice stands
        self.assertEqual(normalize("auto", "这个按钮点了没反应"), "debug")

    def test_the_tool_no_longer_offers_a_way_to_hold_the_message_back(self) -> None:
        schema = self.ctx.tools["team_dispatch"]["schema"]["parameters"]
        self.assertNotIn("allow_partial", schema["properties"])
        self.assertIn("不要自己先判断", self.ctx.tools["team_dispatch"]["schema"]["description"])


class RouterHandoffTest(RouterDispatchTest):
    """When a Worker finishes, the validated text goes out as is; the Router model is not asked to re-write it."""

    def _finished_task(self, status: str, **fields: Any) -> str:
        store = self.plugin.store
        identity = {"platform": "wecom", "chat_id": "chat-1", "chat_type": "group", "user_id": "user-1"}
        task_id = store.create_task(self.ctx.root / "tasks.sqlite3", identity, {"task_type": "debug", "question": "付款失败"}, "op-1")["id"]
        store.claim_task(self.ctx.root / "tasks.sqlite3", task_id, "op-1")
        if status == "succeeded":
            store.complete_task(self.ctx.root / "tasks.sqlite3", task_id, "op-1", "完整报告", fields["summary"], "session-1")
        else:
            store.fail_task(self.ctx.root / "tasks.sqlite3", task_id, "op-1", fields["code"], "原始错误")
        return task_id

    def _notice(self, task_id: str) -> str:
        # The shape Hermes injects: the Worker's last output lines as a new user message.
        return "[IMPORTANT: Background process term-1 exited with code 0.]\nCommand: python worker.py\nOutput:\n" + self.plugin.clues.receipt(task_id, "succeeded")

    def test_a_finished_task_is_answered_with_its_stored_summary_and_no_model_turn(self) -> None:
        task_id = self._finished_task("succeeded", summary="已判断为 bugfix，已经帮你联系研发处理。")
        decision = self.ctx.hooks["pre_llm_call"](platform="wecom", user_message=self._notice(task_id), session_id="s")
        self.assertEqual(decision, {"action": "block", "message": "已判断为 bugfix，已经帮你联系研发处理。"})

    def test_a_failed_task_is_answered_with_its_failure_text(self) -> None:
        task_id = self._finished_task("failed", code="SLS_QUERY_FAILED")
        decision = self.ctx.hooks["pre_llm_call"](platform="wecom", user_message=self._notice(task_id), session_id="s")
        self.assertEqual(decision, {"action": "block", "message": "这次排障没有完成，已经同步研发跟进（错误码：SLS_QUERY_FAILED）。"})

    def test_ordinary_turns_and_other_chats_tasks_still_go_to_the_model(self) -> None:
        task_id = self._finished_task("succeeded", summary="摘要")
        self.ctx.session["HERMES_SESSION_CHAT_ID"] = "chat-2"
        self.assertNotIn("action", self.ctx.hooks["pre_llm_call"](platform="wecom", user_message=self._notice(task_id), session_id="s") or {})
        self.ctx.session["HERMES_SESSION_CHAT_ID"] = "chat-1"
        plain = self.ctx.hooks["pre_llm_call"](platform="wecom", user_message="派单失败了怎么办", session_id="s")
        self.assertIn("context", plain)
        self.assertNotIn("action", plain)

    def test_the_worker_is_told_which_review_mode_to_run(self) -> None:
        task_id = self._finished_task("failed", code="X")  # any task in the store will do
        config = self.plugin._worker_config(self.ctx)
        started, _terminal, reason = self.real_start_worker(self.ctx, config, task_id, "op-2", "sess")
        self.assertTrue(started, reason)
        command = self.ctx.dispatches[-1][1]["command"]
        # Off unless switched on: the review has never run on a real task, and leaks and unsafe
        # advice are now caught by fixed rules before it would be reached.
        self.assertIn("--supervisor-max-rounds 0", command)
        self.assertIn("--supervisor-strictness lenient", command)
        original = self.ctx.get_config
        self.ctx.get_config = lambda key, default=None: {"worker.supervisor_max_rounds": 1, "worker.supervisor_strictness": "strict"}.get(key, original(key, default))
        self.assertTrue(self.real_start_worker(self.ctx, self.plugin._worker_config(self.ctx), task_id, "op-3", "sess")[0])
        self.assertIn("--supervisor-max-rounds 1", self.ctx.dispatches[-1][1]["command"])
        self.assertIn("--supervisor-strictness strict", self.ctx.dispatches[-1][1]["command"])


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
        source = (ROOT / "plugins/hlj-team/__init__.py").read_text(encoding="utf-8")
        self.assertNotIn("needs_info", source)
        self.assertNotIn("allow_partial", source)

    def test_a_finished_task_reads_as_finished(self) -> None:
        clues, store = load("plugins/hlj-team/clues.py"), load("plugins/hlj-team/store.py")
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tasks.sqlite3"
            identity = {"platform": "wecom", "chat_id": "c", "chat_type": "dm", "user_id": "u"}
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
            "--timeout", "600", "--hermes-home", str(self.root / "profile"), "--supervisor-max-rounds", "1",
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
        template = (ROOT / "config/config.yaml.tpl").read_text(encoding="utf-8")
        self.assertRegex(template, r"supervisor_max_rounds: 0\n")
        source = (ROOT / "plugins/hlj-team/__init__.py").read_text(encoding="utf-8")
        self.assertNotIn('"supervisor_max_rounds", 1', source)


class ImageAttachmentTest(RouterDispatchTest):
    """Screenshots attached in WeCom travel from Hermes's cache to the Worker's --attach / -i flags."""

    def setUp(self) -> None:
        super().setUp()
        self.saved_home = self.plugin._hermes_home
        self.hermes_home = self.ctx.root / "hermes-home"
        self.cache_dir = self.hermes_home / "cache" / "images"
        self.cache_dir.mkdir(parents=True)
        self.plugin._hermes_home = lambda: self.hermes_home
        self.plugin._TURN_IMAGES.clear()

    def tearDown(self) -> None:
        self.plugin._hermes_home = self.saved_home
        self.plugin._TURN_IMAGES.clear()
        super().tearDown()

    def _make_cached_image(self, name: str = "img_1.png") -> Path:
        path = self.cache_dir / name
        path.write_bytes(b"\x89PNG\r\n\x1a\nfake-image-bytes")
        return path

    def test_cached_image_from_pre_llm_call_reaches_request_and_clears_next_turn(self) -> None:
        img = self._make_cached_image("shot.png")
        multimodal_msg = [
            {"type": "text", "text": f"付不了款\n\n[Image attached at: {img}]"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        ]
        self.ctx.hooks["pre_llm_call"](platform="wecom", user_message=multimodal_msg, session_id="s")
        self.assertTrue(self._dispatch(question="付不了款")["ok"])
        self.assertEqual(self._last_request().get("image_paths"), [str(img.resolve())])

        # Next text-only turn must not inherit the earlier screenshot.
        self.ctx.hooks["pre_llm_call"](platform="wecom", user_message="另一个问题", session_id="s")
        self.assertTrue(self._dispatch(question="另一个问题")["ok"])
        self.assertNotIn("image_paths", self._last_request())

    def test_screenshot_only_message_dispatches_with_default_question(self) -> None:
        img = self._make_cached_image("only.jpeg")
        self.ctx.hooks["pre_llm_call"](
            platform="wecom",
            user_message=f"What do you see in this image?\n\n[Image attached at: {img}]",
            session_id="s",
        )
        result = self._dispatch(question="")
        self.assertTrue(result["ok"], result)
        req = self._last_request()
        self.assertEqual(req["question"], "（仅截图，无文字）")
        self.assertEqual(req["image_paths"], [str(img.resolve())])

    def test_paths_outside_hermes_image_cache_are_rejected(self) -> None:
        secret = self.hermes_home / ".env"
        secret.write_text("GLM_API_KEY=secret\n", encoding="utf-8")
        outside_img = self.ctx.root / "outside.png"
        outside_img.write_bytes(b"\x89PNG\r\n\x1a\noutside")
        escaped_link = self.cache_dir / "link.png"
        escaped_link.symlink_to(outside_img)

        self.assertTrue(self._dispatch(
            question="看图",
            image_paths=[str(secret), str(outside_img), str(escaped_link)],
        )["ok"])
        self.assertNotIn("image_paths", self._last_request())

    def test_worker_stages_attachments_and_passes_attach_flag_on_initial_turn_only(self) -> None:
        worker = load("plugins/hlj-team/bin/worker.py")
        img = self._make_cached_image("cashier.jpeg")
        outside = self.ctx.root / "bad.jpeg"
        outside.write_bytes(b"outside")
        workdir = self.ctx.root / "work" / "t1"
        workdir.mkdir(parents=True)
        task = {
            "operation": "new",
            "request": {
                "task_type": "debug", "environment": "prod", "service": "hplus",
                "minutes": 60, "limit": 20, "question": "（仅截图，无文字）",
                "image_paths": [str(img), str(outside)],
            },
        }
        staged = worker._stage_attachments(task, workdir, str(self.hermes_home))
        self.assertEqual(len(staged), 1)
        self.assertEqual(staged[0].parent.resolve(), (workdir / "attachments").resolve())
        self.assertEqual(task["request"]["attachments"], ["attachments/screenshot.jpeg"])

        prompt = worker._prompt(task, self.ctx.root)
        self.assertIn("附件截图", prompt)
        self.assertIn("先看附件截图", prompt)

        seen_argvs: list[list[str]] = []
        fake_node = self.ctx.root / "node"
        fake_zcode = self.ctx.root / "zcode.cjs"
        fake_node.write_text("#!/bin/sh\n", encoding="utf-8")
        fake_zcode.write_text("", encoding="utf-8")
        args = types.SimpleNamespace(
            auth_env=[], codex_home=str(self.ctx.root / "codex"), zcode_data_dir=str(self.ctx.root / "zcode"),
            hermes_home=str(self.hermes_home), model="glm-5.3", zcode_node_bin=str(fake_node),
            zcode_bin=str(fake_zcode), timeout=120, db=str(self.ctx.root / "tasks.sqlite3"),
            task_id="t1", operation_id="op1", fallback_base_url="", fallback_model="", fallback_auth_env="",
        )

        class FakeProc:
            def __init__(self, argv, stdout, **kw):
                seen_argvs.append(list(argv))
                stdout.write(json.dumps({"type": "turn.completed", "sessionId": "s1", "payload": {"response": "ok"}}) + "\n")
                stdout.flush()

            def wait(self, timeout=None):
                return 0

        orig_popen = worker.subprocess.Popen
        orig_set_sess = worker.store.set_codex_session
        orig_prog = worker._progress
        worker.subprocess.Popen = FakeProc
        worker.store.set_codex_session = lambda *a, **k: None
        worker._progress = lambda *a, **k: None
        try:
            worker._run_zcode(task, workdir, args, self.ctx.root / "wh", self.ctx.root / "codex", self.ctx.root)
            worker._run_zcode(task, workdir, args, self.ctx.root / "wh", self.ctx.root / "codex", self.ctx.root, resume_session="s1")
            worker._run_zcode(task, workdir, args, self.ctx.root / "wh", self.ctx.root / "codex", self.ctx.root, prompt_override="review", review=True)
        finally:
            worker.subprocess.Popen = orig_popen
            worker.store.set_codex_session = orig_set_sess
            worker._progress = orig_prog

        self.assertIn("--attach", seen_argvs[0])
        self.assertIn(str(staged[0]), seen_argvs[0])
        self.assertNotIn("--attach", seen_argvs[1])
        self.assertNotIn("--attach", seen_argvs[2])


if __name__ == "__main__":
    unittest.main()
