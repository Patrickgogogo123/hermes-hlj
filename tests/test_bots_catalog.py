#!/usr/bin/env python3
"""The team as it ships, and what its owner may change about it without touching the repository."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

from bots import catalog  # noqa: E402


class TeamTests(unittest.TestCase):
    def test_six_bots_in_a_fixed_order_with_three_locators_and_a_fixer(self):
        self.assertEqual([bot["id"] for bot in catalog.BOTS], ["m4", "qwen", "ds", "glm", "glm54", "fixer"])
        self.assertEqual((catalog.INTAKE, catalog.LOCATORS, catalog.JUDGE, catalog.FIXER), ("m4", ("qwen", "ds", "glm"), "glm54", "fixer"))
        self.assertEqual([bot["role"] for bot in catalog.BOTS], ["intake", "locator", "locator", "locator", "judge", "fixer"])
        self.assertEqual({bot["provider"] for bot in catalog.BOTS}, {"minimax", "dashscope", "zhipu"})
        self.assertEqual((catalog.ROLES, catalog.TASK_TYPES), (("intake", "locator", "judge", "fixer"), ("debug", "consultation", "requirement")))
        # The fixer shares the judge's model, and so its key: only a broken thing is handed to it.
        fixer = catalog.BOTS[-1]
        self.assertEqual((fixer["model"], fixer["provider"], fixer["types"], catalog.BOTS[-2]["types"] if "types" in catalog.BOTS[-2] else None), ("glm-5.4", "zhipu", ["debug"], None))
        self.assertEqual(set(catalog.DEFAULTS), set(catalog.SOUL_OF))

    def test_every_bot_has_a_soul_with_the_sections_the_app_it_copies_uses(self):
        for bot in catalog.BOTS:
            text = catalog.soul(bot["id"])
            self.assertTrue(text.startswith(f"# {bot['name']}\n"), bot["id"])
            self.assertIn("## How I work", text)
            self.assertIn("## Never", text)
        self.assertIn("无影云", catalog.soul("m4"))
        self.assertIn("推送任何消息到群里", catalog.soul("qwen"))
        self.assertIn("Never", catalog.soul("glm54"))
        with self.assertRaises(OSError):
            catalog.soul("nobody")

    def test_a_definition_holds_settings_only_never_a_credential(self):
        fields = {"id", "name", "role", "model", "provider", "params", "color", "purpose", "soul"}
        for bot in catalog.definitions():
            self.assertTrue(fields <= set(bot), bot["id"])
            # Besides these a bot only says which kinds of item it takes, and only the kinds there are.
            self.assertTrue(set(bot) - fields <= {"types"}, set(bot) - fields)
            self.assertTrue(set(bot.get("types", [])) <= set(catalog.TASK_TYPES))
            self.assertNotRegex(json.dumps({key: value for key, value in bot.items() if key != "soul"}), r"(?i)(sk|rk)-[A-Za-z0-9._-]{16,}")

    def test_the_owner_may_rename_reface_or_remodel_a_bot_from_its_home(self):
        # enterContext would be shorter, but it is 3.11 and the repository runs from 3.9.
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home = Path(scratch.name)
        config = {"bots_root": home}
        (home / "glm54").mkdir()
        (home / "glm54" / "bot.json").write_text(json.dumps({"name": "裁判长", "avatar": "⚖️", "model": "glm-9.9"}), encoding="utf-8")
        (home / "qwen").mkdir()
        (home / "qwen" / "bot.json").write_text("not json", encoding="utf-8")
        bots = {bot["id"]: bot for bot in catalog.definitions(config)}
        self.assertEqual((bots["glm54"]["name"], bots["glm54"]["avatar"], bots["glm54"]["model"]), ("裁判长", "⚖️", "glm-9.9"))
        self.assertEqual(bots["qwen"]["model"], "MiniMax-M3.1-Flash")

    def test_a_model_named_in_the_settings_wins_and_a_malformed_one_is_ignored(self):
        bots = {bot["id"]: bot for bot in catalog.definitions(None, {"HLJ_BOT_DS_MODEL": "deepseek-v9", "HLJ_BOT_M4_MODEL": "bad model; rm -rf"})}
        self.assertEqual(bots["ds"]["model"], "deepseek-v9")
        self.assertEqual(bots["m4"]["model"], "MiniMax-M4")

    def test_a_bot_id_cannot_smuggle_a_setting_name(self):
        self.assertTrue(all(catalog.BOT_ID.fullmatch(bot["id"]) for bot in catalog.BOTS))

    def test_a_model_gives_its_name_to_the_bot_that_runs_it(self):
        # The family and the version written as a name; a snapshot's date is left off; an unknown family keeps its id.
        for model, label in (
            ("glm-5.3-flash", "GLM 5.3 Flash"), ("glm-5.4", "GLM 5.4"), ("deepseek-v4.1-flash-1017", "DeepSeek V4.1 Flash"),
            ("MiniMax-M4", "MiniMax M4"), ("MiniMax-M3.1-Flash", "MiniMax M3.1 Flash"), ("qwen3.8-flash", "Qwen 3.8 Flash"),
            ("qwen-max", "Qwen Max"), ("gpt-4o-mini", "GPT 4o Mini"), ("claude-sonnet-4", "Claude Sonnet 4"),
            # Claude writes the dot of a version as a dash.
            ("claude-opus-5-5", "Claude Opus 5.5"), ("claude-fable-5-2", "Claude Fable 5.2"), ("claude-haiku-4-5-20251001", "Claude Haiku 4.5"),
            ("gpt-6.3-astra", "GPT 6.3 Astra"), ("kimi-k3.1-pro", "Kimi K3.1 Pro"), ("grok-4.20", "Grok 4.20"), ("gemini-4-neon", "Gemini 4 Neon"),
            ("something-else-9b", "something-else-9b"), ("", ""), ("not a model; rm -rf", "not a model; rm -rf"),
        ):
            with self.subTest(model=model):
                self.assertEqual(catalog.model_label(model), label)

    def test_a_bot_keeps_its_name_until_another_model_answers_for_it(self):
        self.assertEqual({bot["id"]: bot for bot in catalog.definitions()}["qwen"]["name"], "Qwen")
        qwen = {bot["id"]: bot for bot in catalog.definitions(None, {"HLJ_BOT_QWEN_MODEL": "qwen3.8-flash"})}["qwen"]
        self.assertEqual((qwen["name"], qwen["model"]), ("Qwen 3.8 Flash", "qwen3.8-flash"))
        # What it is told about itself opens with the name it goes by now.
        self.assertTrue(qwen["soul"].startswith("# Qwen 3.8 Flash\n"))

    def test_a_name_the_owner_gave_wins_over_the_model(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home = Path(scratch.name)
        (home / "glm").mkdir()
        (home / "glm" / "bot.json").write_text(json.dumps({"name": "查日志的", "model": "deepseek-v4.1-flash-1017"}), encoding="utf-8")
        glm = {bot["id"]: bot for bot in catalog.definitions({"bots_root": home})}["glm"]
        self.assertEqual((glm["name"], glm["model"]), ("查日志的", "deepseek-v4.1-flash-1017"))
        self.assertTrue(glm["soul"].startswith("# 查日志的\n"))

    def test_a_bot_made_on_the_page_is_read_from_its_own_folder(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home = Path(scratch.name)
        (home / "kimi29").mkdir()
        (home / "kimi29" / "bot.json").write_text(json.dumps({"role": "locator", "model": "kimi-k2.9-flash", "provider": "moonshot"}), encoding="utf-8")
        # Folders that are no bot: one with no file, one whose name an id cannot have, one that does not say enough.
        (home / "assets").mkdir()
        (home / "Bad-Id").mkdir()
        (home / "Bad-Id" / "bot.json").write_text("{}", encoding="utf-8")
        (home / "broken").mkdir()
        (home / "broken" / "bot.json").write_text(json.dumps({"role": "jedi", "model": "x", "provider": "y"}), encoding="utf-8")
        bots = catalog.definitions({"bots_root": home})
        self.assertEqual([bot["id"] for bot in bots], ["m4", "qwen", "ds", "glm", "glm54", "fixer", "kimi29"])
        kimi = bots[-1]
        self.assertEqual(
            (kimi["name"], kimi["role"], kimi["provider"], kimi["params"], kimi["purpose"]),
            ("Kimi K2.9 Flash", "locator", "moonshot", {"reasoning_effort": "low"}, "独立定位：查日志、查数仓、读代码"),
        )
        self.assertEqual(set(kimi), {"id", "name", "role", "model", "provider", "params", "color", "purpose", "soul"})
        # It borrows the words of a shipped locator, opened under its own name.
        self.assertTrue(kimi["soul"].startswith("# Kimi K2.9 Flash\n"))
        self.assertIn("## How I work", kimi["soul"])

    def test_the_home_may_also_say_which_provider_a_shipped_bot_answers_on(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home = Path(scratch.name)
        (home / "glm").mkdir()
        (home / "glm" / "bot.json").write_text(json.dumps({"provider": "dashscope", "params": {"a": 1}}), encoding="utf-8")
        glm = {bot["id"]: bot for bot in catalog.definitions({"bots_root": home})}["glm"]
        self.assertEqual((glm["provider"], glm["params"], glm["name"]), ("dashscope", {"a": 1}, "GLM"))
        # What is not a provider, or not a dictionary of parameters, changes nothing.
        (home / "glm" / "bot.json").write_text(json.dumps({"provider": "no good", "params": [1]}), encoding="utf-8")
        glm = {bot["id"]: bot for bot in catalog.definitions({"bots_root": home})}["glm"]
        self.assertEqual((glm["provider"], glm["params"]), ("zhipu", {"enable_thinking": True, "reasoning_effort": "low"}))

    def test_a_fixer_made_on_the_page_borrows_the_shipped_fixers_words(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home = Path(scratch.name)
        (home / "patcher").mkdir()
        # What it takes is kept as it was said; what was said wrong is left out.
        (home / "patcher" / "bot.json").write_text(json.dumps({"role": "fixer", "model": "kimi-k3.1-pro", "provider": "moonshot", "types": ["debug", "wishes"]}), encoding="utf-8")
        made = catalog.definitions({"bots_root": home})[-1]
        self.assertEqual((made["id"], made["name"], made["role"], made["types"], made["params"]), ("patcher", "Kimi K3.1 Pro", "fixer", ["debug"], {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000}))
        self.assertTrue(made["soul"].startswith("# Kimi K3.1 Pro\n"))
        self.assertIn("## How I work", made["soul"])
        # A bot whose words cannot be read is no bot.
        (home / "patcher" / "bot.json").write_text(json.dumps({"role": "fixer", "model": "kimi-k3.1-pro", "provider": "moonshot"}), encoding="utf-8")
        # What its owner writes for it alone sits under the level's words, on top of them.
        (home / "patcher" / "SOUL.md").write_text("# 修补匠\n\n## How I work\n只改测试。\n\n## Never\n- 不碰线上配置。\n", encoding="utf-8")
        level = catalog.level_soul({"bots_root": home}, "patcher")
        self.assertTrue(level.startswith("# Kimi K3.1 Pro\n"))  # the level's words, under the name it goes by
        expected = level + "\n\n" + catalog.OWN_HEADING + "\n\n# 修补匠\n\n## How I work\n只改测试。\n\n## Never\n- 不碰线上配置。"
        self.assertEqual(catalog.soul_of({"bots_root": home}, "patcher"), (expected, True))
        self.assertEqual(catalog.definitions({"bots_root": home})[-1]["soul"], expected)
        (home / "patcher" / "SOUL.md").unlink()
        self.assertEqual(catalog.definitions({"bots_root": home})[-1]["id"], "patcher")
        self.assertTrue(catalog.soul_of({"bots_root": home}, "patcher")[0].startswith("# Kimi K3.1 Pro\n"))
        self.assertEqual(catalog.soul_of({"bots_root": home}, "nobody"), ("", False))

    def test_the_words_its_owner_wrote_over_its_own_are_what_a_bot_is_given(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home = Path(scratch.name)
        (home / "glm54").mkdir()
        # Nothing written over them: the shipped words, under the name it goes by.
        text, overridden = catalog.soul_of({"bots_root": home}, "glm54")
        self.assertEqual((overridden, text), (False, catalog.soul("glm54")))
        (home / "glm54" / "SOUL.md").write_text("# 裁判长\n\n## How I work\n只管排障。\n\n## Never\n不推送。\n", encoding="utf-8")
        text, overridden = catalog.soul_of({"bots_root": home}, "glm54")
        self.assertEqual((overridden, text), (True, catalog.soul("glm54") + "\n\n" + catalog.OWN_HEADING + "\n\n# 裁判长\n\n## How I work\n只管排障。\n\n## Never\n不推送。"))
        # Its first line is the only one that says who it is, so it follows the name the bot goes by.
        judge = {bot["id"]: bot for bot in catalog.definitions({"bots_root": home})}["glm54"]
        self.assertEqual(judge["soul"], text)  # 名字没改过，标题仍是 GLM 5.4
        (home / "glm54" / "bot.json").write_text(json.dumps({"name": "裁判长"}), encoding="utf-8")
        self.assertEqual({bot["id"]: bot for bot in catalog.definitions({"bots_root": home})}["glm54"]["soul"], "# 裁判长\n\n" + text.split("\n\n", 1)[1])
        # Words that are only spaces are no words: the shipped ones stand again.
        (home / "glm54" / "SOUL.md").write_text("   \n", encoding="utf-8")
        self.assertEqual(catalog.soul_of({"bots_root": home}, "glm54"), (catalog.soul("glm54"), False))
        self.assertEqual(catalog.soul_of(None, "glm54"), (catalog.soul("glm54"), False))
        self.assertEqual(catalog.soul_of({"bots_root": home / "nowhere"}, "glm54"), (catalog.soul("glm54"), False))


if __name__ == "__main__":
    unittest.main()
