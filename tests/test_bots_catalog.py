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
    def test_five_bots_in_a_fixed_order_with_three_locators(self):
        self.assertEqual([bot["id"] for bot in catalog.BOTS], ["m4", "qwen", "ds", "glm", "glm54"])
        self.assertEqual((catalog.INTAKE, catalog.LOCATORS, catalog.JUDGE), ("m4", ("qwen", "ds", "glm"), "glm54"))
        self.assertEqual([bot["role"] for bot in catalog.BOTS], ["intake", "locator", "locator", "locator", "judge"])
        self.assertEqual({bot["provider"] for bot in catalog.BOTS}, {"minimax", "dashscope", "zhipu"})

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
            self.assertEqual(set(bot), fields)
            self.assertNotRegex(json.dumps({key: value for key, value in bot.items() if key != "soul"}), r"(?i)(sk|rk)-[A-Za-z0-9._-]{16,}")

    def test_the_owner_may_rename_reface_or_remodel_a_bot_from_its_home(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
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


if __name__ == "__main__":
    unittest.main()
