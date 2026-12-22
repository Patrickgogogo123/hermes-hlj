#!/usr/bin/env python3
"""Whose program looks at the screen for a bot: by the vendor of the model it thinks with.

Zhipu's GLM goes to ZCode, run headless — one prompt, no interface to drive —
and MiniMax goes to MCode as before. A ZCode turn thinks with the bot's own
model: its provider, model and key are written to a private file for the run
alone. No test starts a real program or touches a screen: where the command
line is looked for is faked, and so is the process ZCode would run in.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botcli  # noqa: E402
import bottools  # noqa: E402
import launcher  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
ZCODE = ["/fake/zcode"]


class VendorForTests(unittest.TestCase):
    """vendor_for: the program that goes with a model's provider, by its name here or by the address it answers on."""

    def test_zhipus_glm_goes_to_zcode_and_minimax_to_mcode(self) -> None:
        self.assertEqual(botcli.vendor_for("zhipu"), "zcode")
        self.assertEqual(botcli.vendor_for("minimax"), "mcode")

    def test_a_provider_nobody_registered_a_program_for_has_none(self) -> None:
        for provider in ("dashscope", "deepseek", "openai", ""):
            self.assertEqual(botcli.vendor_for(provider), "")

    def test_the_name_is_read_without_case_or_room_around_it(self) -> None:
        self.assertEqual(botcli.vendor_for(" ZhiPu "), "zcode")

    def test_an_alias_of_ones_own_is_known_by_the_address_it_answers_on(self) -> None:
        providers = {
            "glm-relay": {"base_url": "https://open.bigmodel.cn/api/paas/v4", "auth_env": "GLM_RELAY_KEY"},
            "mm": {"base_url": "https://api.minimaxi.com/v1", "auth_env": "MM_KEY"},
            "other": {"base_url": "https://example.com/v1", "auth_env": "OTHER_KEY"},
        }
        self.assertEqual(botcli.vendor_for("glm-relay", providers), "zcode")
        self.assertEqual(botcli.vendor_for("mm", providers), "mcode")
        self.assertEqual(botcli.vendor_for("other", providers), "")

    def test_what_is_not_a_table_of_providers_is_simply_not_read(self) -> None:
        self.assertEqual(botcli.vendor_for("zhipu", ["zhipu"]), "zcode")  # type: ignore[arg-type]
        self.assertEqual(botcli.vendor_for("glm-relay", "glm-relay"), "")


