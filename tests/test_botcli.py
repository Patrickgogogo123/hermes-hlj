#!/usr/bin/env python3
"""The two ways a bot hands work to mcode: one headless turn, and one turn of the computer-use interface.

No test starts a real process or touches a screen: subprocess.run, the pseudo
terminal layer and the clock are all replaced with fakes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botcli  # noqa: E402


def exec_result(output: str = "看完了", status: str = "succeeded") -> str:
    """What mcode exec prints on stdout when it ends normally."""
    return json.dumps({"schemaVersion": 1, "type": "exec.result", "status": status, "output": output}, ensure_ascii=False)


class CliTests(unittest.TestCase):
    """run_cli: one headless mcode exec turn, and every way it can end."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.work = self.tmp / "work"

    def run_cli(self, done: object = None, error: Exception | None = None, timeout: int = 300, mcode_bin: str = "/opt/fake/mcode"):
        seen: list[dict] = []

        def fake_run(argv, **kwargs):
            seen.append({"argv": list(argv), **kwargs})
            if error is not None:
                raise error
            return done

        with mock.patch.object(botcli, "_resolve_mcode", lambda value="": mcode_bin), \
                mock.patch.object(botcli.subprocess, "run", fake_run):
            result = botcli.run_cli("扫一下工作目录", self.work, timeout=timeout)
        return result, seen

    def test_a_successful_run_hands_back_the_answer(self):
        done = SimpleNamespace(returncode=0, stdout=exec_result("目录里有 3 个文件"), stderr="")
        result, seen = self.run_cli(done)
        self.assertEqual(result, {"ok": True, "status": "succeeded", "output": "目录里有 3 个文件"})
        self.assertEqual(seen[0]["argv"], [
            "/opt/fake/mcode", "exec", "--cwd", str(self.work), "--output-format", "json",
            "--permission", "full", "--prompt-mode", "work", "--timeout", "300s", "扫一下工作目录",
        ])
        self.assertIs(seen[0]["stdin"], subprocess.DEVNULL)
        self.assertTrue(seen[0]["capture_output"])
        self.assertTrue(seen[0]["text"])
        self.assertEqual(seen[0]["timeout"], 360)
        self.assertTrue(self.work.is_dir())

    def test_a_status_other_than_succeeded_is_a_failure(self):
        done = SimpleNamespace(returncode=0, stdout=exec_result("做了一半", "failed"), stderr="")
        result, _seen = self.run_cli(done)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("failed", result["error"])
        self.assertIn("没有完成", result["error"])

    def test_a_non_zero_exit_code_is_a_failure_and_keeps_only_the_tail_of_stderr(self):
        done = SimpleNamespace(returncode=2, stdout="", stderr="x" * 900 + "最后一行")
        result, _seen = self.run_cli(done)
        self.assertFalse(result["ok"])
        self.assertIn("退出码为 2", result["error"])
        self.assertEqual(len(result["stderr"]), 400)
        self.assertTrue(result["stderr"].endswith("最后一行"))

    def test_output_that_is_not_json_is_a_failure(self):
        done = SimpleNamespace(returncode=0, stdout="这不是 JSON", stderr="")
        result, _seen = self.run_cli(done)
        self.assertFalse(result["ok"])
        self.assertIn("JSON", result["error"])

    def test_a_run_that_times_out_is_a_failure(self):
        result, _seen = self.run_cli(error=subprocess.TimeoutExpired(cmd=["mcode"], timeout=360))
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "timeout")
        self.assertIn("300", result["error"])

    def test_without_mcode_the_run_is_not_started(self):
        result, seen = self.run_cli(mcode_bin="")
        self.assertEqual(result, {"ok": False, "error": "找不到 mcode CLI。", "status": ""})
        self.assertEqual(seen, [])

    def test_a_run_that_cannot_start_is_a_failure(self):
        result, _seen = self.run_cli(error=OSError("no such file"))
        self.assertFalse(result["ok"])
        self.assertIn("没能启动", result["error"])
        self.assertIn("OSError", result["error"])

    def test_the_timeout_is_held_between_the_limits(self):
        done = SimpleNamespace(returncode=0, stdout=exec_result(), stderr="")
        _, short = self.run_cli(done, timeout=5)
        _, long = self.run_cli(done, timeout=99999)
        self.assertEqual(short[0]["argv"][short[0]["argv"].index("--timeout") + 1], "30s")
        self.assertEqual(long[0]["argv"][long[0]["argv"].index("--timeout") + 1], "1800s")
        self.assertEqual(short[0]["timeout"], 90)
        self.assertEqual(long[0]["timeout"], 1860)


