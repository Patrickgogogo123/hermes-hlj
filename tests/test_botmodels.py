#!/usr/bin/env python3
"""The vendors behind the models: whose mark a model wears, and what the page offers when a model is chosen."""

from __future__ import annotations

import json
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botmodels  # noqa: E402
from botlogos import MARKS  # noqa: E402
from bots import catalog  # noqa: E402

SVG = "{http://www.w3.org/2000/svg}"


class MarkTests(unittest.TestCase):
    def test_a_mark_is_a_drawing_on_a_white_tile_and_nothing_that_runs(self) -> None:
        for vendor, mark in MARKS.items():
            root = ET.fromstring(botmodels.tile(vendor))
            self.assertEqual((root.tag, root.get("viewBox")), (SVG + "svg", "0 0 128 128"), vendor)
            tags = {element.tag.rsplit("}", 1)[-1] for element in root.iter()}
            self.assertFalse(tags & {"script", "foreignObject", "image", "a", "use", "style", "title", "animate"}, vendor)
            # Nothing in the drawing points outside it: no address, no style sheet.
            for element in root.iter():
                for name, value in element.attrib.items():
                    self.assertFalse(re.search(r"http|javascript|style", name + value, re.I), (vendor, name))
            self.assertIn(mark, botmodels.tile(vendor))
        # A vendor nobody drew is no picture: the bot keeps its initial.
        self.assertEqual(botmodels.tile("nobody"), "")

    def test_no_two_vendors_share_the_name_of_a_gradient_and_every_one_pointed_at_is_there(self) -> None:
        ids = [element.get("id") for mark in MARKS.values() for element in ET.fromstring("<g>" + mark + "</g>").iter() if element.get("id")]
        self.assertEqual(len(ids), len(set(ids)))
        for vendor, mark in MARKS.items():
            pointed = set(re.findall(r"url\(#([^)]+)\)", mark))
            self.assertFalse(pointed - set(ids), vendor)
            self.assertTrue(all(name.startswith(f"hlj-{vendor}-") for name in pointed), vendor)


class VendorTests(unittest.TestCase):
    def test_a_model_is_known_by_its_maker_from_what_its_id_opens_with(self) -> None:
        for model, vendor in (
            ("glm-5.4", "zhipu"), ("GLM-5.3-Flash", "zhipu"), ("MiniMax-M4", "minimax"), ("deepseek-v4.1-flash-1017", "deepseek"),
            ("qwen3.8-flash", "qwen"), ("kimi-k3.1-pro", "moonshot"), ("moonshot-v1-8k", "moonshot"), ("gpt-6.3-astra", "openai"),
            ("claude-opus-5-5", "anthropic"), ("gemini-4-neon", "google"), ("grok-4.20", "xai"), ("doubao-seed-2-1-pro", "doubao"),
            ("mistral-large", "mistral"), ("hunyuan-t1", "hunyuan"), ("spark-4", "spark"), ("yi-large", "yi"),
        ):
            self.assertEqual(botmodels.vendor_of(model), vendor, model)
        # A family nobody drew a mark for, an id that only starts like one, and nothing at all.
        for model in ("llama-3-70b", "ernie-4", "gptx-model", "sparks", "mystery-7", "", None):
            self.assertEqual(botmodels.vendor_of(model), "", model)

    def test_the_bots_that_ship_wear_the_marks_of_whoever_made_their_models(self) -> None:
        self.assertEqual({bot["id"]: botmodels.vendor_of(bot["model"]) for bot in catalog.BOTS}, {"m4": "minimax", "qwen": "minimax", "ds": "deepseek", "glm": "zhipu", "glm54": "zhipu", "fixer": "zhipu"})

    def test_a_provider_is_named_for_the_vendor_that_answers_on_it(self) -> None:
        self.assertEqual([botmodels.vendor_named(alias)["id"] for alias in ("dashscope", "zhipu", "openai")], ["qwen", "zhipu", "openai"])
        self.assertIsNone(botmodels.vendor_named("nowhere"))
        self.assertIsNone(botmodels.vendor_named(""))

    def test_every_vendor_with_models_has_its_own_provider_and_a_mark(self) -> None:
        for vendor in botmodels.VENDORS:
            self.assertIn(vendor["id"], MARKS)
            providers = [other["provider"] for other in botmodels.VENDORS if other["provider"]]
            self.assertEqual(len(providers), len(set(providers)))
            self.assertEqual(bool(vendor["models"]), bool(vendor["provider"]), vendor["id"])


class PresetTests(unittest.TestCase):
    def test_the_models_offered_are_grouped_by_vendor_and_say_whether_they_can_be_called(self) -> None:
        config = {
            "triage_providers": {"zhipu": {"auth_env": "ZHIPU_API_KEY"}, "openai": {"auth_env": "OPENAI_API_KEY"}},
            "values": {"OPENAI_API_KEY": "openai-value"},
        }
        shown = botmodels.presets(config)
        # Only the vendors with models to offer, in the order they are offered.
        self.assertEqual([vendor["id"] for vendor in shown], [vendor["id"] for vendor in botmodels.VENDORS if vendor["models"]])
        glm, _qwen, _deepseek, _minimax, _moonshot, openai, claude = shown[:7]
        self.assertEqual((glm["ready"], glm["key_name"], glm["has_key"]), (True, "ZHIPU_API_KEY", False))
        self.assertEqual((openai["ready"], openai["key_name"], openai["has_key"]), (True, "OPENAI_API_KEY", True))
        # A vendor whose endpoint this home does not know says so, and names no variable.
        self.assertEqual((claude["ready"], claude["key_name"], claude["has_key"]), (False, "", False))
        self.assertNotIn("openai-value", json.dumps(shown))

    def test_each_model_offered_is_one_a_bot_could_be_given_and_is_named_as_that_bot_would_be(self) -> None:
        for vendor in botmodels.VENDORS:
            for model in vendor["models"]:
                self.assertTrue(catalog.MODEL_NAME.fullmatch(model["model"]), model["model"])
                self.assertNotEqual(catalog.model_label(model["model"]), model["model"], model["model"])
        self.assertEqual(
            [catalog.model_label(model) for model in ("glm-5.4", "MiniMax-M4", "kimi-k3.1-pro", "qwen4-max", "deepseek-flash", "grok-4.20", "gemini-4-neon", "claude-fable-5-2", "gpt-6.3-astra")],
            ["GLM 5.4", "MiniMax M4", "Kimi K3.1 Pro", "Qwen 4 Max", "DeepSeek Flash", "Grok 4.20", "Gemini 4 Neon", "Claude Fable 5.2", "GPT 6.3 Astra"],
        )

    def test_the_parameters_are_the_parts_own_without_what_a_provider_refuses(self) -> None:
        self.assertEqual(botmodels.params_for("judge", "zhipu"), {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000})
        self.assertEqual(botmodels.params_for("judge", "openai"), {"reasoning_effort": "high", "max_tokens": 16000})
        self.assertEqual(botmodels.params_for("locator", "openai"), {"reasoning_effort": "low"})
        self.assertEqual((botmodels.params_for("intake", "zhipu"), botmodels.params_for("jedi", "zhipu")), ({}, {}))

    def test_nothing_here_holds_a_key(self) -> None:
        for vendor in botmodels.presets({"triage_providers": {"openai": {"auth_env": "OPENAI_API_KEY"}}, "values": {"OPENAI_API_KEY": "sk-value"}}):
            self.assertEqual(set(vendor), {"id", "name", "provider", "ready", "key_name", "has_key", "models"})


if __name__ == "__main__":
    unittest.main()