class ZcodeCommandTests(unittest.TestCase):
    """zcode_command: how the ZCode command line is started, and where it is looked for."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.program = self.tmp / "zcode"
        self.program.write_text("#!/bin/sh\n", encoding="utf-8")
        self.script = self.tmp / "zcode.cjs"
        self.script.write_text("// zcode\n", encoding="utf-8")
        self.node, self.old = self.tmp / "node", self.tmp / "old-node"
        self.node.write_text("#!/bin/sh\n", encoding="utf-8")
        self.old.write_text("#!/bin/sh\n", encoding="utf-8")
        # The desktop app's own command line is wherever the test says it is, its program is nowhere until a test puts it
        # somewhere, and no way of running it is remembered from another test.
        for name, value in (("ZCODE_CJS", str(self.script)), ("ZCODE_BINARY", str(self.tmp / "nowhere" / "ZCode"))):
            patcher = mock.patch.object(botcli, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        botcli._zcode_probed.clear()
        self.addCleanup(botcli._zcode_probed.clear)

    def nowhere(self, name: str) -> str:
        return ""

    def test_what_is_named_starts_it(self) -> None:
        self.assertEqual(botcli.zcode_command(str(self.program)), [str(self.program)])

    def test_a_script_is_run_by_the_node_beside_it(self) -> None:
        self.assertEqual(botcli.zcode_command(str(self.script), str(self.node)), [str(self.node), str(self.script)])

    def test_a_script_with_no_node_beside_it_cannot_be_started(self) -> None:
        with mock.patch.object(botcli.shutil, "which", self.nowhere):
            self.assertEqual(botcli.zcode_command(str(self.script)), [])

    def test_the_home_names_it_through_the_environment_when_no_argument_does(self) -> None:
        with mock.patch.dict(os.environ, {"HLJ_ZCODE_BIN": str(self.program)}):
            self.assertEqual(botcli.zcode_command(), [str(self.program)])

    def test_a_named_command_is_looked_up_on_the_path(self) -> None:
        with mock.patch.object(botcli.shutil, "which", lambda name: str(self.program) if name == "zcode" else ""):
            self.assertEqual(botcli.zcode_command("zcode"), [str(self.program)])

    def test_path_is_asked_when_nothing_names_it(self) -> None:
        with mock.patch.object(botcli.shutil, "which", lambda name: str(self.program) if name == "zcode" else ""):
            self.assertEqual(botcli.zcode_command(), [str(self.program)])

    def test_without_a_command_the_one_inside_the_desktop_app_is_run_by_the_first_node_that_starts_it(self) -> None:
        asked: list[str] = []

        def starts(how: list[str]) -> bool:
            asked.append(how[0])
            return how[0] != str(self.old)

        nodes = lambda node_bin: [node_bin, str(self.old), str(self.node)]  # noqa: E731 - one line, used once below
        with mock.patch.object(botcli.shutil, "which", self.nowhere), mock.patch.object(botcli, "_zcode_nodes", nodes), \
                mock.patch.object(botcli, "_zcode_starts", starts):
            self.assertEqual(botcli.zcode_command("", "/nowhere/node"), [str(self.node), str(self.script)])
        self.assertEqual(asked, [str(self.old), str(self.node)])

    def test_no_node_that_starts_it_means_no_command(self) -> None:
        with mock.patch.object(botcli.shutil, "which", self.nowhere), mock.patch.object(botcli, "_zcode_nodes", lambda node_bin: [str(self.node)]), \
                mock.patch.object(botcli, "_zcode_starts", lambda how: False):
            self.assertEqual(botcli.zcode_command(), [])

    def test_with_no_node_of_its_own_the_desktop_apps_program_is_the_node(self) -> None:
        """ZCode 自己找不到 Node 时的退路：桌面版的程序带上 ELECTRON_RUN_AS_NODE=1 就按 Node 跑。只装了桌面版的机器因此也用得上。"""
        program = self.tmp / "ZCode"
        program.write_text("#!/bin/sh\n", encoding="utf-8")
        ran: list[list[str]] = []

        def run(argv, **kwargs):
            ran.append(list(argv))
            return SimpleNamespace(returncode=1 if len(ran) == 1 else 0)  # the Node that is there cannot start it

        with mock.patch.object(botcli, "ZCODE_BINARY", str(program)), mock.patch.object(botcli.shutil, "which", self.nowhere), \
                mock.patch.object(botcli, "_zcode_nodes", lambda node_bin: [str(self.old)]), mock.patch.object(botcli.subprocess, "run", run):
            self.assertEqual(botcli.zcode_command(), ["/usr/bin/env", "ELECTRON_RUN_AS_NODE=1", str(program), str(self.script)])
        # The Node that is there but cannot start it was asked first; the desktop app's program answered.
        self.assertEqual(ran, [[str(self.old), str(self.script), "--version"],
                               ["/usr/bin/env", "ELECTRON_RUN_AS_NODE=1", str(program), str(self.script), "--version"]])

    def test_without_the_desktop_apps_program_there_is_no_such_fallback(self) -> None:
        with mock.patch.object(botcli.shutil, "which", self.nowhere), mock.patch.object(botcli, "_zcode_nodes", lambda node_bin: []), \
                mock.patch.object(botcli, "_zcode_starts", lambda how: self.fail("没有桌面版的程序，不去试它")):
            self.assertEqual(botcli.zcode_command(), [])

    def test_without_the_desktop_app_there_is_nothing_to_run_with_a_node(self) -> None:
        with mock.patch.object(botcli, "ZCODE_CJS", str(self.tmp / "nowhere.cjs")), mock.patch.object(botcli.shutil, "which", self.nowhere), \
                mock.patch.object(botcli, "_zcode_starts", lambda how: self.fail("没有 zcode.cjs，不去试 Node")):
            self.assertEqual(botcli.zcode_command(), [])

    def test_each_way_is_asked_once_whether_it_starts_the_command_line(self) -> None:
        ran: list[list[str]] = []

        def run(argv, **kwargs):
            ran.append(list(argv))
            return SimpleNamespace(returncode=0)

        with mock.patch.object(botcli.shutil, "which", self.nowhere), mock.patch.object(botcli, "_zcode_nodes", lambda node_bin: [str(self.node)]), \
                mock.patch.object(botcli.subprocess, "run", run):
            self.assertEqual(botcli.zcode_command(), [str(self.node), str(self.script)])
            self.assertEqual(botcli.zcode_command(), [str(self.node), str(self.script)])
        self.assertEqual(ran, [[str(self.node), str(self.script), "--version"]])

    def test_a_node_that_does_not_start_it_is_remembered_as_not_starting_it(self) -> None:
        with mock.patch.object(botcli.subprocess, "run", lambda argv, **kwargs: SimpleNamespace(returncode=1)):
            self.assertFalse(botcli._zcode_starts([str(self.node)]))
        self.assertEqual(botcli._zcode_probed, {(str(self.node),): False})

    def test_a_node_that_cannot_even_be_asked_does_not_start_it(self) -> None:
        def run(argv, **kwargs):
            raise OSError("no such file")

        with mock.patch.object(botcli.subprocess, "run", run):
            self.assertFalse(botcli._zcode_starts(["/nowhere/node"]))

    def wrapper(self, name: str = "zcode", pinned: bool = True) -> Path:
        """A launcher script of the kind that wraps the command line; `pinned` one brings its own provider settings."""
        path = self.tmp / name
        body = "#!/bin/sh\n" + (f"export {botcli.ZCODE_CONFIG_ENV}=/somewhere/else/provider_config.json\n" if pinned else "")
        path.write_text(body + f"exec /a/node {self.script} \"$@\"\n", encoding="utf-8")
        return path

    def test_a_turn_bound_to_a_model_is_not_started_through_a_launcher_that_pins_its_own_provider_settings(self) -> None:
        """包装脚本自己导出了 ZCODE_PERSONAL_PROVIDER_CONFIG_FILE：带模型的那一轮走它就会被换成别的模型，所以越过它。"""
        wrapper = self.wrapper()
        with mock.patch.object(botcli.shutil, "which", lambda name: str(wrapper) if name == "zcode" else ""), \
                mock.patch.object(botcli, "_zcode_nodes", lambda node_bin: [node_bin, str(self.node)]), \
                mock.patch.object(botcli, "_zcode_starts", lambda how: True):
            self.assertEqual(botcli.zcode_command(str(wrapper)), [str(wrapper)])
            self.assertEqual(botcli.zcode_command(), [str(wrapper)])
            self.assertEqual(botcli.zcode_command(str(wrapper), bound=True), [str(self.node), str(self.script)])
            self.assertEqual(botcli.zcode_command(bound=True), [str(self.node), str(self.script)])

    def test_a_launcher_that_brings_no_provider_settings_of_its_own_still_starts_a_bound_turn(self) -> None:
        wrapper = self.wrapper(pinned=False)
        with mock.patch.object(botcli.shutil, "which", self.nowhere):
            self.assertEqual(botcli.zcode_command(str(wrapper), bound=True), [str(wrapper)])

    def test_what_picks_a_launcher_apart_is_the_assignment_in_a_shell_script_and_nothing_else(self) -> None:
        native = self.tmp / "zcode-native"
        native.write_bytes(b"\xcf\xfa\xed\xfe\x00\x00\x00\x00" + b"\x00" * 64 + b"#!/bin/sh ZCODE_PERSONAL_PROVIDER_CONFIG_FILE=")
        module = self.tmp / "zcode.cjs"
        module.write_text("// a command line of its own\n#!/bin/sh\nZCODE_PERSONAL_PROVIDER_CONFIG_FILE=", encoding="utf-8")
        missing = self.tmp / "nowhere"
        for path in (self.program, native, module, missing):
            self.assertFalse(botcli._zcode_pinned(str(path)), path)
        self.assertFalse(botcli._zcode_pinned(""), "")
        self.assertTrue(botcli._zcode_pinned(str(self.wrapper())), "the wrapper that pins its own settings")


class ZcodeModelConfigTests(unittest.TestCase):
    """zcode_model_config: a bot's own provider, model and key in the shape of ZCode's provider settings."""

    def test_the_bots_model_is_the_one_selected_and_it_is_told_to_take_pictures(self) -> None:
        config = botcli.zcode_model_config("glm-5.4", "https://open.bigmodel.cn/api/paas/v4", "a-key", name="HLJ 采集")
        rules = config["config"]["modelConfigRules"]
        self.assertEqual(rules["manualProviderModelRules"], [])
        self.assertEqual(rules["providerModelRules"], [{
            "providerId": botcli.ZCODE_PROVIDER, "modelId": "glm-5.4",
            "config": {"enabled": True, "properties": {"inputFormat": {"supportsImage": True}}},
        }])
        self.assertEqual(config["config"]["defaultModelSelection"], {"providerId": botcli.ZCODE_PROVIDER, "modelId": "glm-5.4"})
        (provider,) = config["config"]["providerConfigRules"]["providerRules"]
        self.assertEqual(provider["providerId"], botcli.ZCODE_PROVIDER)
        self.assertEqual(provider["providerName"], "HLJ 采集")
        # The way the panel itself talks to every provider it knows: an OpenAI-compatible chat completion.
        self.assertEqual(provider["config"], {
            "group": "standard-personal",
            "access": {"type": "api-key", "apiKey": "a-key"},
            "api": {"type": "openai-chat-completions", "baseUrl": "https://open.bigmodel.cn/api/paas/v4"},
            "personalModelIds": ["glm-5.4"],
        })
        self.assertEqual(config["schemaVersion"], 1)


class FakeZCode:
    """The process ZCode would run in: what it was started with, how long it was waited for, and how it ends."""

    def __init__(self, seen: list[dict], result: Any = None, answer: str = "DONE", code: int = 0, stderr: str = "",
                 hang: bool = False, raw: str | None = None) -> None:
        self.seen, self.result, self.answer, self.code, self.stderr, self.hang, self.raw = seen, result, answer, code, stderr, hang, raw
        self.waits: list[float | None] = []
        self.ended = False
        self.pid = 4242
        # What the process found where its provider settings were named, read while the run was on: their mode and content.
        self.config_file: Any = None

    def popen(self, argv, **kwargs) -> "FakeZCode":
        self.seen.append({"argv": list(argv), **kwargs})
        self.returncode = self.code
        named = (kwargs.get("env") or {}).get(botcli.ZCODE_CONFIG_ENV)
        if named:
            try:
                self.config_file = (Path(named).stat().st_mode & 0o777, json.loads(Path(named).read_text(encoding="utf-8")))
            except (OSError, ValueError):
                self.config_file = "unreadable"
        work = Path(argv[argv.index("--cwd") + 1])
        if self.raw is not None:
            (work / "result.json").write_text(self.raw, encoding="utf-8")
        elif self.result is not None:
            (work / "result.json").write_text(json.dumps(self.result, ensure_ascii=False), encoding="utf-8")
        return self

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        self.waits.append(timeout)
        if self.hang and not self.ended:
            raise subprocess.TimeoutExpired("zcode", timeout)
        return self.answer, self.stderr


class RunZcodeTests(unittest.TestCase):
    """run_zcode: one headless ZCode turn, and every way it can end."""

    TASK = "点开「新云犀-使用反馈群」把新消息读全"

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.work = self.tmp / "work"
        self.seen: list[dict] = []

    def run_zcode(self, fake: FakeZCode, timeout: int = 420, env: dict[str, str] | None = None, command=tuple(ZCODE), closing: bool = True,
                  model_config: dict[str, Any] | None = None) -> dict[str, Any]:
        with mock.patch.object(botcli.subprocess, "Popen", fake.popen):
            answer = botcli.run_zcode(self.TASK, self.work, timeout=timeout, command=command, env=env, closing=closing,
                                      model_config=model_config)
        seconds = answer.pop("seconds", None)
        if answer.get("state") in ("done", "exited", "timeout"):
            self.assertIsInstance(seconds, float)
        return answer

    BOUND = {"schemaVersion": 1, "config": {"providerConfigRules": {"providerRules": []}, "modelConfigRules": {}, "defaultModelSelection": {}}}

    def test_a_turn_bound_to_a_model_reads_it_from_a_private_file_that_is_gone_when_the_turn_is_over(self) -> None:
        fake = FakeZCode(self.seen, {"summary": "看到了"})
        with mock.patch.object(botcli, "ZCODE_BUILTIN_CONFIG", str(self.tmp / "nowhere" / "zcode-builtin.json")):
            answer = self.run_zcode(fake, env={"PATH": "/usr/bin", botcli.ZCODE_CONFIG_ENV: "/someone/elses/provider_config.json"},
                                   model_config=self.BOUND)
        self.assertEqual(answer, {"ok": True, "state": "done", "result": {"summary": "看到了"}, "text": "DONE"})
        # ZCode is told where this run's settings are in place of whatever it was told before; nothing else of the environment changes.
        env = self.seen[0]["env"]
        self.assertEqual(env["PATH"], "/usr/bin")
        path = env[botcli.ZCODE_CONFIG_ENV]
        self.assertNotEqual(path, "/someone/elses/provider_config.json")
        # While the run was on, the file held the model's settings and was for its owner alone; afterwards it is gone.
        self.assertEqual(fake.config_file, (0o600, self.BOUND))
        self.assertFalse(Path(path).exists())

    def test_a_run_without_a_model_is_started_with_the_environment_it_was_given(self) -> None:
        fake = FakeZCode(self.seen, {"summary": "看到了"})
        builtin = self.tmp / "zcode-builtin.json"
        builtin.write_text("{}", encoding="utf-8")
        with mock.patch.object(botcli, "ZCODE_BUILTIN_CONFIG", str(builtin)), \
                mock.patch.dict(os.environ, {"PATH": "/bin", botcli.ZCODE_BUILTIN_ENV: "/from/the/session.json"}, clear=True):
            self.run_zcode(fake, env={"PATH": "/usr/bin"})
            self.run_zcode(fake)
        # Nothing of a model is added, not even where the built-in providers are kept; with no environment of its own
        # the run simply has its parent's.
        self.assertEqual(self.seen[0]["env"], {"PATH": "/usr/bin"})
        self.assertIsNone(self.seen[1]["env"])
        self.assertIsNone(fake.config_file)

    def test_a_bound_run_without_an_environment_keeps_the_parents_settings_and_names_the_two_files(self) -> None:
        builtin = self.tmp / "zcode-builtin.json"
        builtin.write_text("{}", encoding="utf-8")
        with mock.patch.object(botcli, "ZCODE_BUILTIN_CONFIG", str(builtin)), \
                mock.patch.dict(os.environ, {"PATH": "/bin", "HOME": "/Users/someone"}, clear=True):
            self.run_zcode(FakeZCode(self.seen, {"summary": "看到了"}), model_config=self.BOUND)
        path = self.seen[0]["env"][botcli.ZCODE_CONFIG_ENV]
        # Run without its wrapper, the command line in the desktop app cannot find the built-in providers by itself.
        self.assertEqual(self.seen[0]["env"], {"PATH": "/bin", "HOME": "/Users/someone", botcli.ZCODE_CONFIG_ENV: path,
                                               botcli.ZCODE_BUILTIN_ENV: str(builtin)})
        self.assertFalse(Path(path).exists())

    def test_where_the_built_in_providers_are_is_named_only_when_nothing_names_them_and_the_file_is_there(self) -> None:
        builtin = self.tmp / "zcode-builtin.json"
        builtin.write_text("{}", encoding="utf-8")
        with mock.patch.object(botcli, "ZCODE_BUILTIN_CONFIG", str(builtin)):
            self.run_zcode(FakeZCode(self.seen, None, "看到了"), env={botcli.ZCODE_BUILTIN_ENV: "/named/by/the/home.json"}, model_config=self.BOUND)
            self.assertEqual(self.seen[-1]["env"][botcli.ZCODE_BUILTIN_ENV], "/named/by/the/home.json")
            self.run_zcode(FakeZCode(self.seen, None, "看到了"), env={botcli.ZCODE_BUILTIN_ENV: " "}, model_config=self.BOUND)
            self.assertEqual(self.seen[-1]["env"][botcli.ZCODE_BUILTIN_ENV], str(builtin))
        with mock.patch.object(botcli, "ZCODE_BUILTIN_CONFIG", str(self.tmp / "nowhere" / "zcode-builtin.json")):
            self.run_zcode(FakeZCode(self.seen, None, "看到了"), env={"PATH": "/usr/bin"}, model_config=self.BOUND)
        self.assertEqual(self.seen[-1]["env"]["PATH"], "/usr/bin")
        self.assertNotIn(botcli.ZCODE_BUILTIN_ENV, self.seen[-1]["env"])

    def test_the_models_file_is_gone_however_the_run_ended(self) -> None:
        with mock.patch.object(botcli, "ZCODE_BUILTIN_CONFIG", str(self.tmp / "nowhere" / "zcode-builtin.json")):
            failing = FakeZCode(self.seen, None, "", code=1)
            self.run_zcode(failing, env={"PATH": "/usr/bin"}, model_config=self.BOUND)
            paths = [failing.seen[-1]["env"][botcli.ZCODE_CONFIG_ENV]]
            hanging = FakeZCode(self.seen, None, "DONE", hang=True)

            def killpg(pid: int, signum: int) -> None:
                hanging.ended = True

            with mock.patch.object(botcli.os, "killpg", killpg):
                self.run_zcode(hanging, timeout=30, env={"PATH": "/usr/bin"}, model_config=self.BOUND)
            paths.append(hanging.seen[-1]["env"][botcli.ZCODE_CONFIG_ENV])
        self.assertEqual(len(paths), 2)
        for path in paths:
            self.assertFalse(Path(path).exists())

    def test_a_turn_whose_model_cannot_be_written_down_is_not_started(self) -> None:
        def nowhere(*args: Any, **kwargs: Any) -> tuple[int, str]:
            raise OSError("no room")

        with mock.patch.object(botcli.tempfile, "mkstemp", nowhere), mock.patch.object(botcli, "ZCODE_BUILTIN_CONFIG", str(self.tmp / "nowhere")):
            answer = self.run_zcode(FakeZCode(self.seen, {"summary": "看到了"}), model_config=self.BOUND)
        self.assertEqual(answer, {"ok": False, "error": "ZCode 的模型配置写不出来，这一轮没有跑。", "state": "error"})
        # What cannot be written as JSON is the same failure, and the file made for it is not left behind.
        made: list[str] = []
        real = tempfile.mkstemp

        def mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
            handle, path = real(*args, **kwargs)
            made.append(path)
            return handle, path

        with mock.patch.object(botcli.tempfile, "mkstemp", mkstemp):
            answer = self.run_zcode(FakeZCode(self.seen, {"summary": "看到了"}), model_config={"key": object()})
        self.assertEqual(answer, {"ok": False, "error": "ZCode 的模型配置写不出来，这一轮没有跑。", "state": "error"})
        self.assertEqual(len(made), 1)
        self.assertFalse(Path(made[0]).exists())
        self.assertEqual(self.seen, [])

    def test_a_turn_hands_back_what_it_wrote_and_what_it_answered(self) -> None:
        result = {"summary": "读到 5 条", "screenshots": [str(self.tmp / "a.png")]}
        answer = self.run_zcode(FakeZCode(self.seen, result, "DONE\n"), env={"PATH": "/usr/bin", "HOME": "/Users/someone"})
        self.assertEqual(answer, {"ok": True, "state": "done", "result": result, "text": "DONE"})
        argv = self.seen[0]["argv"]
        self.assertEqual(argv[:6], [*ZCODE, "--cwd", str(self.work), "--mode", "yolo", "--prompt"])
        prompt = argv[6]
        self.assertTrue(prompt.startswith(self.TASK))
        self.assertIn(str(self.work / "result.json"), prompt)
        self.assertTrue(prompt.endswith("只回复 DONE。"))
        self.assertEqual(self.seen[0]["env"], {"PATH": "/usr/bin", "HOME": "/Users/someone"})
        self.assertTrue(self.seen[0]["start_new_session"])
        self.assertIs(self.seen[0]["stdin"], subprocess.DEVNULL)
        self.assertTrue(self.work.is_dir())

    def test_without_an_environment_the_program_is_started_with_its_parents(self) -> None:
        self.run_zcode(FakeZCode(self.seen, {"summary": "看到了"}))
        self.assertIsNone(self.seen[0]["env"])

    def test_a_turn_that_wrote_nothing_back_is_answered_by_its_last_words(self) -> None:
        answer = self.run_zcode(FakeZCode(self.seen, None, "  群里有 2 条新消息 \n"))
        self.assertEqual(answer, {"ok": True, "state": "done", "result": None, "text": "群里有 2 条新消息"})

    def test_a_turn_with_neither_a_result_nor_an_answer_did_not_finish(self) -> None:
        answer = self.run_zcode(FakeZCode(self.seen, None, ""))
        self.assertEqual((answer["ok"], answer["state"]), (False, "exited"))
        self.assertIn("没有写出 result.json", answer["error"])

    def test_a_task_answered_in_words_is_not_asked_for_a_result_at_the_end(self) -> None:
        answer = self.run_zcode(FakeZCode(self.seen, None, "  目录里有 3 个文件 \n"), closing=False)
        self.assertEqual(answer, {"ok": True, "state": "done", "result": None, "text": "目录里有 3 个文件"})
        self.assertEqual(self.seen[0]["argv"][-1], self.TASK)

    def test_a_task_answered_in_words_that_went_unanswered_did_not_finish(self) -> None:
        answer = self.run_zcode(FakeZCode(self.seen, None, ""), closing=False)
        self.assertEqual(answer, {"ok": False, "error": "ZCode 没有回答。", "state": "exited"})

    def test_a_result_that_is_not_json_is_a_failure(self) -> None:
        answer = self.run_zcode(FakeZCode(self.seen, raw="不是 JSON"))
        self.assertEqual((answer["ok"], answer["state"]), (False, "done"))

    def test_a_non_zero_exit_is_a_failure_and_keeps_only_the_tail_of_stderr(self) -> None:
        answer = self.run_zcode(FakeZCode(self.seen, None, "", code=2, stderr="x" * 900 + "最后一行"))
        self.assertEqual((answer["ok"], answer["state"]), (False, "exited"))
        self.assertIn("退出码为 2", answer["error"])
        self.assertTrue(answer["stderr"].endswith("最后一行"))
        self.assertLessEqual(len(answer["stderr"]), botcli.STDERR_TAIL)

    def test_a_failure_keeps_no_stderr_when_there_was_none(self) -> None:
        answer = self.run_zcode(FakeZCode(self.seen, None, "", code=1))
        self.assertNotIn("stderr", answer)

    def test_a_turn_that_runs_out_of_time_is_ended_with_everything_it_started(self) -> None:
        killed: list[tuple[int, int]] = []
        fake = FakeZCode(self.seen, None, "DONE", hang=True)

        def killpg(pid: int, signum: int) -> None:
            killed.append((pid, signum))
            fake.ended = True

        with mock.patch.object(botcli.os, "killpg", killpg):
            answer = self.run_zcode(fake, timeout=30)
        self.assertEqual((answer["ok"], answer["state"]), (False, "timeout"))
        self.assertIn("超过 30 秒", answer["error"])
        self.assertEqual(killed, [(fake.pid, signal.SIGKILL)])
        # 收尾时又等了它一次，进程不会留在那里。
        self.assertEqual(len(fake.waits), 2)
        self.assertTrue(fake.ended)

    def test_without_a_command_the_turn_is_not_started(self) -> None:
        answer = self.run_zcode(FakeZCode(self.seen), command=())
        self.assertEqual(answer, {"ok": False, "error": botcli.ZCODE_MISSING, "state": "missing"})
        self.assertEqual(self.seen, [])

    def test_a_command_that_cannot_start_is_a_failure_not_a_traceback(self) -> None:
        def popen(argv, **kwargs):
            raise OSError("no such file")

        with mock.patch.object(botcli.subprocess, "Popen", popen):
            answer = botcli.run_zcode("看一眼", self.work, command=ZCODE)
        self.assertEqual(answer, {"ok": False, "error": "ZCode 没能启动：OSError。", "state": ""})

    def test_a_run_that_breaks_while_waiting_is_a_failure_too(self) -> None:
        class Broke(FakeZCode):
            def communicate(self, timeout: float | None = None) -> tuple[str, str]:
                raise RuntimeError("broke")

        fake = Broke(self.seen, {"summary": "看到了"})
        killed: list[tuple[int, int]] = []
        with mock.patch.object(botcli.subprocess, "Popen", fake.popen), mock.patch.object(botcli.os, "killpg", lambda pid, signum: killed.append((pid, signum))):
            answer = botcli.run_zcode(self.TASK, self.work, command=ZCODE)
        self.assertEqual(answer, {"ok": False, "error": "ZCode 运行出错：RuntimeError。", "state": ""})
        # 出了错也不把它留在那里。
        self.assertEqual(killed, [(fake.pid, signal.SIGKILL)])

    def test_the_timeout_is_held_between_the_limits(self) -> None:
        fake = FakeZCode(self.seen, None, "", code=3)
        self.run_zcode(fake, timeout=5)
        self.run_zcode(fake, timeout=99999)
        self.assertEqual(fake.waits, [botcli.MIN_TIMEOUT, botcli.MAX_TIMEOUT])

    def test_a_result_left_by_an_earlier_run_is_not_read_back(self) -> None:
        self.work.mkdir()
        (self.work / "result.json").write_text('{"summary": "上一轮的"}', encoding="utf-8")
        answer = self.run_zcode(FakeZCode(self.seen, None, "这一轮没写结果"))
        self.assertIsNone(answer["result"])
        self.assertEqual(answer["text"], "这一轮没写结果")


def toolbox(config: dict[str, Any], provider: str = "", model: str = "glm-5.4") -> bottools.Toolbox:
    bot = {"id": "m4", "name": "采集", "model": model, **({"provider": provider} if provider else {})}
    return bottools.Toolbox(config, bot, "home-m4", "intake", turn_id="turn-1")


class VendorToolsTests(unittest.TestCase):
    """The collector's two tools on a bot that thinks with GLM: they go to ZCode with the bot's own model, or say why they cannot."""

    LAUNCHER = "/named/by/launcher/zcode"
    # The GLM bot's own model: its name, where it answers, and the key it answers with.
    GLM = ("glm-5.4", "https://open.bigmodel.cn/api/paas/v4", "a-key-the-program-must-not-see")

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.config: dict[str, Any] = {
            "data_dir": self.tmp / "data", "bots_db": self.tmp / "bots.sqlite3", "mcode_bin": "/fake/mcode",
            "zcode_bin": self.LAUNCHER, "zcode_node_bin": "", "triage_providers": dict(launcher.DEFAULT_TRIAGE_PROVIDERS),
            "values": {"PATH": "/usr/bin", "HOME": str(self.tmp), "LANG": "zh_CN.UTF-8", "ZHIPU_API_KEY": self.GLM[2],
                       "ZCODE_SESSION_ID": "sess-of-the-desktop"},
        }
        self.glm = toolbox(self.config, "zhipu")
        # Nothing is really started and no window is really looked at; a test that needs a run replaces these.
        for name in ("run_zcode", "run_tui", "run_cli"):
            patcher = mock.patch.object(bottools.botcli, name, lambda *args, **kwargs: self.fail("不该走到这一步"))
            patcher.start()
            self.addCleanup(patcher.stop)
        # Whether each asking for the command wanted one a model of the bot's own can be given.
        self.commands: list[bool] = []

        def command(zcode_bin: str = "", node_bin: str = "", bound: bool = False) -> list[str]:
            self.commands.append(bound)
            return ZCODE if zcode_bin == self.LAUNCHER else []

        patcher = mock.patch.object(bottools.botcli, "zcode_command", command)
        patcher.start()
        self.addCleanup(patcher.stop)
        look = mock.patch.object(bottools.botmonitor, "look", lambda config, question: {
            "ok": True, "shots": [{"number": 1680, "name": "cloudPhone-004", "data": PNG + b"window"}], "text": "列表最上面是「新云犀-使用反馈群」。",
        })
        look.start()
        self.addCleanup(look.stop)

    def runs(self, result: dict[str, Any]) -> list[dict]:
        """run_zcode replaced by a run that brings back `result` and writes down what it was asked."""
        record: list[dict] = []

        def run_zcode(task, workdir, timeout=420, command=(), env=None, closing=True, model_config=None):
            record.append({"task": task, "workdir": Path(workdir), "timeout": timeout, "command": list(command), "env": env,
                           "closing": closing, "model_config": model_config})
            (Path(workdir) / "screen.png").write_bytes(PNG + b"work")
            return result

        patcher = mock.patch.object(bottools.botcli, "run_zcode", run_zcode)
        patcher.start()
        self.addCleanup(patcher.stop)
        return record

    def test_a_glm_bot_hands_the_screen_to_zcode_with_only_what_the_environment_allows(self) -> None:
        record = self.runs({"ok": True, "state": "done", "seconds": 61.4, "result": {"summary": "点开了群，读到 5 条", "screenshots": []}, "text": "DONE"})
        looked = self.glm.call("capture_screen", {"task": "点开「新云犀-使用反馈群」把新消息读全", "timeout": 600})
        self.assertTrue(looked["ok"], looked)
        self.assertIn("点开了群，读到 5 条", looked["text"])
        self.assertEqual(looked["detail"], "看屏幕 · 1 张图 · 61 秒")
        self.assertEqual(record[0]["task"], "点开「新云犀-使用反馈群」把新消息读全")
        self.assertEqual(record[0]["timeout"], 600)
        self.assertEqual(record[0]["command"], ZCODE)
        # The turn thinks with the bot's own model: the provider it answers on, its name, and the key read as its own turns read it.
        self.assertEqual(record[0]["model_config"], botcli.zcode_model_config(*self.GLM, name="HLJ 采集"))
        # So the command is asked for one that takes a model of the run's own.
        self.assertEqual(self.commands, [True])
        # Looking at the screen ends by writing a result down; a command is answered in words.
        self.assertTrue(record[0]["closing"])
        # The program gets the shell's own settings and nothing of the home's keys, nor of a desktop session the panel may have been started from.
        self.assertEqual(record[0]["env"], {"PATH": "/usr/bin", "HOME": str(self.tmp), "LANG": "zh_CN.UTF-8"})

    def test_the_settings_zcode_is_given_carry_no_other_models_provider_settings(self) -> None:
        record = self.runs({"ok": True, "state": "done", "seconds": 3.0, "result": None, "text": "看到了"})
        home = self.tmp / "home"
        home.mkdir()
        (home / ".env").write_text("ZHIPU_API_KEY=a-key\nZCODE_DATA_BASE_DIR=/somewhere/zcode\nZCODE_PERSONAL_PROVIDER_CONFIG_FILE=/somewhere/zcode/provider_config.json\n", encoding="utf-8")
        # The panel was started from a ZCode desktop session, whose own settings ride on its environment.
        session = {"ZCODE_PERSONAL_PROVIDER_CONFIG_FILE": "/runtime/4.0.0/provider/zcode-builtin.json", "ZCODE_SESSION_ID": "sess-1"}
        box = toolbox({**self.config, "home": home, "values": {**self.config["values"], **session}}, "zhipu")
        self.assertTrue(box.call("capture_screen", {"task": "看一眼"})["ok"])
        # Where ZCode keeps its data is passed as the home names it; the provider settings of the home and of the session are not,
        # for the turn goes with the bot's own model.
        self.assertEqual(record[0]["env"], {"PATH": "/usr/bin", "HOME": str(self.tmp), "LANG": "zh_CN.UTF-8", "ZCODE_DATA_BASE_DIR": "/somewhere/zcode"})
        self.assertEqual(record[0]["model_config"], botcli.zcode_model_config(*self.GLM, name="HLJ 采集"))

    def test_a_bot_whose_key_is_missing_is_not_handed_over_in_another_models_name_and_only_looks(self) -> None:
        record = self.runs({"ok": True, "state": "done", "seconds": 3.0, "result": None, "text": "看到了"})
        values = {name: value for name, value in self.config["values"].items() if name != "ZHIPU_API_KEY"}
        looked = toolbox({**self.config, "values": values}, "zhipu").call("capture_screen", {"task": "聊天列表最上面是哪个群？"})
        self.assertTrue(looked["ok"], looked)
        self.assertTrue(looked["text"].startswith("列表最上面是「新云犀-使用反馈群」。"))
        self.assertIn("只看了云电脑窗口的截图", looked["text"])
        self.assertIn("交给 ZCode 的这一轮没能用上这个 bot 自己的模型", looked["text"])
        # Only the name of the variable is said, never what would be in it.
        self.assertIn("ZHIPU_API_KEY", looked["text"])
        self.assertNotIn("a-key", looked["text"])
        self.assertEqual((record, self.commands), ([], []))

    def test_an_answer_that_came_only_as_words_is_what_the_bot_reads(self) -> None:
        self.runs({"ok": True, "state": "done", "seconds": 30.0, "result": None, "text": "群里有 2 条新消息"})
        looked = self.glm.call("capture_screen", {"task": "看一眼"})
        self.assertTrue(looked["ok"], looked)
        self.assertEqual(looked["text"], "群里有 2 条新消息")

    def test_without_zcode_on_the_machine_a_glm_bot_only_looks_and_says_why(self) -> None:
        box = toolbox({**self.config, "zcode_bin": ""}, "zhipu")
        looked = box.call("capture_screen", {"task": "聊天列表最上面是哪个群？"})
        self.assertTrue(looked["ok"], looked)
        self.assertTrue(looked["text"].startswith("列表最上面是「新云犀-使用反馈群」。"))
        self.assertIn("只看了云电脑窗口的截图", looked["text"])
        self.assertIn("ZCode", looked["text"])
        self.assertIn("HLJ_ZCODE_BIN", looked["text"])
        self.assertEqual(len(box.screenshots), 1)

    def test_a_minimax_bot_still_hands_the_screen_to_mcode(self) -> None:
        record: list[dict] = []

        def run_tui(task, workdir, timeout=420, mcode_bin=""):
            record.append(mcode_bin)
            return {"ok": True, "state": "done", "seconds": 5.0, "result": {"summary": "看到了", "screenshots": []}}

        with mock.patch.object(bottools.botcli, "has_mcode", lambda mcode_bin="": True), \
                mock.patch.object(bottools.botcli, "run_tui", run_tui):
            looked = toolbox(self.config, "minimax").call("capture_screen", {"task": "看一眼"})
        self.assertTrue(looked["ok"], looked)
        self.assertEqual(record, ["/fake/mcode"])
        self.assertIn("看到了", looked["text"])

    def test_a_bot_of_any_other_model_goes_to_mcode_as_before_and_without_it_only_looks(self) -> None:
        with mock.patch.object(bottools.botcli, "has_mcode", lambda mcode_bin="": False):
            looked = toolbox(self.config, "dashscope").call("capture_screen", {"task": "聊天列表最上面是哪个群？"})
        self.assertTrue(looked["ok"], looked)
        self.assertIn("只看了云电脑窗口的截图", looked["text"])
        self.assertNotIn("ZCode", looked["text"])

    def test_the_home_can_name_zcode_for_a_bot_of_any_other_model_which_stays_its_own(self) -> None:
        record = self.runs({"ok": True, "state": "done", "seconds": 12.0, "result": None, "text": "看到了"})
        config = {**self.config, "values": {**self.config["values"], "HLJ_COMPUTER_USE_VENDOR": "zcode", "DEEPSEEK_API_KEY": "deepseek-key"}}
        looked = toolbox(config, "deepseek", model="deepseek-v4-flash").call("capture_screen", {"task": "看一眼"})
        self.assertTrue(looked["ok"], looked)
        self.assertEqual(len(record), 1)
        # Handed to ZCode, the turn still thinks with the bot's own model — here DeepSeek's, on DeepSeek's own key.
        self.assertEqual(record[0]["model_config"], botcli.zcode_model_config(
            "deepseek-v4-flash", launcher.DEFAULT_TRIAGE_PROVIDERS["deepseek"]["base_url"], "deepseek-key", name="HLJ 采集"))

    def test_a_bot_without_a_model_cannot_be_handed_over_either(self) -> None:
        box = toolbox(self.config, "zhipu", model="")
        called = box.call("run_command", {"task": "列出工作目录"})
        self.assertEqual(called, {"ok": False, "error": "交给 ZCode 的这一轮没能用上这个 bot 自己的模型——这个 bot 没有指定模型。", "status": ""})
        looked = box.call("capture_screen", {"task": "聊天列表最上面是哪个群？"})
        self.assertIn("这个 bot 没有指定模型", looked["text"])
        self.assertEqual(self.commands, [])

    def test_the_home_can_turn_the_hand_off_for_every_bot(self) -> None:
        config = {**self.config, "values": {**self.config["values"], "HLJ_COMPUTER_USE_VENDOR": "off"}}
        box = toolbox(config, "zhipu")
        looked = box.call("capture_screen", {"task": "聊天列表最上面是哪个群？"})
        self.assertIn("off", looked["text"])
        self.assertEqual(box.call("run_command", {"task": "列出工作目录"}), {"ok": False, "error": botcli.VENDOR_OFF})

    def test_a_glm_bot_hands_a_command_to_zcode_and_gets_back_words(self) -> None:
        record = self.runs({"ok": True, "state": "done", "seconds": 9.0, "result": None, "text": "目录里有 3 个文件"})
        called = self.glm.call("run_command", {"task": "列出工作目录", "timeout": 120})
        self.assertEqual(called, {"ok": True, "detail": "跑命令 · 10 字", "text": "目录里有 3 个文件", "status": "succeeded"})
        self.assertFalse(record[0]["closing"])
        self.assertEqual(record[0]["timeout"], 120)
        # A command is thought through with the bot's own model too.
        self.assertEqual(record[0]["model_config"], botcli.zcode_model_config(*self.GLM, name="HLJ 采集"))
        self.assertEqual(self.commands, [True])

    def test_a_failed_command_carries_why_in_the_place_of_words(self) -> None:
        self.runs({"ok": False, "error": "ZCode 没有回答。", "state": "exited"})
        called = self.glm.call("run_command", {"task": "列出工作目录"})
        self.assertEqual(called, {"ok": False, "error": "ZCode 没有回答。", "status": "exited"})

    def test_a_glm_bot_without_zcode_on_the_machine_cannot_run_a_command_either(self) -> None:
        called = toolbox({**self.config, "zcode_bin": ""}, "zhipu").call("run_command", {"task": "列出工作目录"})
        self.assertEqual(called, {"ok": False, "error": botcli.ZCODE_MISSING, "status": ""})

    def test_a_failed_zcode_turn_is_a_failure_in_the_words_of_the_bot(self) -> None:
        self.runs({"ok": False, "error": "ZCode 超过 600 秒没有返回。", "state": "timeout"})
        called = self.glm.call("run_command", {"task": "列出工作目录", "timeout": 600})
        self.assertEqual(called, {"ok": False, "error": "ZCode 超过 600 秒没有返回。", "status": "timeout"})
        looked = self.glm.call("capture_screen", {"task": "看一眼"})
        self.assertEqual(looked, {"ok": False, "error": "ZCode 超过 600 秒没有返回。"})

    def test_a_bot_of_any_other_model_still_runs_its_commands_through_mcode(self) -> None:
        record: list[str] = []

        def run_cli(task, workdir, timeout=300, mcode_bin=""):
            record.append(mcode_bin)
            return {"ok": True, "status": "succeeded", "output": "目录里有 3 个文件"}

        with mock.patch.object(bottools.botcli, "run_cli", run_cli):
            called = toolbox(self.config, "deepseek").call("run_command", {"task": "列出工作目录"})
        self.assertEqual(called["text"], "目录里有 3 个文件")
        self.assertEqual(record, ["/fake/mcode"])


if __name__ == "__main__":
    unittest.main()