class ResolveTests(unittest.TestCase):
    """Where mcode is found: the argument, then HLJ_MCODE_BIN, then PATH."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.binary = Path(scratch.name) / "mcode"
        self.binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.binary.chmod(0o755)

    def test_the_named_binary_wins(self):
        with mock.patch.dict(os.environ, {"HLJ_MCODE_BIN": "/from/env/mcode"}), \
                mock.patch.object(botcli.shutil, "which", lambda name: "/from/path/mcode"):
            self.assertEqual(botcli._resolve_mcode(str(self.binary)), str(self.binary))

    def test_the_environment_names_it_when_no_argument_does(self):
        with mock.patch.dict(os.environ, {"HLJ_MCODE_BIN": str(self.binary)}), \
                mock.patch.object(botcli.shutil, "which", lambda name: "/from/path/mcode"):
            self.assertEqual(botcli._resolve_mcode(""), str(self.binary))

    def test_path_is_the_last_place_looked(self):
        with mock.patch.dict(os.environ, {"HLJ_MCODE_BIN": ""}), \
                mock.patch.object(botcli.shutil, "which", lambda name: "/from/path/mcode" if name == "mcode" else None):
            self.assertEqual(botcli._resolve_mcode(""), "/from/path/mcode")

    def test_nowhere_means_empty(self):
        with mock.patch.dict(os.environ, {"HLJ_MCODE_BIN": ""}), \
                mock.patch.object(botcli.shutil, "which", lambda name: None):
            self.assertEqual(botcli._resolve_mcode(""), "")


class TuiTests(unittest.TestCase):
    """run_tui: the computer-use interface in a pseudo terminal, driven up to result.json."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.work = self.tmp / "work"
        self.calls: dict[str, list] = {"spawn": [], "stop": []}
        self.clock = {"now": 100.0}

    def tick(self) -> float:
        self.clock["now"] += 1.0
        return self.clock["now"]

    def run_tui(self, spawn=None, read=None, exited: bool = False, timeout: int = 420, posix: bool = True, mcode_bin: str = "/opt/fake/mcode"):
        done = spawn or (lambda work, argv: (4242, 99))
        chunks = iter([None, None, None] if read is None else read)

        def fake_spawn(work, argv):
            self.calls["spawn"].append({"work": Path(work), "argv": list(argv)})
            return done(Path(work), list(argv))

        def fake_read(fd, wait=1.0):
            return next(chunks, None)

        with mock.patch.object(botcli, "_posix", lambda: posix), \
                mock.patch.object(botcli, "_resolve_mcode", lambda value="": mcode_bin), \
                mock.patch.object(botcli, "_spawn", fake_spawn), \
                mock.patch.object(botcli, "_set_winsize", lambda fd: None), \
                mock.patch.object(botcli, "_read_ready", fake_read), \
                mock.patch.object(botcli, "_exited", lambda pid: exited), \
                mock.patch.object(botcli, "_stop", lambda pid, fd: self.calls["stop"].append((pid, fd))), \
                mock.patch.object(botcli, "_clock", self.tick):
            return botcli.run_tui("看企业微信左侧会话列表", self.work, timeout=timeout)

    def test_result_json_ends_the_run_and_its_content_comes_back(self):
        def spawn(work, argv):
            (work / "result.json").write_text(json.dumps({"summary": "左侧有 3 个会话", "screenshots": ["/tmp/a.png"]}, ensure_ascii=False), encoding="utf-8")
            return 4242, 99

        result = self.run_tui(spawn=spawn, read=[b"screen text", None])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"], "done")
        self.assertEqual(result["result"], {"summary": "左侧有 3 个会话", "screenshots": ["/tmp/a.png"]})
        self.assertIn("seconds", result)
        self.assertEqual(self.calls["stop"], [(4242, 99)])
        self.assertEqual((self.work / "tui.log").read_bytes(), b"screen text")
        spawned = self.calls["spawn"][0]
        self.assertEqual(spawned["work"], self.work)
        self.assertEqual(spawned["argv"][:2], ["/opt/fake/mcode", "--computer-use"])
        prompt = spawned["argv"][2]
        self.assertTrue(prompt.startswith("看企业微信左侧会话列表"))
        self.assertIn(str(self.work / "result.json"), prompt)
        self.assertIn("写完之后就结束", prompt)

    def test_the_interface_exiting_before_result_json_is_a_failure(self):
        result = self.run_tui(read=[b""])
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "eof")
        self.assertIn("提前退出", result["error"])
        self.assertIn("result.json", result["error"])
        self.assertEqual(self.calls["stop"], [(4242, 99)])

    def test_a_process_that_ends_quietly_is_a_failure_too(self):
        result = self.run_tui(read=[], exited=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "exited")
        self.assertIn("result.json", result["error"])

    def test_waiting_past_the_timeout_is_a_failure(self):
        result = self.run_tui(read=[], timeout=30)
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "timeout")
        self.assertIn("30", result["error"])
        self.assertEqual(self.calls["stop"], [(4242, 99)])

    def test_the_timeout_is_held_between_the_limits(self):
        # Five seconds asked for is thirty seconds waited: the run gives up on the clamped clock.
        result = self.run_tui(read=[], timeout=5)
        self.assertEqual(result["state"], "timeout")
        self.assertIn("30", result["error"])

    def test_without_mcode_the_interface_is_not_started(self):
        result = self.run_tui(mcode_bin="")
        self.assertEqual(result, {"ok": False, "error": "找不到 mcode CLI。", "state": "missing"})
        self.assertEqual(self.calls["spawn"], [])
        self.assertEqual(self.calls["stop"], [])

    def test_a_system_without_a_pseudo_terminal_says_so(self):
        result = self.run_tui(posix=False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "unsupported")
        self.assertIn("不支持", result["error"])
        self.assertEqual(self.calls["spawn"], [])

    def test_result_json_that_cannot_be_read_is_a_failure(self):
        def spawn(work, argv):
            (work / "result.json").write_text("不是 JSON", encoding="utf-8")
            return 4242, 99

        result = self.run_tui(spawn=spawn, read=[None])
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "done")
        self.assertIn("JSON", result["error"])

    def test_a_failure_to_start_is_a_failure_not_a_traceback(self):
        def spawn(work, argv):
            raise OSError("pty fork failed")

        result = self.run_tui(spawn=spawn)
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "error")
        self.assertIn("OSError", result["error"])
        self.assertEqual(self.calls["stop"], [])

    def test_a_stale_result_json_in_the_work_folder_is_not_read_back(self):
        self.work.mkdir(parents=True, exist_ok=True)
        (self.work / "result.json").write_text(json.dumps({"summary": "上一次的"}), encoding="utf-8")
        result = self.run_tui(read=[b""])
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "eof")
        self.assertFalse((self.work / "result.json").exists())


if __name__ == "__main__":
    unittest.main()
