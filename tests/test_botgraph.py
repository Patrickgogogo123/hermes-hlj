#!/usr/bin/env python3
"""The shape of the flow: how it is kept, what is refused, and what an item is told it will go through, ways out included."""

from __future__ import annotations

import sys
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botgraph  # noqa: E402
import botkeys  # noqa: E402
import bothost  # noqa: E402

# The five bots that were the whole team before there was a fixer, and the lines between them: a flow with no way out.
TEAM = ["m4", "qwen", "ds", "glm", "glm54"]
SHIPPED = [("m4", "qwen"), ("m4", "ds"), ("m4", "glm"), ("qwen", "glm54"), ("ds", "glm54"), ("glm", "glm54")]
# The team as it ships now, and what it draws: the judge over the fixer and the three ways out, the fixer over GitLab.
LIBRARY = [*TEAM, "fixer"]
OUTLETS = ["outwebhook", "outgitlab", "outspec"]
TAKES = {"outwebhook": ["consultation"], "outgitlab": ["debug"], "outspec": ["requirement"]}
DRAWN = [*SHIPPED, ("glm54", "fixer"), ("glm54", "outwebhook"), ("glm54", "outspec"), ("glm54", "outgitlab"), ("fixer", "outgitlab")]


def shape(
    nodes: list[str],
    edges: list[tuple[str, str]] = SHIPPED,
    place: dict[str, tuple[int, int]] | None = None,
    types: dict[str, list[str]] | None = None,
    settings: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A shape as the page sends one. A way out says what it takes unless the caller says otherwise for it."""
    kept: list[dict[str, Any]] = []
    for bot_id in nodes:
        node: dict[str, Any] = {"id": bot_id, "x": (place or {}).get(bot_id, (None, None))[0], "y": (place or {}).get(bot_id, (None, None))[1]}
        said = (types if types is not None else TAKES).get(bot_id)
        if said is not None:
            node["types"] = said
        if bot_id in botgraph.OUTLETS:
            node["outlet"] = botgraph.OUTLETS[bot_id]
        if (settings or {}).get(bot_id) is not None:
            node["settings"] = settings[bot_id]
        kept.append(node)
    return {"nodes": kept, "edges": [{"from": start, "to": end} for start, end in edges]}


def shipped(place: dict[str, tuple[int, int]] | None = None, settings: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """The shape the team ships with, as the page would send it back."""
    return shape([*LIBRARY, *OUTLETS], DRAWN, place, settings=settings)


def edges_of(flow: dict[str, Any]) -> set[tuple[str, str]]:
    return {(edge["from"], edge["to"]) for edge in flow["edges"]}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.config = {"data_dir": self.root, "bots_root": self.root / "bots", "values": {}}

    def file(self) -> Path:
        return self.root / botgraph.FILE


class KeptTests(Case):
    def test_with_nothing_saved_the_flow_is_the_one_the_team_ships_with(self):
        flow = botgraph.load(self.config)
        self.assertEqual([node["id"] for node in flow["nodes"]], [*LIBRARY, *OUTLETS])
        self.assertEqual(edges_of(flow), set(DRAWN))
        self.assertEqual(flow["version"], 0)
        self.assertTrue(all(node[key] is None for node in flow["nodes"] for key in ("x", "y")))
        # Only a way out says what it takes; the bots take everything.
        self.assertEqual({node["id"]: node["types"] for node in flow["nodes"] if "types" in node}, TAKES)
        self.assertFalse(any("settings" in node for node in flow["nodes"]))
        self.assertFalse(self.file().exists())

    def test_a_saved_flow_is_read_back_as_it_was_written(self):
        kept, problems = botgraph.save(self.config, shipped(place={"m4": (40, 60)}))
        self.assertEqual(problems, [])
        self.assertEqual(botgraph.load(self.config), kept)
        self.assertEqual((kept["version"], kept["nodes"][0]["x"], kept["nodes"][0]["y"]), (0, 40, 60))
        self.assertEqual(self.file().stat().st_mode & 0o777, 0o600)
        self.assertEqual(kept["nodes"][0]["id"], "m4")
        # Writing the shipped shape down is not a change: nothing an item goes through has moved.
        self.assertEqual(kept["version"], botgraph.default()["version"])
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["workflow.json"])

    def test_a_shape_kept_as_the_old_shipped_one_gives_way_to_the_new_one_where_the_cards_were_put(self):
        # Only a card was moved: nobody drew a line, so the version never moved from 0.
        botkeys.write_json(self.file(), {"version": 0, **shape(TEAM, place={"m4": (341, 23), "glm54": (60, 400)})})
        flow = botgraph.load(self.config)
        self.assertEqual([node["id"] for node in flow["nodes"]], [*LIBRARY, *OUTLETS])
        self.assertEqual(edges_of(flow), set(DRAWN))
        self.assertEqual([(node["id"], node["x"], node["y"]) for node in flow["nodes"][:1] + flow["nodes"][4:5]], [("m4", 341, 23), ("glm54", 60, 400)])
        self.assertEqual({node["id"]: node["types"] for node in flow["nodes"] if "types" in node}, TAKES)
        # The file is not rewritten for it: the owner's kept shape stays until they change the flow.
        self.assertEqual(json.loads(self.file().read_text(encoding="utf-8"))["nodes"][0]["id"], "m4")
        self.assertEqual(len(json.loads(self.file().read_text(encoding="utf-8"))["nodes"]), 5)
        # A line of the owner's own is kept as it is, whatever the version says.
        botkeys.write_json(self.file(), {"version": 0, **shape(TEAM, [*SHIPPED, ("qwen", "ds")])})
        self.assertEqual([node["id"] for node in botgraph.load(self.config)["nodes"]], TEAM)
        botkeys.write_json(self.file(), {"version": 1, **shape(TEAM, place={"m4": (341, 23)})})
        self.assertEqual([node["id"] for node in botgraph.load(self.config)["nodes"]], TEAM)

    def test_moving_a_card_leaves_the_version_alone_and_a_new_line_moves_it(self):
        first, _ = botgraph.save(self.config, shape(TEAM, place={"qwen": (10, 10)}))
        moved, _ = botgraph.save(self.config, shape(TEAM, place={"qwen": (300, 240)}))
        self.assertEqual((moved["version"], moved["nodes"][1]["x"]), (first["version"], 300))
        # A locator joined to a locator is a new way for work to go, even though the cards are where they were.
        joined, _ = botgraph.save(self.config, shape(TEAM, [*SHIPPED, ("qwen", "ds")], place={"qwen": (300, 240)}))
        self.assertEqual(joined["version"], first["version"] + 1)
        taken_off, _ = botgraph.save(self.config, shape([bot_id for bot_id in TEAM if bot_id != "glm"], [edge for edge in SHIPPED if "glm" not in edge]))
        self.assertEqual(taken_off["version"], first["version"] + 2)
        self.assertNotIn("glm", [node["id"] for node in taken_off["nodes"]])

    def test_a_file_that_cannot_be_read_is_the_shipped_flow_again(self):
        for text in ("not json", "[]", '{"nodes": "m4", "edges": []}', '{"nodes": [{"id": "qwen"}]}'):
            self.file().write_text(text, encoding="utf-8")
            self.assertEqual([node["id"] for node in botgraph.load(self.config)["nodes"]], [*LIBRARY, *OUTLETS], text)
        # A version that is not a number anyone counted to is no version.
        botkeys.write_json(self.file(), {"version": -3, **shape(["qwen"], [])})
        self.assertEqual((botgraph.load(self.config)["version"], botgraph.load(self.config)["nodes"][0]["id"]), (0, "qwen"))
        botkeys.write_json(self.file(), {"version": 7, **shape(["qwen"], [])})
        self.assertEqual(botgraph.load(self.config)["version"], 7)


class RefusedTests(Case):
    def refuse(self, doc: Any) -> str:
        kept, problems = botgraph.save(self.config, doc)
        self.assertTrue(problems)
        self.assertEqual(kept, botgraph.default())
        self.assertFalse(self.file().exists(), problems)
        return problems[0]

    def test_what_cannot_run_is_refused_in_words_and_nothing_is_written(self):
        self.assertIn("没有叫 nobody 的 bot", self.refuse(shape([*TEAM, "nobody"])))
        self.assertIn("连线只能往下走", self.refuse(shape(TEAM, [*SHIPPED, ("glm54", "glm")])))
        # An intake is where work starts: nothing comes to it from another one.
        (self.config["bots_root"] / "m42").mkdir(parents=True)
        botkeys.write_json(self.config["bots_root"] / "m42" / "bot.json", {"role": "intake", "model": "MiniMax-M4", "provider": "minimax"})
        self.assertIn("m42 连不到 m4", self.refuse(shape([*TEAM, "m42"], [("m42", "m4")])))
        self.assertIn("绕成了一个圈", self.refuse(shape(TEAM, [*SHIPPED, ("qwen", "ds"), ("ds", "qwen")])))
        self.assertEqual(self.refuse(shape([])), "流程图上至少要留一个节点。")
        self.assertTrue(botgraph.save(self.config, {"nodes": 1, "edges": []})[1])
        # Only a ruling or a fix comes out: an intake, a locator or another way out cannot be joined to one.
        self.assertIn("m4 连不到 outspec", self.refuse(shape([*LIBRARY, *OUTLETS], [*DRAWN, ("m4", "outspec")])))
        self.assertIn("qwen 连不到 outgitlab", self.refuse(shape([*LIBRARY, *OUTLETS], [*DRAWN, ("qwen", "outgitlab")])))
        self.assertIn("outspec 连不到 fixer", self.refuse(shape([*LIBRARY, *OUTLETS], [*DRAWN, ("outspec", "fixer")])))
        # A bot that is said to take nothing at all cannot be on the flow.
        self.assertEqual(self.refuse(shape(TEAM, types={"qwen": []})), "qwen 至少要接一类事项：排障、使用咨询或需求。")
        self.assertIn("没有叫 outbox 的 bot", self.refuse(shape([*LIBRARY, "outbox"], DRAWN)))

    def test_whatever_comes_in_is_brought_to_the_kept_shape(self):
        kept, problems = botgraph.save(self.config, {
            "version": 99,
            "nodes": [
                {"id": "m4"}, {"id": "m4"}, {"id": "qwen", "x": 12.7, "y": -5}, {"id": "Bad-Id"}, {"id": "ds", "x": True, "y": "9"}, "junk", {"id": 7},
            ],
            "edges": [
                {"from": "m4", "to": "qwen"}, {"from": "m4", "to": "qwen"}, {"from": "m4", "to": "m4"}, {"from": "m4", "to": "ghost"},
                {"from": "m4", "to": "ds"}, {"to": "ds", "from": "qwen"}, {"from": ["m4"], "to": "ds"}, "junk",
            ],
        })
        self.assertEqual(problems, [])
        self.assertEqual(kept["nodes"], [{"id": "m4", "x": None, "y": None}, {"id": "qwen", "x": 12, "y": 0}, {"id": "ds", "x": None, "y": None}])
        self.assertEqual(edges_of(kept), {("m4", "qwen"), ("m4", "ds"), ("qwen", "ds")})
        self.assertEqual(kept["version"], 1)
        # What the page is given says who plays which part, and nothing it did not ask for.
        shown = botgraph.public(self.config)
        self.assertEqual([node["role"] for node in shown["nodes"]], ["intake", "locator", "locator"])
        self.assertEqual(set(shown), {"version", "nodes", "edges"})

    def test_what_a_way_out_is_told_is_kept_only_when_it_holds(self):
        kept, problems = botgraph.save(self.config, shape(
            ["glm54", "outgitlab", "outwebhook", "outspec"], [("glm54", "outgitlab"), ("glm54", "outwebhook"), ("glm54", "outspec")],
            types={"outgitlab": ["debug", "bogus", "debug"], "outwebhook": [], "outspec": ["debug", "consultation"]},
            settings={"outgitlab": {"branch": "release/2.0", "env": "HLJ_DEEP_WEBHOOK_URL"}, "outwebhook": {"env": "HLJ_DEEP_WEBHOOK_URL"}, "outspec": {"branch": "main"}},
        ))
        self.assertEqual(problems, [])
        by_id = {node["id"]: node for node in kept["nodes"]}
        # Only the kinds there are, each once. A way out said to take nothing takes what it was made for.
        self.assertEqual((by_id["outgitlab"]["types"], by_id["outwebhook"]["types"], by_id["outspec"]["types"]), (["debug"], ["consultation"], ["debug", "consultation"]))
        # What a way out is told is only what its own kind can use.
        self.assertEqual((by_id["outgitlab"]["settings"], by_id["outwebhook"]["settings"], "settings" in by_id["outspec"]), ({"branch": "release/2.0"}, {"env": "HLJ_DEEP_WEBHOOK_URL"}, False))
        # A branch that is not a branch's name, and a variable nobody keeps a robot's address in, are left out.
        botkeys.write_json(self.file(), {"version": 3, **shape(
            ["glm54", "outgitlab", "outwebhook"], [("glm54", "outgitlab"), ("glm54", "outwebhook")],
            settings={"outgitlab": {"branch": "main; rm -rf /"}, "outwebhook": {"env": "HOME"}},
        )})
        loaded = {node["id"]: node for node in botgraph.load(self.config)["nodes"]}
        self.assertEqual(("settings" in loaded["outgitlab"], "settings" in loaded["outwebhook"]), (False, False))


class PlanTests(Case):
    def test_the_part_an_item_goes_through_is_in_the_order_work_arrives(self):
        flow = botgraph.plan(shape(TEAM, [("m4", "qwen"), ("m4", "glm"), ("qwen", "ds"), ("ds", "glm54"), ("glm", "glm54")]), "m4")
        self.assertEqual(flow["nodes"], ["qwen", "glm", "ds", "glm54"])
        self.assertEqual(flow["up"], {"qwen": [], "glm": [], "ds": ["qwen"], "glm54": ["glm", "ds"]})
        self.assertEqual(flow["down"], {"m4": ["qwen", "glm"], "qwen": ["ds"], "glm": ["glm54"], "ds": ["glm54"], "glm54": []})
        self.assertEqual((flow["source"], flow["v"]), ("m4", 0))
        # From a locator in the middle of it, only what is below it is the item's way.
        below = botgraph.plan(shape(TEAM, [("m4", "qwen"), ("m4", "glm"), ("qwen", "ds"), ("ds", "glm54")]), "qwen")
        self.assertEqual((below["nodes"], below["up"], below["down"]), (["ds", "glm54"], {"ds": [], "glm54": ["ds"]}, {"qwen": ["ds"], "ds": ["glm54"], "glm54": []}))
        self.assertEqual(botgraph.plan(shape(TEAM, [("qwen", "glm54")]), "m4")["nodes"], [])
        # With no way out on the flow the plan says so, and an old item's plan reads the same.
        self.assertEqual((flow["outlets"], flow["types"], flow["settings"]), ({}, {}, {}))

    def test_the_plan_says_which_nodes_are_ways_out_what_they_take_and_what_they_are_told(self):
        flow = botgraph.plan(shipped(settings={"outgitlab": {"branch": "release"}}), "m4")
        self.assertEqual(flow["nodes"], ["qwen", "ds", "glm", "glm54", "fixer", "outwebhook", "outspec", "outgitlab"])
        self.assertEqual(flow["outlets"], {"outwebhook": "webhook", "outspec": "spec", "outgitlab": "gitlab"})
        self.assertEqual(flow["types"], {outlet: TAKES[outlet] for outlet in OUTLETS})
        self.assertEqual(flow["settings"], {"outwebhook": {}, "outspec": {}, "outgitlab": {"branch": "release"}})
        self.assertEqual((flow["up"]["fixer"], flow["up"]["outgitlab"], flow["down"]["glm54"], flow["down"]["outgitlab"]), (["glm54"], ["glm54", "fixer"], ["fixer", "outwebhook", "outspec", "outgitlab"], []))
        # A bot said to take one kind only has that said on the plan too.
        self.assertEqual(botgraph.plan(shape(TEAM, types={"glm54": ["consultation"]}), "m4")["types"], {"glm54": ["consultation"]})

    def test_the_team_is_whoever_stands_on_the_flow_and_the_library_is_everyone(self):
        botgraph.save(self.config, shape(["m4", "qwen", "glm54"], [("m4", "qwen"), ("qwen", "glm54")]))
        self.assertEqual([bot["id"] for bot in bothost.bots(self.config)], ["m4", "qwen", "glm54"])
        self.assertEqual([bot["id"] for bot in bothost.library(self.config)], LIBRARY)
        # The order kept is the order drawn, not the order the bots ship in.
        botgraph.save(self.config, shape(["glm54", "m4", "qwen"], [("m4", "qwen"), ("qwen", "glm54")]))
        self.assertEqual([bot["id"] for bot in bothost.bots(self.config)], ["glm54", "m4", "qwen"])
        # A node whose bot is not there any more is not a card, and does not take the flow down with it.
        (self.root / "bots" / "kimi9").mkdir(parents=True)
        botkeys.write_json(self.root / "bots" / "kimi9" / "bot.json", {"role": "judge", "model": "kimi-k2.9", "provider": "moonshot"})
        botgraph.save(self.config, shape(["m4", "qwen", "kimi9"], [("m4", "qwen"), ("qwen", "kimi9")]))
        (self.root / "bots" / "kimi9" / "bot.json").unlink()
        self.assertEqual([bot["id"] for bot in bothost.bots(self.config)], ["m4", "qwen"])
        self.assertEqual([node["id"] for node in botgraph.load(self.config)["nodes"]], ["m4", "qwen", "kimi9"])
        # A way out stands on the flow but is not a bot: the team does not count it, and the page is told its part.
        botgraph.save(self.config, shipped())
        self.assertEqual([bot["id"] for bot in bothost.bots(self.config)], LIBRARY)
        self.assertEqual([(node["id"], node["role"], node["outlet"]) for node in botgraph.public(self.config)["nodes"][-3:]], [(outlet, "outlet", botgraph.OUTLETS[outlet]) for outlet in OUTLETS])
        self.assertEqual(botgraph.parts(self.config)["outspec"], "outlet")

    def test_the_shipped_shape_passes_its_own_checks_and_ends_in_the_ways_out(self):
        self.assertEqual(botgraph.validate(botgraph.parts(self.config, botgraph.default()), botgraph.default()), [])
        flow = botgraph.plan(botgraph.default(), "m4")
        self.assertEqual([bot_id for bot_id in flow["nodes"] if not flow["down"][bot_id]], ["outwebhook", "outspec", "outgitlab"])
        self.assertEqual((flow["up"]["glm54"], flow["down"]["m4"]), (["qwen", "ds", "glm"], ["qwen", "ds", "glm"]))
        self.assertEqual((shipped()["nodes"], shipped()["edges"]), (botgraph.default()["nodes"], botgraph.default()["edges"]))

    def test_another_way_out_of_a_kind_already_there_stands_beside_it_under_a_name_of_its_own(self):
        kept, problems = botgraph.save(self.config, {
            "nodes": shipped()["nodes"] + [{"id": "webhook-2", "outlet": "webhook", "types": ["debug"], "settings": {"env": "HLJ_DEEP_WEBHOOK_URL"}}],
            "edges": [*shipped()["edges"], {"from": "glm54", "to": "webhook-2"}],
        })
        self.assertEqual((problems, kept["nodes"][-1]), ([], {"id": "webhook-2", "x": None, "y": None, "outlet": "webhook", "types": ["debug"], "settings": {"env": "HLJ_DEEP_WEBHOOK_URL"}}))
        standing = botgraph.load(self.config)
        flow = botgraph.plan(standing, "m4")
        self.assertEqual((flow["outlets"]["webhook-2"], flow["settings"]["webhook-2"]), ("webhook", {"env": "HLJ_DEEP_WEBHOOK_URL"}))
        self.assertEqual(botgraph.parts(self.config, standing)["webhook-2"], "outlet")
        self.assertEqual(botgraph.validate(botgraph.parts(self.config, standing), standing), [])
        # A node that says a kind there is not is no way out, and being neither bot nor way out it is not kept.
        dropped, problems = botgraph.save(self.config, {"nodes": standing["nodes"] + [{"id": "email-1", "outlet": "email"}], "edges": standing["edges"]})
        self.assertEqual((problems, "email-1" in [node["id"] for node in dropped["nodes"]]), ([], False))

    def test_the_old_files_that_named_ways_out_by_their_id_still_load(self):
        old = shipped()
        for node in old["nodes"]:
            node.pop("outlet", None)  # as a file written before a node said which way out it was
        botkeys.write_json(self.file(), {"version": 1, **old})
        loaded = botgraph.load(self.config)
        self.assertEqual([node["outlet"] for node in loaded["nodes"][-3:]], ["webhook", "gitlab", "spec"])
        self.assertEqual(botgraph.plan(loaded, "m4")["outlets"], {outlet: way for outlet, way in botgraph.OUTLETS.items()})


if __name__ == "__main__":
    unittest.main()
