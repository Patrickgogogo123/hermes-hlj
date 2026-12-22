#!/usr/bin/env python3
"""What the page works out for itself, run as it is written: who may be joined to whom, where a card goes, and what a way out is called."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

# The page is one script; the tests that run it need an engine, wherever this machine keeps it.
try:
    from .page_check import node_binary  # type: ignore[no-redef]
except ImportError:  # the tests run as loose modules: `python3 -m unittest discover -s tests`
    from page_check import node_binary

from panel_page import PAGE  # noqa: E402

# The team as it stood before there were ways out, and the team as it ships: the judge over the fixer and the three ways out.
TEAM = ["m4", "qwen", "ds", "glm", "glm54"]
ROLES = {"m4": "intake", "qwen": "locator", "ds": "locator", "glm": "locator", "glm54": "judge", "fixer": "fixer"}
SHIPPED = [("m4", "qwen"), ("m4", "ds"), ("m4", "glm"), ("qwen", "glm54"), ("ds", "glm54"), ("glm", "glm54")]
LIBRARY = [*TEAM, "fixer"]
OUTLETS = {"outwebhook": "webhook", "outgitlab": "gitlab", "outspec": "spec"}
DRAWN = [*SHIPPED, ("glm54", "fixer"), ("glm54", "outwebhook"), ("glm54", "outspec"), ("glm54", "outgitlab"), ("fixer", "outgitlab")]


def shipped() -> dict:
    """The shipped flow as the panel gives it to the page."""
    return {"version": 0, "nodes": [
        *[{"id": bot_id, "role": ROLES[bot_id]} for bot_id in LIBRARY],
        *[{"id": outlet, "role": "outlet", "outlet": way, "types": [kind]} for outlet, way, kind in (("outwebhook", "webhook", "consultation"), ("outgitlab", "gitlab", "debug"), ("outspec", "spec", "requirement"))],
    ], "edges": [{"from": a, "to": b} for a, b in DRAWN]}


# The page's own way of keeping text safe in markup, as the cards use it on every value they show.
ESC = r"""const esc=s=>String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));"""


def page_logic() -> str:
    """The parts of the page's script that work out where cards go and which may be joined, without a page around them."""
    script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)

    def between(start: str, end: str) -> str:
        a, b = script.index(start), script.index(end, script.index(start))
        return script[a:b]

    return "\n".join([
        between("const OUTLET=", "const STATE="),
        between("const LANES=", "const esc="),
        between("function outletOf(id){", "function thumb(b){"),
        between("function layout(flow,room){", "function selTools(){"),
        between("function selTools(){", "function wave(x1,y1,x2,y2){"),
        between("function flowNode(id){", "function moveWire(e){"),
    ])


def card_logic() -> str:
    """The parts that draw a card, name what stands on the flow, and say in a sentence how work goes down it."""
    script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)

    def between(start: str, end: str) -> str:
        a, b = script.index(start), script.index(end, script.index(start))
        return script[a:b]

    return "\n".join([
        between("function nameOf(id){", "function avatar(bot,cls){"),
        between("function nodeState(b){", "function layout(flow,room){"),
        between("function outletSecretHtml(", "async function showOutlet(id){"),
        between("function nextOutletId(way){", "async function showOutlet(id){"),
        between("function showSettingsTab(", "async function saveSoul(reset){"),
        between("const LANE_TEXT={", "document.addEventListener('click',async e=>{"),
    ])


def picker_logic() -> str:
    """The parts that choose a model out of the vendors' lists: what a dialog opens on, and what a pick fills in."""
    script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
    a, b = script.index("const esc="), script.index("const $=")
    c = script.index("function pickOpen(prefix,list,current,editable,maker){")
    return script[a:b] + "\n" + script[c:script.index("async function showSettings(id){", c)]


# What the panel answers for /api/models, small enough to read: two vendors, one model each.
LIST = {
    "ok": True,
    "vendors": [
        {"id": "zhipu", "name": "智谱 GLM", "provider": "zhipu", "ready": True, "key_name": "ZHIPU_API_KEY", "has_key": True, "logo": "/api/logos/zhipu",
         "models": [{"model": "glm-5.4", "name": "GLM 5.4", "note": "旗舰", "params": {"locator": {"reasoning_effort": "low"}, "judge": {"enable_thinking": True}}}]},
        {"id": "openai", "name": "OpenAI", "provider": "openai", "ready": True, "key_name": "OPENAI_API_KEY", "has_key": False, "logo": "/api/logos/openai",
         "models": [{"model": "gpt-6.3-astra", "name": "GPT 6.3 Astra", "note": "旗舰", "params": {"locator": {"reasoning_effort": "low"}, "judge": {"reasoning_effort": "high"}}}]},
    ],
}


class LayoutTests(unittest.TestCase):
    def run_logic(self, flow: dict, extra: str) -> dict:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        roles = {**ROLES, **{node["id"]: node["role"] for node in flow["nodes"] if node.get("role")}}
        check = (
            "const S={flow:" + json.dumps(flow) + ",flowLib:[]};"
            "const botById=id=>({id,role:" + json.dumps(roles) + "[id]});"
            "const api=async()=>({ok:false}),status=()=>{},$=()=>null,tick=async()=>{},nameOf=id=>id;"
            + page_logic()
            + "\nconst out=(" + extra + ");"
            "process.stdout.write(JSON.stringify(out));\n"
        )
        done = subprocess.run([engine, "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def places(self, flow: dict, room: int = 960, placed: dict | None = None) -> dict:
        for node in flow["nodes"]:
            spot = (placed or {}).get(node["id"])
            node.update({"x": spot[0], "y": spot[1]} if spot else {"x": None, "y": None})
        return self.run_logic(flow, "layout(S.flow," + str(room) + ")")

    def test_the_shipped_flow_is_laid_out_in_five_bands_with_the_single_cards_centred(self) -> None:
        plan = self.places(shipped())
        pos = plan["pos"]
        self.assertEqual([band["label"] for band in plan["bands"]], ["采集 · 分发", "定位", "裁定", "修复", "出口"])
        self.assertEqual([band["no"] for band in plan["bands"]], ["1", "2", "3", "4", "5"])
        self.assertTrue(all(plan["bands"][i]["top"] < plan["bands"][i + 1]["top"] for i in range(4)))
        # The fixer stands over the middle locator like the cards above it, and under the ruling.
        self.assertEqual((pos["m4"]["x"], pos["glm54"]["x"], pos["fixer"]["x"]), (pos["ds"]["x"], pos["ds"]["x"], pos["ds"]["x"]))
        self.assertLess(pos["glm54"]["y"], pos["fixer"]["y"])
        # Two ways out come straight from the ruling, on one row; the merge request waits for the fix, a row below.
        self.assertEqual(pos["outwebhook"]["y"], pos["outspec"]["y"])
        self.assertLess(pos["outwebhook"]["y"], pos["outgitlab"]["y"])
        self.assertEqual((pos["outwebhook"]["x"] + pos["outspec"]["x"] + 236) / 2, pos["ds"]["x"] + 118)
        self.assertEqual(pos["outgitlab"]["x"], pos["ds"]["x"])
        self.assertEqual(plan["h"], plan["bands"][4]["top"] + plan["bands"][4]["height"] + 24)
        self.assertFalse(any(card.get("placed") for card in pos.values()))

    def test_a_flow_with_no_way_out_is_laid_out_as_it_always_was(self) -> None:
        plan = self.places({"version": 0, "nodes": [{"id": bot_id, "role": ROLES[bot_id]} for bot_id in TEAM], "edges": [{"from": a, "to": b} for a, b in SHIPPED]})
        pos = plan["pos"]
        self.assertEqual([band["label"] for band in plan["bands"]], ["采集 · 分发", "定位", "裁定"])
        self.assertEqual([band["no"] for band in plan["bands"]], ["1", "2", "3"])
        # Top to bottom, each band below the one before.
        self.assertTrue(plan["bands"][0]["top"] < plan["bands"][1]["top"] < plan["bands"][2]["top"])
        self.assertEqual(len({pos[bot_id]["y"] for bot_id in ("qwen", "ds", "glm")}), 1)
        self.assertLess(pos["m4"]["y"], pos["qwen"]["y"])
        self.assertLess(pos["qwen"]["y"], pos["glm54"]["y"])
        # M4 and the judge sit over the middle locator.
        self.assertEqual((pos["m4"]["x"], pos["glm54"]["x"]), (pos["ds"]["x"], pos["ds"]["x"]))
        self.assertEqual(plan["w"], 960)
        self.assertEqual(plan["h"], plan["bands"][2]["top"] + plan["bands"][2]["height"] + 24)
        self.assertFalse(any(card.get("placed") for card in pos.values()))

    def test_the_watch_card_hangs_beside_the_intake_and_moves_no_bot(self) -> None:
        plan = self.places(shipped())
        pos = plan["pos"]
        # The watch is a card of the intake's band, a card's gap to the left of the first intake and on its row: nothing moves to make room for it.
        self.assertEqual((pos["monitor"]["x"] + 236 + 28, pos["monitor"]["y"]), (pos["m4"]["x"], pos["m4"]["y"]))
        self.assertEqual((pos["m4"]["x"], pos["glm54"]["x"]), (pos["ds"]["x"], pos["ds"]["x"]))
        self.assertEqual(plan["feed"], "m4")
        self.assertGreaterEqual(pos["monitor"]["x"], 16)
        self.assertEqual(plan["bands"][0]["height"], 14 * 2 + 184)
        # An intake the owner put somewhere keeps its watch beside it.
        moved = self.places(shipped(), placed={"m4": (600, 60)})
        self.assertEqual((moved["pos"]["monitor"]["x"], moved["pos"]["monitor"]["y"]), (moved["pos"]["m4"]["x"] - 236 - 28, moved["pos"]["m4"]["y"]))
        self.assertEqual((moved["pos"]["m4"]["x"], moved["pos"]["m4"]["y"]), (600, 60))
        # With no room on the left of a full row, the watch stands on the right of the intakes, on the canvas, and feeds the one next to it.
        full = self.places({"version": 0, "nodes": [{"id": "a", "role": "intake"}, {"id": "b", "role": "intake"}], "edges": []}, room=700)
        self.assertEqual((full["pos"]["a"]["x"], full["pos"]["b"]["x"]), (100, 364))
        self.assertEqual((full["pos"]["monitor"]["x"], full["pos"]["monitor"]["y"]), (364 + 236 + 28, 18 + 14))
        self.assertEqual(full["feed"], "b")
        self.assertEqual(full["w"], 880)
        # With no intake at all the band is still there for the watch alone, centred like a single card, and the band below starts under it.
        alone = self.places({"version": 0, "nodes": [{"id": "qwen", "role": "locator"}], "edges": []}, room=700)
        self.assertEqual([band["label"] for band in alone["bands"]], ["采集 · 分发", "定位"])
        self.assertEqual(alone["bands"][1]["top"], 18 + 14 * 2 + 184 + 58)
        self.assertEqual((alone["pos"]["monitor"]["x"], alone["pos"]["monitor"]["y"]), (alone["pos"]["qwen"]["x"], 18 + 14))
        self.assertEqual(alone["feed"], "")

    def test_no_two_cards_overlap_whatever_is_drawn(self) -> None:
        flows = [
            ([*TEAM], SHIPPED),
            ([*TEAM, "kimi"], [*SHIPPED, ("m4", "kimi"), ("kimi", "glm54")]),
            ([*TEAM, "kimi"], [*SHIPPED, ("m4", "kimi")]),  # joined to nobody
            ([*TEAM], [("m4", "qwen"), ("qwen", "ds"), ("ds", "glm"), ("glm", "glm54")]),  # one after another
            ([*TEAM, "kimi"], [*SHIPPED, ("glm54", "kimi"), ("qwen", "kimi")]),  # a judge under a judge
            ([*LIBRARY, *OUTLETS], DRAWN),
            ([*LIBRARY, *OUTLETS], [*DRAWN, ("glm54", "outgitlab"), ("fixer", "outwebhook")]),  # the ways out cross
            ([*LIBRARY, *OUTLETS], [*SHIPPED, ("glm54", "fixer")]),  # ways out joined to nothing
        ]
        for nodes, edges in flows:
            for placed in (None, {"ds": (0, 0)}, {"m4": (600, 300), "glm54": (60, 700)}):
                with self.subTest(nodes=nodes, placed=placed):
                    flow = {"version": 0, "nodes": [
                        {"id": bot_id, "role": "judge" if bot_id == "glm54" else ROLES.get(bot_id, "locator"), **({"outlet": OUTLETS[bot_id]} if bot_id in OUTLETS else {})} for bot_id in nodes
                    ], "edges": [{"from": a, "to": b} for a, b in edges]}
                    plan = self.places(flow, room=700, placed=placed)
                    cards = [(card["x"], card["y"]) for card in plan["pos"].values()]
                    for a, b in [(cards[i], cards[j]) for i in range(len(cards)) for j in range(i + 1, len(cards))]:
                        self.assertTrue(a[0] + 236 <= b[0] or b[0] + 236 <= a[0] or a[1] + 184 <= b[1] or b[1] + 184 <= a[1], (a, b))
                    # A card the owner put somewhere stays exactly there.
                    for bot_id, (x, y) in (placed or {}).items():
                        self.assertEqual((plan["pos"][bot_id]["x"], plan["pos"][bot_id]["y"]), (x, y))
                    # Everything is on the canvas, and the canvas is never narrower than the room.
                    self.assertTrue(all(x >= 0 and y >= 0 for x, y in cards))
                    self.assertGreaterEqual(plan["w"], 700)
                    self.assertGreaterEqual(plan["h"], max(y for _x, y in cards) + 184)

    def test_a_card_joined_to_nothing_stands_beside_the_others_of_its_part(self) -> None:
        plan = self.places({"version": 0, "nodes": [{"id": bot_id} for bot_id in (*TEAM, "kimi")], "edges": [{"from": a, "to": b} for a, b in SHIPPED]})
        self.assertEqual(plan["pos"]["kimi"]["y"], plan["pos"]["glm"]["y"])
        self.assertGreater(plan["pos"]["kimi"]["x"], plan["pos"]["glm"]["x"])
        # Two cards after one another in the same part are one below the other.
        chained = self.places({"version": 0, "nodes": [{"id": bot_id} for bot_id in TEAM], "edges": [{"from": a, "to": b} for a, b in [("m4", "qwen"), ("qwen", "ds"), ("ds", "glm54")]]})
        self.assertGreater(chained["pos"]["ds"]["y"], chained["pos"]["qwen"]["y"])
        self.assertGreater(chained["pos"]["glm54"]["y"], chained["pos"]["ds"]["y"])

    def test_a_narrow_page_scrolls_rather_than_squeezes_and_a_wide_one_centres(self) -> None:
        flow = {"version": 0, "nodes": [{"id": bot_id} for bot_id in (*TEAM, "kimi")], "edges": [{"from": a, "to": b} for a, b in SHIPPED]}
        narrow = self.places(flow, room=340)
        self.assertGreater(narrow["w"], 340)
        self.assertEqual(narrow["pos"]["qwen"]["x"], 16)
        wide = self.places(flow, room=1500)
        self.assertEqual(wide["w"], 1500)
        # The four across are centred in the room.
        middle = (wide["pos"]["qwen"]["x"] + wide["pos"]["kimi"]["x"] + 236) / 2
        self.assertEqual(middle, 750)


class LinkRuleTests(unittest.TestCase):
    def why(self, edges: list[tuple[str, str]], start: str, end: str, nodes: list[str] = TEAM) -> str:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        roles = {**ROLES, "m42": "intake", "kimi": "judge"}
        cards = [{"id": bot_id, **({"role": "outlet", "outlet": OUTLETS[bot_id]} if bot_id in OUTLETS else {})} for bot_id in nodes]
        check = (
            "const S={flow:{version:0,nodes:" + json.dumps(cards) + ",edges:" + json.dumps([{"from": a, "to": b} for a, b in edges]) + "},flowLib:[]};"
            "const botById=id=>{const c=" + json.dumps(cards) + ".find(x=>x.id===id);return c&&c.role!=='outlet'?{id,role:" + json.dumps(roles) + "[id]}:null;};"
            "const api=async()=>({ok:false}),status=()=>{},$=()=>null,tick=async()=>{},nameOf=id=>id;"
            + page_logic()
            + "\nprocess.stdout.write(canLink(" + json.dumps(start) + "," + json.dumps(end) + "));\n"
        )
        done = subprocess.run([engine, "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_a_line_runs_downwards_only_and_never_round_in_a_circle(self) -> None:
        # An intake may hand straight to a judge, and a locator to a locator.
        self.assertEqual(self.why(SHIPPED, "m4", "glm54"), "")
        self.assertEqual(self.why(SHIPPED, "qwen", "ds"), "")
        self.assertIn("已经连上了", self.why(SHIPPED, "m4", "qwen"))
        self.assertIn("连不到自己", self.why(SHIPPED, "qwen", "qwen"))
        self.assertIn("只能往下走", self.why(SHIPPED, "glm54", "glm"))
        # An intake is where work starts.
        self.assertIn("只能往下走", self.why(SHIPPED, "m42", "m4", [*TEAM, "m42"]))
        self.assertIn("绕成一个圈", self.why([*SHIPPED, ("qwen", "ds")], "ds", "qwen"))
        # A judge may hand its ruling to a judge below it.
        self.assertEqual(self.why(SHIPPED, "glm54", "kimi", [*TEAM, "kimi"]), "")
        # A ruling and a fix may come out of the flow; the fix to the same way out as the ruling above it.
        self.assertEqual(self.why([edge for edge in DRAWN if edge != ("glm54", "outgitlab")], "glm54", "outgitlab", [*LIBRARY, *OUTLETS]), "")
        self.assertEqual(self.why(DRAWN, "fixer", "outwebhook", [*LIBRARY, *OUTLETS]), "")
        self.assertEqual(self.why(DRAWN, "fixer", "outspec", [*LIBRARY, *OUTLETS]), "")
        # Nobody else may, and nothing leads on from a way out.
        self.assertIn("只有裁定和修复能连到出口", self.why(DRAWN, "qwen", "outspec", [*LIBRARY, *OUTLETS]))
        self.assertIn("只有裁定和修复能连到出口", self.why(DRAWN, "m4", "outwebhook", [*LIBRARY, *OUTLETS]))
        self.assertIn("出口是流程的终点", self.why(DRAWN, "outgitlab", "glm54", [*LIBRARY, *OUTLETS]))
        self.assertIn("出口是流程的终点", self.why(DRAWN, "outspec", "outgitlab", [*LIBRARY, *OUTLETS]))
        self.assertIn("已经连上了", self.why(DRAWN, "glm54", "outwebhook", [*LIBRARY, *OUTLETS]))


class OutletCardTests(unittest.TestCase):
    """What the page says of a way out, from what the panel answers: its card, and how work goes down a flow that has ways out."""

    def run_page(self, flow: dict, extra: str, outlets: list[dict] | None = None, bots: list[dict] | None = None) -> dict:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        check = (
            "const S={flow:" + json.dumps(flow) + ",flowLib:[],flowOutlets:" + json.dumps(outlets or []) + ",bots:" + json.dumps(bots or []) + ",sel:null,editing:false};"
            "const botById=id=>S.bots.find(b=>b.id===id)||null;"
            "const api=async()=>({ok:false}),status=()=>{},$=()=>null,tick=async()=>{},plain=s=>s,icon=name=>'<i class=\"i-'+name+'\"></i>';" + ESC +
            "const TYPE_LABEL={debug:'排障',consultation:'使用咨询',requirement:'需求'},STATE={};"
            + card_logic() + page_logic()
            + "\nconst out=(" + extra + ");"
            "process.stdout.write(JSON.stringify(out));\n"
        )
        done = subprocess.run([engine, "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_way_out_is_drawn_as_a_card_that_says_what_it_takes_and_whether_it_is_ready(self) -> None:
        flow = shipped()
        outlets = [
            {"id": "outwebhook", "way": "webhook", "name": "群消息", "types": ["consultation"], "configured": False, "detail": "还没有配置群的机器人地址"},
            {"id": "outgitlab", "way": "gitlab", "name": "GitLab MR", "types": ["debug"], "configured": True, "detail": "git.example.test"},
            {"id": "outspec", "way": "spec", "name": "spec.md", "types": ["requirement"], "configured": True, "detail": ""},
        ]
        out = self.run_page(flow, "{webhook:nodeHtml(cardOf('outwebhook'),{x:1,y:2}),gitlab:nodeHtml(cardOf('outgitlab'),{x:1,y:2}),spec:nodeHtml(cardOf('outspec'),{x:1,y:2}),names:[nameOf('outwebhook'),nameOf('fixer'),cardOf('outwebhook').role,cardOf('nobody')]}", outlets, [{"id": bot_id, "name": bot_id, "role": ROLES[bot_id]} for bot_id in LIBRARY])
        self.assertIn('class="node outlet nokey"', out["webhook"])
        self.assertIn("没配置", out["webhook"])
        self.assertIn("接：使用咨询", out["webhook"])
        self.assertIn('data-outlet="webhook"', out["webhook"])
        self.assertIn("把给同事的回复推到群里", out["webhook"])
        self.assertIn("还没有配置群的机器人地址", out["webhook"])
        self.assertIn('class="node outlet done"', out["gitlab"])
        self.assertIn("接：排障", out["gitlab"])
        self.assertNotIn('title="按住拖到另一张卡片', out["spec"])
        self.assertEqual(out["names"], ["出口「群消息」", "fixer", "outlet", None])

    def test_the_selection_tools_name_a_way_out_and_the_work_it_takes(self) -> None:
        flow = shipped()
        out = self.run_page(flow, "(()=>{S.sel='node:outspec';const a=selTools();S.sel='edge:glm54>outwebhook';return {a,b:selTools()};})()", [{"id": "outspec", "way": "spec", "name": "spec.md", "types": ["requirement"], "configured": True}])
        self.assertIn("已选：spec.md", out["a"])
        self.assertIn('data-act="edit-drop"', out["a"])
        self.assertIn("已选：glm54 → 群消息", out["b"])

    def test_a_second_way_out_of_a_kind_gets_a_name_of_its_own(self) -> None:
        flow = shipped()
        flow["nodes"] = [*flow["nodes"], {"id": "webhook", "role": "outlet", "outlet": "webhook"}]
        out = self.run_page(flow, "({plain:nextOutletId('gitlab'),numbered:nextOutletId('webhook'),third:nextOutletId('spec')})", [])
        self.assertEqual((out["plain"], out["numbered"], out["third"]), ("gitlab", "webhook-2", "spec"))

    def test_a_model_that_dumps_its_markup_as_text_is_shown_as_a_word_not_the_dump(self) -> None:
        flow = shipped()
        bots = [{"id": "m4", "name": "M4", "role": "intake"}, {"id": "ds", "name": "DS", "role": "locator"}]
        dump = '<｜DSML｜ calls>\n<｜DSML｜ invoke name="ask_owner">'
        extra = "({dump:words({who:'ds',role:'bot',text:" + json.dumps(dump) + "}),ok:words({who:'ds',role:'bot',text:'报告已交'}),ask:words({who:'m4',role:'request',text:'M4：派给你一件事'})})"
        out = self.run_page(flow, extra, [], bots)
        self.assertEqual(out["dump"], "（这条输出没有按约定的格式来，原始内容已略去。）")
        self.assertEqual(out["ok"], "报告已交")
        self.assertEqual(out["ask"], "派给你一件事")

    def test_the_advanced_pane_shows_the_known_keys_and_keeps_the_rest_as_json(self) -> None:
        flow = shipped()
        cfg = {"params": {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000, "top_p": 0.9}, "defaults": {"reasoning_effort": "low"}}
        out = self.run_page(flow, "({fields:paramsFields(" + json.dumps(cfg) + ",'')})", [])
        fields = out["fields"]
        # The known keys have controls of their own, pre-set from the bot's parameters.
        self.assertIn('value="high"', fields)
        self.assertIn('<option value="on" selected>', fields)
        self.assertIn('value="16000"', fields)
        # Anything else is kept in the JSON box, whole (the box's content is HTML-escaped on the way out).
        self.assertIn('&quot;top_p&quot;: 0.9', fields)
        self.assertNotIn('reasoning_effort', fields.split("其它参数")[1].split("</textarea>")[0])
        # With no parameters of its own, the pane shows the model's defaults and an empty JSON box.
        low = self.run_page(flow, "({fields:paramsFields({params:{},defaults:" + json.dumps(cfg["defaults"]) + "},'')})", [])
        self.assertIn('value="" checked', low["fields"])
        self.assertIn('>{}</textarea>', low["fields"])

    def test_the_tour_steps_are_well_formed_and_the_card_has_the_buttons(self) -> None:
        flow = shipped()
        roles = {"m4": "intake", "qwen": "locator", "ds": "locator", "glm": "locator", "glm54": "judge", "fixer": "fixer", "outwebhook": "outlet", "outgitlab": "outlet", "outspec": "outlet"}
        flow["nodes"] = [{**n, "role": roles[n["id"]]} for n in flow["nodes"]]
        bots = [{"id": b, "name": b, "role": roles.get(b, "locator")} for b in ["m4", "qwen", "ds", "glm", "glm54", "fixer"]]
        out = self.run_page(flow, "(()=>{TOUR=tourSteps();return {n:TOUR.length,formed:TOUR.every(s=>typeof s.title==='string'&&!!s.title&&typeof s.text==='string'&&!!s.text&&('sel' in s)),laneSteps:TOUR.filter(s=>s.sel&&s.sel.indexOf('lane-band')>=0).length,card0:tourCardHtml(TOUR[0],0),last:tourCardHtml(TOUR[TOUR.length-1],TOUR.length-1),noNames:TOUR.every(s=>!/(M4|GLM ?5\\.4|千问|Qwen)/.test(s.title+s.text))};})()", [], bots)
        self.assertGreaterEqual(out["n"], 11)
        self.assertTrue(out["formed"])
        self.assertEqual(out["laneSteps"], 5)
        self.assertTrue(out["noNames"])
        self.assertIn("跳过", out["card0"])
        self.assertIn("下一步", out["card0"])
        self.assertNotIn("上一步", out["card0"])
        self.assertIn("完成", out["last"])
        self.assertNotIn("下一步", out["last"])
        self.assertIn("上一步", out["last"])

    def test_a_way_out_that_asks_for_a_secret_asks_for_it_like_a_bot_does(self) -> None:
        flow = shipped()
        out = self.run_page(flow, "({gitlab:outletSecretHtml('gitlab',''),webhook:outletSecretHtml('webhook',' disabled'),spec:outletSecretHtml('spec','')})", [])
        # GitLab's is typed blind; the group's address is a long paste the owner reads while typing it.
        self.assertIn('type="password"', out["gitlab"])
        self.assertIn("GITLAB_TOKEN", out["gitlab"])
        self.assertIn('data-act="outlet-check"', out["gitlab"])
        self.assertIn('data-act="outlet-secret-save"', out["gitlab"])
        self.assertNotIn("只写进本机的 .env", out["gitlab"])
        self.assertNotIn("粘贴，保存后不再显示", out["gitlab"])
        self.assertIn('type="text"', out["webhook"])
        self.assertIn("disabled", out["webhook"])
        self.assertNotIn('data-act="outlet-secret-save"', out["webhook"])
        self.assertEqual(out["spec"], "")


class PickTests(unittest.TestCase):
    """The picker as the settings dialog uses it: GLM 5.4's dialog, with glm-5.3-flash in the box and the zhipu provider chosen."""

    def pick(self, steps: str, current: str = "glm-5.3-flash", editable: bool = True, answer: dict = LIST, maker: str = "zhipu") -> dict:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        check = (
            "const S={settings:{id:'glm54'}};"
            "const els={'set-model':{value:" + json.dumps(current) + "},'set-provider':{value:'zhipu'},'set-pick':{innerHTML:''}};"
            "const $=sel=>els[sel.slice(1)]||null;"
            "const botById=id=>({id:'glm54',role:'judge'}),previewName=()=>{},addKeyNote=()=>{};"
            + picker_logic()
            + "\nS.pick=pickOpen('set'," + json.dumps(answer) + "," + json.dumps(current) + "," + json.dumps(editable) + "," + json.dumps(maker) + ");\n"
            + steps + "\n"
            "process.stdout.write(JSON.stringify({vendor:S.pick.vendor,model:S.pick.model,params:S.pick.params,provider:els['set-provider'].value,box:els['set-model'].value,html:els['set-pick'].innerHTML}));\n"
        )
        done = subprocess.run([engine, "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_row_opens_on_the_vendor_of_the_model_in_the_box(self) -> None:
        # glm-5.3-flash is no preset, but it is Zhipu's: the row opens on Zhipu, with nothing marked as picked.
        out = self.pick("renderPick();")
        self.assertEqual((out["vendor"], out["model"], out["params"]), ("zhipu", "", None))
        # Both vendors are there with their marks, the model's maker is marked, and that vendor's models are listed.
        self.assertIn('class="vchip on" data-vendor="zhipu"', out["html"])
        self.assertIn('src="/api/logos/openai"', out["html"])
        self.assertIn('data-model="glm-5.4"', out["html"])
        self.assertNotIn('data-model="gpt-6.3-astra"', out["html"])
        # A model that is a preset is marked as the one in the box.
        self.assertEqual(self.pick("", current="glm-5.4")["model"], "glm-5.4")
        # A model made by a vendor that is not in the row opens it on the first one.
        self.assertEqual(self.pick("", current="my-model", maker="")["vendor"], "zhipu")
        self.assertEqual(self.pick("", current="my-model", maker="nobody")["vendor"], "zhipu")

    def test_a_preset_fills_in_the_provider_the_model_and_the_parameters_of_the_parts_the_bot_plays(self) -> None:
        out = self.pick("S.pick.vendor='openai';renderPick();pickPreset('gpt-6.3-astra');")
        self.assertEqual((out["vendor"], out["model"], out["provider"], out["box"]), ("openai", "gpt-6.3-astra", "openai", "gpt-6.3-astra"))
        # GLM 5.4 is a judge: it is sent what a judge sends this model.
        self.assertEqual(out["params"], {"reasoning_effort": "high"})
        self.assertIn('class="preset on" data-model="gpt-6.3-astra"', out["html"])
        self.assertIn("还没有 OPENAI_API_KEY", out["html"])
        # The vendor's row now shows OpenAI's models alone.
        self.assertNotIn('data-model="glm-5.4"', out["html"])

    def test_a_model_typed_by_hand_is_no_longer_the_preset(self) -> None:
        out = self.pick(
            "S.pick.vendor='openai';renderPick();pickPreset('gpt-6.3-astra');"
            "els['set-model'].value='my-model';pickTyped('set');followVendor('set','zhipu');"
        )
        # The bot keeps whatever parameters it had, and the vendors follow the model being typed again.
        self.assertEqual((out["params"], out["model"], out["vendor"]), (None, "", "zhipu"))
        out = self.pick("S.pick.vendor='openai';renderPick();pickPreset('gpt-6.3-astra');followVendor('set','zhipu');")
        self.assertEqual(out["vendor"], "openai")
        # Typing on a model that is still the preset changes nothing.
        self.assertEqual(self.pick("S.pick.vendor='openai';renderPick();pickPreset('gpt-6.3-astra');pickTyped('set');")["params"], {"reasoning_effort": "high"})

    def test_nothing_can_be_picked_where_the_form_cannot_be_changed_or_nothing_is_offered(self) -> None:
        out = self.pick("S.pick.vendor='openai';pickPreset('gpt-6.3-astra');renderPick();", editable=False)
        self.assertEqual((out["model"], out["params"], out["provider"], out["box"]), ("", None, "zhipu", "glm-5.3-flash"))
        self.assertIn("disabled", out["html"])
        out = self.pick("renderPick();", answer={"ok": False})
        self.assertEqual((out["vendor"], out["html"]), ("", ""))


CHAT_MARK_START = "const chat={busy:false,hist:[],model:'',hasKey:null,sig:''};"
CHAT_MARK_END = "function closeOverlay(){"


def chat_logic() -> str:
    """The main chat and the GitLab dialog as the page runs them, with the renderMain that picks a page by S.view."""
    script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
    a = script.index(CHAT_MARK_START)
    b = script.index(CHAT_MARK_END, a)
    c = script.index("function renderMain(){")
    d = script.index("function closePanes(){$('#sidebar')", c)
    e = script.index("function closeOverlay(){")
    g = script.index("function askCancel(){", e)
    return script[a:b] + "\n" + script[c:d] + "\n" + script[e:g]


def theme_logic() -> str:
    """The three colour settings and how one of them is put on the page."""
    script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
    a = script.index("const theme={mode:'system'};")
    b = script.index("function init(){", a)
    return script[a:b]


def state_view() -> str:
    """The S the page starts with, to read the view it opens on."""
    script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
    a = script.index("const S={")
    b = script.index("function botById(id){", a)
    return script[a:b]


def pull_state(running: bool, done: int, total: int, current: str = "", **extra) -> dict:
    """What the panel answers for a pull in progress: running until the last repo is done."""
    state = {"ok": True, "running": running, "job": "j1", "total": total, "done": done, "current": current, "cloned": 0, "updated": 0,
             "current_count": 0, "skipped": 0, "failed": 0, "problems": [], "started_at": "2026-12-18 10:00:00", "ended_at": "", "error": ""}
    state.update(extra)
    return state


class ChatAndGitlabTests(unittest.TestCase):
    """The main chat and the GitLab account dialog: what the page opens on, what it sends, and what it never shows."""

    SECRET = "glpat-NOT-A-REAL-TOKEN-7f3a"

    GITLAB_STATUS = {"ok": True, "host": "git.hunliji.com", "default_host": "git.hunliji.com", "has_token": True, "from_shell": False,
                     "account": "zhangsan", "repo_root": "/srv/hlj/repos", "default_root": "/home/hlj/.hlj/repos", "repos": 12}

    def run_chat(self, answers: dict, steps: str, demo: bool = False) -> dict:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        harness = "\n".join([
            "let demo=" + json.dumps(demo) + ";",
            "const calls=[],statuses=[],queue=[],delays=[];let timerId=1,ticked=0,defer=null;",
            "const S={view:'flow',split:50,mainBuilt:false,item:null,itemData:null,mainKey:'',itemSig:'',flowSig:'',editing:false,sel:null};",
            "const mk=id=>({id,innerHTML:'',textContent:'',hidden:false,disabled:false,value:'',scrollTop:0,scrollHeight:0,attrs:{},className:'',"
            "setAttribute(k,v){this.attrs[k]=v;},getAttribute(k){return this.attrs[k];},"
            "classList:{on:false,toggle(c,f){if(c==='on')this.on=!!f;},add(){},remove(){}},focus(){}});",
            "const els=new Proxy({},{get:(t,k)=>{if(typeof k==='string'&&!(k in t))t[k]=mk(k);return t[k];}});",
            "const $=sel=>{const id=String(sel||'').replace(/^#/,'');return els[id]||(els[id]=mk(id));};",
            "const rootStyle={props:{},setProperty(k,v){this.props[k]=v;}};"
            "const document={body:{dataset:{}},documentElement:{dataset:{},style:rootStyle},hidden:false,getElementById:id=>els[id]||null};",
            "const window={scrollTo(){}};",
            "const status=(t,err)=>statuses.push([String(t||''),!!err]);",
            "const isDemo=()=>demo;",
            "const tick=async()=>{ticked++;};",
            "const setTimeout=(fn,ms)=>{delays.push(ms);const id=timerId++;queue.push({id,fn});return id;};",
            "const clearTimeout=id=>{const i=queue.findIndex(x=>x.id===id);if(i>=0)queue.splice(i,1);};",
            "const POST={method:'POST',headers:{'Content-Type':'application/json'},body:'{}'};",
            "const icon=()=>'';",
            "const renderItem=()=>{},renderFlow=()=>{},renderSide=()=>{},closePanes=()=>{},relayout=()=>{},tour={on:false},tourEnd=()=>{};",
            "const localStorage={v:{},setItem(k,x){this.v[k]=x;},getItem(k){return this.v[k]||null;}};",
            ESC,
            "const answers=" + json.dumps(answers) + ";",
            "const seen={};",
            "const api=async(url,opt)=>{const method=(opt&&opt.method)||'GET';const body=opt&&opt.body?JSON.parse(opt.body):null;calls.push({url,method,body});"
            "const k=method+' '+url,a=answers[k];if(a===undefined)return {ok:false,error:'no route '+k};"
            "if(a==='DEFER')return new Promise(r=>{defer=r;});"
            "if(Array.isArray(a)){const i=seen[k]||0;seen[k]=i+1;return a[Math.min(i,a.length-1)];}"
            "return a;};",
            "const flush=async()=>{for(let i=0;i<10;i++)await new Promise(r=>setImmediate(r));};",
            "const pump=async()=>{const q=queue.splice(0);for(const x of q)await x.fn();await flush();};",
            "const release=x=>{const d=defer;defer=null;if(d)d(x);};",
            "const report=o=>process.stdout.write(JSON.stringify(o));",
            chat_logic(),
            "(async()=>{",
            steps,
            "})().catch(e=>{process.stdout.write(JSON.stringify({error:String((e&&e.stack)||e)}));});",
        ])
        done = subprocess.run([engine, "-"], input=harness, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertNotIn("error", out, out.get("error"))
        return out

    def test_the_page_opens_on_the_main_chat_and_shows_the_panel_s_record(self) -> None:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        done = subprocess.run([engine, "-"], input=state_view() + "\nprocess.stdout.write(JSON.stringify([S.view,Object.keys(S).includes('focus')]));\n", text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        # 两栏并排是出厂的样子：左边主聊天，右边流程图；没有别的排法可选。
        self.assertEqual(json.loads(done.stdout), ["flow", False])

        answers = {
            "GET /api/assist": {"ok": True, "provider": "zhipu", "model": "glm-5.4", "key_name": "ZHIPU_API_KEY", "has_key": True, "from_shell": False},
            "GET /api/assist/history": {"ok": True, "history": [
                {"role": "user", "text": "<b>#12 到哪一步了</b>"},
                {"role": "assistant", "text": "在查日志 <script>alert(1)</script>", "actions": ["<i>看了</i> #12", "派了定位"]},
                {"role": "assistant", "text": "<img src=x onerror=1>", "err": True},
            ]},
        }
        steps = (
            "renderMain();await flush();"
            "const first={html:els.main.innerHTML,log:els['chat-log'].innerHTML,view:document.body.dataset.view,focus:document.body.dataset.focus||'',"
            "model:els['chat-model'].textContent,modelHidden:els['chat-model'].hidden,"
            "right:els.right.innerHTML,calls:calls.map(c=>c.method+' '+c.url)};"
            "report({first});"
        )
        out = self.run_chat(answers, steps)
        first = out["first"]
        self.assertEqual((first["view"], first["focus"]), ("flow", ""))
        for piece in ('<div class="split" id="split">', 'id="pane-chat"', 'id="divider"', 'id="pane-flow"', '<div class="chat" id="chat">', "主聊天", "清空对话", "GitLab 账号", 'id="chat-text"', 'id="chat-send"'):
            self.assertIn(piece, first["html"])
        self.assertIn("GET /api/assist/history", first["calls"])
        self.assertIn("GET /api/assist", first["calls"])
        self.assertEqual(first["model"], "glm-5.4")
        self.assertFalse(first["modelHidden"])
        self.assertIn('id="flow"', first["right"])
        log = first["log"]
        # The owner's words lean right, the assistant's lean left; every word is escaped rather than run as markup.
        self.assertIn('class="chat-line me"', log)
        self.assertIn("&lt;b&gt;#12 到哪一步了&lt;/b&gt;", log)
        self.assertNotIn("<b>#12", log)
        self.assertIn('class="chat-line bot"', log)
        self.assertIn('class="chat-acts"', log)
        self.assertIn("&lt;i&gt;看了&lt;/i&gt; #12", log)
        self.assertIn("派了定位", log)
        self.assertNotIn("<i>看了</i>", log)
        self.assertNotIn("<script>alert(1)</script>", log)
        self.assertIn('class="chat-line bot err"', log)
        self.assertIn("&lt;img src=x onerror=1&gt;", log)
        self.assertNotIn("<img src=x", log)
        # 两栏一直都在：左边主聊天，右边流程图。
        self.assertIn('id="pane-chat"', first["html"])
        self.assertIn('id="pane-flow"', first["html"])

        # A model with no key yet is marked missing instead of quietly showing only the model's name.
        missing = self.run_chat(
            {"GET /api/assist": {"ok": True, "model": "glm-5.4", "has_key": False},
             "GET /api/assist/history": {"ok": True, "history": []}},
            "renderMain();await flush();report({tag:els['chat-model'].textContent,hidden:els['chat-model'].hidden,log:els['chat-log'].innerHTML});",
        )
        self.assertIn("缺密钥", missing["tag"])
        self.assertIn("glm-5.4", missing["tag"])
        self.assertFalse(missing["hidden"])
        # 空着的主聊天不再放说明文字。
        self.assertEqual(missing["log"], "")

    def test_the_floating_assistant_is_gone_and_the_chat_and_the_flow_stand_side_by_side(self) -> None:
        for gone in ("assist-fab", "ASSIST_STORE", "hlj-assist", 'id="assist"', "assistToggle", "assistSend", "assistLoad", "assistRender", "assistLine", 'class="assist'):
            self.assertNotIn(gone, PAGE)
        # 本机只记三样：配色、分栏的比例、引导看过没有。
        keys = set(re.findall(r"localStorage\.(?:getItem|setItem)\('([^']+)'", PAGE))
        self.assertEqual(keys, {"hlj-theme", "hlj-split", "hlj-tour"})
        # 顶栏只有「并排」：没有主聊天、流程图两个单栏选项，也没有切换它们的代码和样式。
        self.assertIn('<span id="view-both" class="on">并排</span>', PAGE)
        for gone in ('id="view-chat"', 'id="view-flow"', 'data-act="view-', "setView", "syncViewTabs", "data-focus", "S.focus"):
            self.assertNotIn(gone, PAGE)
        self.assertRegex(PAGE, r"view:\s*'flow'")
        # 分隔条和两栏都在样式里，任何宽度下都并排。
        self.assertIn('class="divider"', PAGE)
        # 右栏放不下整张流程图时，整张等比缩小：包一层按缩小后的尺寸占位，连线和拖动都按画布自己的像素算。
        self.assertIn('class="canvas-wrap"', PAGE)
        self.assertIn("data-scale=", PAGE)
        self.assertIn("function flowScale(){", PAGE)
        self.assertIn("el.offsetLeft", PAGE)
        self.assertIn("grid-template-columns:minmax(0,var(--chat,50%)) 12px minmax(0,1fr)", PAGE)
        self.assertIn('id="gitlab-token" type="password"', PAGE)
        self.assertIn("/api/gitlab/account", PAGE)
        self.assertIn("/api/gitlab/pull", PAGE)

    def test_the_divider_decides_how_much_of_the_room_the_chat_takes(self) -> None:
        answers = {
            "GET /api/assist": {"ok": True, "model": "glm-5.4", "has_key": True},
            "GET /api/assist/history": {"ok": True, "history": []},
        }
        out = self.run_chat(
            answers,
            "renderMain();await flush();"
            "setSplit(30);const a={split:S.split,css:rootStyle.props['--chat'],saved:localStorage.v['hlj-split']||''};"
            "setSplit(90,false);const b={split:S.split,css:rootStyle.props['--chat'],saved:localStorage.v['hlj-split']};"
            "setSplit(10);const c={split:S.split,css:rootStyle.props['--chat'],saved:localStorage.v['hlj-split']};"
            "report({a,b,c});",
        )
        # 拖的时候只改宽度，松手（或者用键盘调）才记下来；两头都留着一截，不会把哪一栏挤没。
        self.assertEqual((out["a"]["split"], out["a"]["css"], out["a"]["saved"]), (30, "30.00%", "30"))
        self.assertEqual((out["b"]["split"], out["b"]["css"], out["b"]["saved"]), (72, "72.00%", "30"))
        self.assertEqual((out["c"]["split"], out["c"]["saved"]), (28, "28"))

    def test_the_colours_follow_the_system_until_the_owner_picks_one(self) -> None:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        check = "\n".join([
            "const els={};const $=s=>els[String(s).slice(1)]||(els[String(s).slice(1)]={innerHTML:'',attrs:{},setAttribute(k,v){this.attrs[k]=v;}});",
            "const document={documentElement:{dataset:{}}};",
            "let dark=false;const window={matchMedia:()=>({get matches(){return dark;},addEventListener(){},addListener(){}})};",
            "const icon=n=>'<i>'+n+'</i>';",
            theme_logic(),
            "applyTheme();const a={theme:document.documentElement.dataset.theme,icon:els.theme.innerHTML,label:els.theme.attrs['aria-label']};",
            "dark=true;applyTheme();const b={theme:document.documentElement.dataset.theme};",
            "theme.mode='light';applyTheme();const c={theme:document.documentElement.dataset.theme};",
            "theme.mode='dark';applyTheme();const d={theme:document.documentElement.dataset.theme};",
            "process.stdout.write(JSON.stringify({a,b,c,d}));",
        ])
        done = subprocess.run([engine, "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        # 跟系统：系统是浅色就是浅色，系统换成深色，页面跟着换；自己挑了哪一档，就不再跟系统变。
        self.assertEqual(out["a"]["theme"], "light")
        self.assertIn("auto", out["a"]["icon"])
        self.assertIn("跟随系统", out["a"]["label"])
        self.assertEqual(out["b"]["theme"], "dark")
        self.assertEqual(out["c"]["theme"], "light")
        self.assertEqual(out["d"]["theme"], "dark")

    def test_sending_posts_only_the_text_and_refreshes_the_overview(self) -> None:
        answers = {
            "GET /api/assist": {"ok": True, "model": "glm-5.4", "has_key": True},
            "GET /api/assist/history": {"ok": True, "history": []},
            "POST /api/assist": {"ok": True, "reply": "建好了，<b>新 bot</b> 在定位带上。", "actions": ["建了 bot", "连了线"]},
        }
        out = self.run_chat(
            answers,
            "renderMain();await flush();els['chat-text'].value=' 建一个定位 bot ';await chatSend();"
            "const posts=calls.filter(c=>c.url==='/api/assist'&&c.method==='POST');"
            "report({posts:posts.map(c=>c.body),keys:Object.keys(posts[0].body),ticked,log:els['chat-log'].innerHTML,box:els['chat-text'].value,send:els['chat-send'].disabled});",
        )
        self.assertEqual(out["posts"], [{"text": "建一个定位 bot"}])
        self.assertEqual(out["keys"], ["text"])
        self.assertEqual(out["ticked"], 1)
        self.assertEqual(out["box"], "")
        self.assertFalse(out["send"])
        self.assertIn("建好了，&lt;b&gt;新 bot&lt;/b&gt; 在定位带上。", out["log"])
        self.assertNotIn("<b>新 bot</b>", out["log"])
        self.assertIn("建了 bot", out["log"])
        self.assertIn("连了线", out["log"])
        self.assertIn('class="chat-line me"', out["log"])

        # While the panel is still answering the box is locked; the reply unlocks it and refreshes the overview.
        mid = self.run_chat(
            {"GET /api/assist": {"ok": True, "model": "m", "has_key": True},
             "GET /api/assist/history": {"ok": True, "history": []},
             "POST /api/assist": "DEFER"},
            "renderMain();await flush();els['chat-text'].value='在吗';const p=chatSend();await flush();"
            "const during=els['chat-send'].disabled;release({ok:true,reply:'在的',actions:[]});await p;await flush();"
            "report({during,after:els['chat-send'].disabled,ticked,log:els['chat-log'].innerHTML});",
        )
        self.assertTrue(mid["during"])
        self.assertFalse(mid["after"])
        self.assertEqual(mid["ticked"], 1)
        self.assertIn("在的", mid["log"])

        failed = self.run_chat(
            {"GET /api/assist": {"ok": True, "model": "m", "has_key": True},
             "GET /api/assist/history": {"ok": True, "history": []},
             "POST /api/assist": {"ok": False, "error": "<b>模型</b>没接通"}},
            "renderMain();await flush();els['chat-text'].value='在吗';await chatSend();report({log:els['chat-log'].innerHTML,ticked});",
        )
        self.assertIn("chat-line bot err", failed["log"])
        self.assertIn("&lt;b&gt;模型&lt;/b&gt;没接通", failed["log"])
        self.assertNotIn("<b>模型</b>", failed["log"])

    def test_clearing_posts_to_clear_and_reloads_the_history(self) -> None:
        answers = {
            "GET /api/assist": {"ok": True, "model": "m", "has_key": True},
            "GET /api/assist/history": [{"ok": True, "history": [{"role": "user", "text": "旧话"}]}, {"ok": True, "history": []}],
            "POST /api/assist/clear": {"ok": True},
        }
        out = self.run_chat(
            answers,
            "renderMain();await flush();const before=els['chat-log'].innerHTML;await chatClear();"
            "report({before,after:els['chat-log'].innerHTML,calls:calls.map(c=>c.method+' '+c.url),statuses});",
        )
        self.assertIn("旧话", out["before"])
        self.assertNotIn("旧话", out["after"])
        self.assertEqual(out["after"], "")
        self.assertEqual(out["calls"], ["GET /api/assist", "GET /api/assist/history", "POST /api/assist/clear", "GET /api/assist", "GET /api/assist/history"])
        self.assertIn(["对话清空了。", False], out["statuses"])

    def test_demo_mode_only_shows_the_notice_in_the_chat_and_the_dialog(self) -> None:
        answers = {
            "GET /api/assist": {"ok": False, "error": "演示模式只用来查看。"},
            "GET /api/assist/history": {"ok": False, "error": "演示模式只用来查看。"},
        }
        out = self.run_chat(
            answers,
            "renderMain();await flush();els['chat-text'].value='帮我建个 bot';await chatSend();await showGitlab();"
            "report({demoHidden:els['chat-demo'].hidden,inputHidden:els['chat-input'].hidden,send:els['chat-send'].disabled,clear:els['chat-clear'].disabled,"
            "log:els['chat-log'].innerHTML,statuses,overlay:els.overlay.innerHTML,posts:calls.filter(c=>c.method==='POST').length,"
            "gitlab:calls.filter(c=>c.url.indexOf('gitlab')>=0).length});",
            demo=True,
        )
        self.assertFalse(out["demoHidden"])
        self.assertTrue(out["inputHidden"])
        self.assertTrue(out["send"])
        self.assertTrue(out["clear"])
        self.assertIn("演示模式只用来查看", out["log"])
        self.assertIn("演示模式只用来查看", out["overlay"])
        self.assertEqual(out["posts"], 0)
        self.assertEqual(out["gitlab"], 0)
        self.assertIn(["演示模式只用来查看", True], out["statuses"])

    def test_the_gitlab_dialog_verifies_saves_and_never_shows_the_token(self) -> None:
        secret = self.SECRET
        status0 = dict(self.GITLAB_STATUS)
        answers = {
            "GET /api/gitlab/account": status0,
            "GET /api/gitlab/pull": {"ok": True, "running": False, "job": "", "total": 0, "done": 0, "current": "", "cloned": 0, "updated": 0,
                                     "current_count": 0, "skipped": 0, "failed": 0, "problems": [], "error": ""},
            "POST /api/gitlab/account": [
                {"ok": False, "error": "401：令牌 " + secret + " 不能用", "code": "unauthorized"},
                {"ok": True, "username": "zhangsan", "message": "验证通过"},
                {**status0, "repo_root": "/srv/hlj/snapshots", "message": "已保存本地保存位置。"},
            ],
        }
        last_post = "calls.filter(c=>c.url==='/api/gitlab/account'&&c.method==='POST').slice(-1)[0].body"
        steps = (
            "await showGitlab();"
            "const opened={html:els.overlay.innerHTML,status:els['gitlab-status'].innerHTML,token:els['gitlab-token'].value,calls:calls.map(c=>c.method+' '+c.url)};"
            # 验证：只带令牌和 verify_only；地址是固定的，保存位置也不进验证请求；面板的回音里带着令牌，页面也要把它抹掉。
            "els['gitlab-token'].value=" + json.dumps(secret) + ";await gitlabVerify();"
            "const verified={body:" + last_post + ",result:els['gitlab-result'].textContent,token:els['gitlab-token'].value,html:els.overlay.innerHTML,cls:els['gitlab-result'].className};"
            # 验证：改过保存位置之后再验证，请求里依然只有令牌。
            "els['gitlab-root'].value='/srv/hlj/snapshots';els['gitlab-token'].value=" + json.dumps(secret) + ";await gitlabVerify();"
            "const second={body:" + last_post + ",result:els['gitlab-result'].textContent,token:els['gitlab-token'].value,html:els.overlay.innerHTML};"
            # 保存：只改了保存位置，令牌没填，请求里就没有 token，更没有空串。
            "els['gitlab-token'].value='';await gitlabSave();"
            "const saved={body:" + last_post + ",result:els['gitlab-result'].textContent,html:els.overlay.innerHTML,status:els['gitlab-status'].innerHTML,root:els['gitlab-root'].value,token:els['gitlab-token'].value};"
            # 保存：令牌和保存位置都改了，两个字段都带上。
            "els['gitlab-root'].value='/srv/hlj/other';els['gitlab-token'].value=" + json.dumps(secret) + ";await gitlabSave();"
            "const both={body:" + last_post + ",result:els['gitlab-result'].textContent,html:els.overlay.innerHTML,token:els['gitlab-token'].value};"
            # 什么都没改就不发请求，免得把已经保存的令牌和位置覆盖掉。
            "const before=calls.length;els['gitlab-token'].value='';await gitlabSave();"
            "report({opened,verified,second,saved,both,blank:{result:els['gitlab-result'].textContent,calls:calls.length-before}});"
        )
        out = self.run_chat(answers, steps)
        opened = out["opened"]
        self.assertIn('type="password"', opened["html"])
        self.assertIn('id="gitlab-token"', opened["html"])
        # 地址是固定的：页面上只显示它，没有能改它的输入框，也不再解释它。
        self.assertNotIn('id="gitlab-host"', opened["html"])
        self.assertIn('<dt>地址</dt><dd class="mono">git.hunliji.com</dd>', opened["html"])
        self.assertNotIn("地址是固定的", opened["html"])
        self.assertNotIn("HLJ_GITLAB_HOST", opened["html"])
        # 本地保存位置可以改：框里是现在用的位置，旁边是「浏览…」；输入框里不再放占位提示。
        self.assertIn('id="gitlab-root"', opened["html"])
        self.assertIn('value="/srv/hlj/repos"', opened["html"])
        self.assertNotIn("placeholder=", opened["html"])
        self.assertIn('data-act="gitlab-browse"', opened["html"])
        self.assertNotRegex(opened["html"], r'id="gitlab-token"[^>]*value=')
        self.assertEqual(opened["token"], "")
        for piece in ("已配置", "zhangsan", "/srv/hlj/repos", "12 个", "本地保存位置"):
            self.assertIn(piece, opened["html"])
        self.assertNotIn("未配置", opened["html"])
        self.assertIn("GET /api/gitlab/account", opened["calls"])
        self.assertIn("GET /api/gitlab/pull", opened["calls"])

        self.assertEqual(out["verified"]["body"], {"token": secret, "verify_only": True})
        self.assertIn("不能用", out["verified"]["result"])
        self.assertIn("令牌已隐去", out["verified"]["result"])
        self.assertNotIn(secret, out["verified"]["result"])
        self.assertNotIn(secret, out["verified"]["html"])
        self.assertEqual(out["verified"]["token"], "")
        self.assertIn("bad", out["verified"]["cls"])

        self.assertEqual(out["second"]["body"], {"token": secret, "verify_only": True})
        self.assertIn("可用：zhangsan", out["second"]["result"])
        self.assertNotIn(secret, out["second"]["result"])
        self.assertNotIn(secret, out["second"]["html"])
        self.assertEqual(out["second"]["token"], "")

        self.assertEqual(out["saved"]["body"], {"root": "/srv/hlj/snapshots"})
        self.assertNotIn("token", out["saved"]["body"])
        self.assertIn("已保存", out["saved"]["result"])
        self.assertIn("/srv/hlj/snapshots", out["saved"]["status"])
        self.assertEqual(out["saved"]["root"], "/srv/hlj/snapshots")
        self.assertNotIn(secret, out["saved"]["html"])
        self.assertEqual(out["saved"]["token"], "")

        self.assertEqual(out["both"]["body"], {"token": secret, "root": "/srv/hlj/other"})
        self.assertNotIn(secret, out["both"]["result"])
        self.assertNotIn(secret, out["both"]["html"])
        self.assertEqual(out["both"]["token"], "")

        self.assertEqual(out["blank"]["calls"], 0)
        self.assertIn("填了令牌或改了本地保存位置", out["blank"]["result"])

        # A fresh machine: no token yet, no account cached, and the dialog says so without inventing a value.
        fresh = self.run_chat(
            {"GET /api/gitlab/account": {"ok": True, "host": "", "default_host": "git.hunliji.com", "has_token": False, "from_shell": False,
                                         "account": "", "repo_root": "/home/hlj/.hlj/repos", "default_root": "/home/hlj/.hlj/repos", "repos": 0},
             "GET /api/gitlab/pull": {"ok": True, "running": False, "job": "", "total": 0, "done": 0, "current": "", "cloned": 0, "updated": 0,
                                      "current_count": 0, "skipped": 0, "failed": 0, "problems": [], "error": ""}},
            "await showGitlab();report({status:els['gitlab-status'].innerHTML,html:els.overlay.innerHTML});",
        )
        self.assertIn("未配置", fresh["html"])
        self.assertIn('<dt>地址</dt><dd class="mono">git.hunliji.com</dd>', fresh["html"])
        self.assertNotIn("地址是固定的", fresh["html"])
        self.assertIn("0 个", fresh["html"])

    def test_the_owner_picks_the_snapshot_folder_by_walking_the_folders(self) -> None:
        status0 = dict(self.GITLAB_STATUS)
        answers = {
            "GET /api/gitlab/account": status0,
            "GET /api/gitlab/pull": pull_state(False, 0, 0),
            # The page sends the path percent-encoded, as a query value has to be.
            "GET /api/gitlab/dirs?path=%2Fsrv%2Fhlj%2Frepos": {"ok": True, "path": "/srv/hlj/repos", "parent": "/srv/hlj", "truncated": False,
                                                               "dirs": [{"name": "team", "path": "/srv/hlj/repos/team"}, {"name": "solo", "path": "/srv/hlj/repos/solo"}]},
            "GET /api/gitlab/dirs?path=%2Fsrv%2Fhlj%2Frepos%2Fteam": {"ok": True, "path": "/srv/hlj/repos/team", "parent": "/srv/hlj/repos", "truncated": False,
                                                                     "dirs": [{"name": "api", "path": "/srv/hlj/repos/team/api"}]},
            "GET /api/gitlab/dirs?path=%2Fsrv%2Fhlj%2Fnot-yet": {"ok": True, "path": "/srv/hlj", "parent": "/srv", "wanted": "/srv/hlj/not-yet", "truncated": False,
                                                                 "dirs": [{"name": "repos", "path": "/srv/hlj/repos"}]},
            "POST /api/gitlab/account": {**status0, "repo_root": "/srv/hlj/repos/team", "message": "已保存本地保存位置。"},
        }
        steps = (
            "await showGitlab();"
            # 去选文件夹之前在框里写的东西，回来时原样还在；选文件夹从现在用的位置开始。
            "els['gitlab-token'].value='typed-not-sent';els['gitlab-root'].value='/srv/hlj/repos';await gitlabBrowse();"
            "const listed={html:els.overlay.innerHTML,calls:calls.map(c=>c.method+' '+c.url)};"
            "await dirsOpen('/srv/hlj/repos/team');"
            "const inside={html:els.overlay.innerHTML,here:gitlab.here};"
            # 「用这个文件夹」：把选中的位置带回账号窗口，令牌不动。
            "gitlab.draft.root=gitlab.here;await showGitlab();"
            "const back={token:els['gitlab-token'].value,root:els['gitlab-root'].value,html:els.overlay.innerHTML};"
            # 选完保存：请求里只有改过的位置，没有令牌。
            "els['gitlab-token'].value='';await gitlabSave();"
            "const saved={body:calls.filter(c=>c.method==='POST').slice(-1)[0].body,status:els['gitlab-status'].innerHTML,result:els['gitlab-result'].textContent};"
            # 想选的位置还不存在：从它上面的文件夹开始，不多解释。
            "await dirsOpen('/srv/hlj/not-yet');const notYet={html:els.overlay.innerHTML};"
            "report({listed,inside,back,saved,notYet});"
        )
        out = self.run_chat(answers, steps)
        listed = out["listed"]
        self.assertIn("GET /api/gitlab/dirs?path=%2Fsrv%2Fhlj%2Frepos", listed["calls"])
        self.assertIn('id="dirs-path"', listed["html"])
        self.assertIn("/srv/hlj/repos", listed["html"])
        self.assertIn('data-dir="/srv/hlj/repos/team"', listed["html"])
        self.assertIn('data-dir="/srv/hlj/repos/solo"', listed["html"])
        self.assertIn('data-dir="/srv/hlj"', listed["html"])
        self.assertIn('data-act="gitlab-dir-here"', listed["html"])
        self.assertIn('data-act="gitlab-browse-back"', listed["html"])
        # 选文件夹的窗口里没有令牌框：令牌不会跑到第二个窗口里。
        self.assertNotIn('id="gitlab-token"', listed["html"])

        self.assertIn("/srv/hlj/repos/team/api", out["inside"]["html"])
        self.assertEqual(out["inside"]["here"], "/srv/hlj/repos/team")

        self.assertEqual(out["back"]["token"], "typed-not-sent")
        self.assertEqual(out["back"]["root"], "/srv/hlj/repos/team")
        self.assertIn('id="gitlab-token"', out["back"]["html"])

        self.assertEqual(out["saved"]["body"], {"root": "/srv/hlj/repos/team"})
        self.assertIn("/srv/hlj/repos/team", out["saved"]["status"])
        self.assertIn("已保存", out["saved"]["result"])

        self.assertNotIn("还不存在", out["notYet"]["html"])
        self.assertIn('id="dirs-path">/srv/hlj</div>', out["notYet"]["html"])
        self.assertIn('data-dir="/srv/hlj/repos"', out["notYet"]["html"])
        self.assertIn("/api/gitlab/dirs", PAGE)

    def test_the_page_carries_no_explanatory_paragraphs(self) -> None:
        # 说明性的话全部去掉：怎么用、怎么处理数据、之后会发生什么，都不再写在页面上。
        for gone in (
            "把事项派下去", "点开任何一个 bot", "拖动卡片摆放", "要做什么就说一声", "等活派下来",
            "定位报告到齐后才会裁定", "上游报告到齐后，裁判会在这里裁定", "裁定之后才写稿", "确认后才推送",
            "地址是固定的", "HLJ_GITLAB_HOST", "只写进本机的 .env", "页面不显示、不记住这个值",
            "代码快照会克隆到这个文件夹里", "还不存在，从它上面的文件夹开始选", "这个文件夹里没有子文件夹",
            "密钥按服务商共用", "启动面板的终端里也设了这个变量", "先点厂商，再点型号", "面板自己定时截屏",
            "读群走的是截屏加看图", "它听到的话是两层叠加", "和上面的设置合并后", "出口，点一下放一个到流程图上",
            "库里现成的，点一下放到流程图上", "一个新的 bot 就是流程图上的一个节点", "粘贴，保存后不再显示",
            "事项按类型走",
            # 短的提示也一样：输入框占位、字段括号里的说明、角色简介、参数说明。
            "留空就跟模型走", "不勾就是都接", "至少一类", "它的提示词（两级）", "（只读）",
            "Markdown，留空", "（reasoning_effort）", "（enable_thinking）", "（max_tokens）", "其它参数（JSON）",
            "单步预算", "你也可以直接贴", "演哪个角色（", "慢而深", "low · 快", "想做什么就说", "回车发送",
            "企业微信里的群名", "例如 glm-5.3-flash", "已经有一把，要换再粘贴新的", "粘贴 GitLab 令牌",
        ):
            self.assertNotIn(gone, PAGE)
        self.assertNotIn("placeholder=", PAGE)
        self.assertNotIn("ROLE_HINT", PAGE)
        # 样式和脚本里的注释也清掉了。
        style = re.search(r"<style>(.*?)</style>", PAGE, re.S).group(1)
        script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
        self.assertNotIn("/*", style)
        self.assertNotRegex(script, r"(?m)^\s*//")
        self.assertNotRegex(script, r"\s//")
        # 状态和数据本身还在。
        for kept in ("还没有记录。", "这一段还没有 bot 说话。", "现在没有未结的事项", "还没有配置群。", "置信度", "依据：", "演示模式只用来查看"):
            self.assertIn(kept, PAGE)

    def test_pulling_every_repo_polls_every_two_seconds_until_done(self) -> None:
        answers = {
            "GET /api/gitlab/account": self.GITLAB_STATUS,
            "GET /api/gitlab/pull": [
                pull_state(True, 0, 3, "team/api"),
                pull_state(False, 3, 3, "", cloned=3, ended_at="2026-12-18 10:00:09"),
                pull_state(True, 0, 2, "team/api"),
                pull_state(True, 1, 2, "team/web", cloned=1),
                pull_state(False, 2, 2, "", cloned=1, updated=1, problems=["team/old：有本地改动，跳过"], ended_at="2026-12-18 10:00:12"),
            ],
            "POST /api/gitlab/pull": {"ok": True, "started": True, "job": "j1"},
        }
        gets = "calls.filter(c=>c.method==='GET'&&c.url==='/api/gitlab/pull').length"
        steps = (
            # 打开弹窗时已有任务在跑：显示当下进度，并排上下一轮。
            "await showGitlab();const opened={pull:els['gitlab-pull'].innerHTML,hidden:els['gitlab-pull'].hidden,queued:queue.length};"
            "await pump();const afterOpen={queued:queue.length,gets:" + gets + "};"
            "await gitlabPull();const started={queued:queue.length,post:calls.filter(c=>c.method==='POST'&&c.url==='/api/gitlab/pull').map(c=>c.body),pull:els['gitlab-pull'].innerHTML};"
            "await pump();const mid={pull:els['gitlab-pull'].innerHTML,queued:queue.length};"
            "await pump();const doneView={pull:els['gitlab-pull'].innerHTML,queued:queue.length,result:els['gitlab-result'].textContent};"
            "report({opened,afterOpen,started,mid,doneView,delays,gets:" + gets + "});"
        )
        out = self.run_chat(answers, steps)
        self.assertFalse(out["opened"]["hidden"])
        self.assertIn("0 / 3", out["opened"]["pull"])
        self.assertIn("team/api", out["opened"]["pull"])
        self.assertIn("正在拉取", out["opened"]["pull"])
        self.assertEqual(out["opened"]["queued"], 1)
        self.assertEqual(out["afterOpen"]["queued"], 0)
        self.assertEqual(out["afterOpen"]["gets"], 2)

        self.assertEqual(out["started"]["post"], [{}])
        self.assertIn("0 / 2", out["started"]["pull"])
        self.assertIn("正在拉取", out["started"]["pull"])
        self.assertEqual(out["started"]["queued"], 1)

        self.assertIn("1 / 2", out["mid"]["pull"])
        self.assertIn("当前仓库：", out["mid"]["pull"])
        self.assertIn("team/web", out["mid"]["pull"])
        self.assertIn("已克隆", out["mid"]["pull"])
        self.assertEqual(out["mid"]["queued"], 1)

        finished = out["doneView"]["pull"]
        self.assertIn("2 / 2", finished)
        for piece in ("已克隆", "已更新", "已是最新", "跳过", "失败", "team/old：有本地改动，跳过"):
            self.assertIn(piece, finished)
        self.assertNotIn("正在拉取", finished)
        self.assertEqual(out["doneView"]["queued"], 0)
        # Every poll is two seconds apart, and no more polls go out once the panel says it is no longer running.
        self.assertEqual(out["delays"], [2000, 2000, 2000])
        self.assertEqual(out["gets"], 5)

    def test_closing_the_gitlab_dialog_stops_the_polling(self) -> None:
        answers = {
            "GET /api/gitlab/account": self.GITLAB_STATUS,
            "GET /api/gitlab/pull": [
                pull_state(False, 0, 0),
                pull_state(True, 0, 4, "team/api"),
                pull_state(True, 1, 4, "team/web"),
            ],
            "POST /api/gitlab/pull": {"ok": True, "started": True, "job": "j1"},
        }
        gets = "calls.filter(c=>c.method==='GET'&&c.url==='/api/gitlab/pull').length"
        out = self.run_chat(
            answers,
            "await showGitlab();await gitlabPull();const queued=queue.length;closeOverlay();"
            "const after=queue.length;const before=" + gets + ";await pump();"
            "report({queued,after,before,afterGets:" + gets + "});",
        )
        self.assertEqual(out["queued"], 1)
        self.assertEqual(out["after"], 0)
        self.assertEqual(out["before"], 2)
        self.assertEqual(out["afterGets"], 2)


class IntakePatrolTests(unittest.TestCase):
    """The watch on the feedback groups as the flow shows it: a card of its own beside the intake, a dotted line from it to the intake, and the dialog behind it."""

    BOTS = [
        {"id": "m4", "name": "采集", "role": "intake", "model": "glm-5.3-flash", "status": "idle", "has_key": True},
        {"id": "glm", "name": "GLM", "role": "locator", "model": "glm-5.3-flash", "status": "idle", "has_key": True},
    ]
    SCRIPT = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)

    def run_in_node(self, check: str) -> str:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        done = subprocess.run([engine, "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def run_cards(self, monitor: object) -> dict:
        check = (
            "const S={bots:" + json.dumps(self.BOTS) + ",dialogs:{},sel:null,editing:false,flow:{nodes:[],edges:[]},flowLib:[],flowOutlets:[],monitor:" + json.dumps(monitor) + "};"
            "const botById=id=>S.bots.find(b=>b.id===id)||null;"
            "const api=async()=>({ok:false}),status=()=>{},$=()=>null,tick=async()=>{},plain=s=>s,icon=name=>'<i class=\"i-'+name+'\"></i>',avatar=()=>'',thumb=()=>'',flowNode=()=>null;" + ESC
            + "const ROLE={intake:'采集',locator:'定位'},TYPE_LABEL={debug:'排障'},STATE={working:'正在回复',waiting:'等裁定',ruled:'已裁定',idle:'空闲',failed:'上一轮没完成'};"
            + card_logic()
            + "\nconst out={watch:watchHtml({x:10,y:20}),none:watchHtml(null),intake:nodeHtml(S.bots[0],{x:1,y:1}),locator:nodeHtml(S.bots[1],{x:1,y:1}),"
              "state:nodeState(S.bots[0]),busy:nodeState(Object.assign({},S.bots[0],{status:'working'})),nokey:nodeState(Object.assign({},S.bots[0],{has_key:false}))};"
            "process.stdout.write(JSON.stringify(out));\n"
        )
        return json.loads(self.run_in_node(check))

    def run_wires(self, monitor: object, rects: dict, editing: bool = False, feed: str = "m4") -> str:
        script = self.SCRIPT
        a, b = script.index("function wave(x1,y1,x2,y2){"), script.index("function stepHtml(s){")
        check = (
            "const S={flow:{nodes:[],edges:[]},flowLib:[],editing:" + json.dumps(editing) + ",flowFeed:" + json.dumps(feed) + ",monitor:" + json.dumps(monitor) + "};"
            "const botById=id=>({id,role:'locator',status:'idle'});"
            "const api=async()=>({ok:false}),status=()=>{},tick=async()=>{},nameOf=id=>id;"
            + ESC + page_logic() + "\n" + script[a:b]
            + "\nconst nodes=" + json.dumps([{"dataset": {"watch": "monitor"}, **rects["monitor"]}, {"dataset": {"bot": "m4"}, **rects["m4"]}]) + ";"
            "const svg={setAttribute(){},innerHTML:''};"
            "const $=sel=>sel==='#canvas'?{offsetWidth:960,offsetHeight:600,querySelectorAll:()=>nodes}:sel==='#pipes'?svg:null;"
            "drawPipes();process.stdout.write(svg.innerHTML);\n"
        )
        return self.run_in_node(check)

    BESIDE = {"monitor": {"offsetLeft": 16, "offsetTop": 32, "offsetWidth": 236, "offsetHeight": 184}, "m4": {"offsetLeft": 280, "offsetTop": 32, "offsetWidth": 236, "offsetHeight": 184}}

    def test_the_watch_is_a_card_beside_the_intake_and_the_intake_no_longer_speaks_for_it(self) -> None:
        out = self.run_cards({"groups": ["狸猫"], "interval": 20, "running": False, "last": {"ok": True, "at": "16:47", "new": [], "made": []}})
        card = out["watch"]
        self.assertTrue(card.startswith('<button type="button" class="node watch idle" data-act="monitor" data-watch="monitor" style="left:10px;top:20px"'))
        self.assertNotIn("data-bot=", card)
        self.assertIn('<span class="node-name">巡检</span><span class="node-role">盯反馈群</span>', card)
        self.assertIn("盯着 1 个群", card)
        self.assertIn("上次巡检 16:47 · 新消息 0 · 交给采集 0 条", card)
        self.assertIn("<b>盯着</b>：狸猫", card)
        self.assertIn('<span class="mono">每 20 分钟</span><span class="node-more">打开监控', card)
        self.assertEqual(out["none"], "")
        # The intake's card is about the intake again: its state is its own, whoever is watching the groups.
        self.assertNotIn("巡检", out["intake"])
        self.assertNotIn("node-patrol", out["intake"])
        self.assertEqual(out["state"], {"cls": "idle", "label": "空闲"})
        self.assertEqual(out["busy"]["label"], "正在回复")
        self.assertEqual(out["nokey"]["label"], "缺密钥")

    def test_while_a_round_is_on_the_watch_says_which_step_it_is_at(self) -> None:
        card = self.run_cards({"groups": ["狸猫", "门店新系统-反馈群"], "interval": 20, "running": True, "stage": "让模型读聊天列表…", "last": {}})["watch"]
        self.assertIn('class="node watch working"', card)
        self.assertIn('<span class="patrol on"><i></i>巡检中… 让模型读聊天列表…</span>', card)
        self.assertIn("<i></i>巡检中</span>", card)
        self.assertIn("<b>盯着</b>：狸猫、门店新系统-反馈群", card)

    def test_a_failed_round_and_no_groups_at_all_are_said_in_words(self) -> None:
        failed = self.run_cards({"groups": ["狸猫"], "interval": 20, "running": False, "last": {"ok": False, "error": "截屏没有成功。"}})["watch"]
        self.assertIn('class="node watch failed"', failed)
        self.assertIn('<span class="patrol bad">上一轮巡检失败：截屏没有成功。</span>', failed)
        self.assertIn("<i></i>上一轮失败</span>", failed)
        # Nothing watched yet: the rhythm it would keep, and that it is off until a group is named.
        fresh = self.run_cards({"groups": ["狸猫"], "interval": 20, "running": False, "last": {}})["watch"]
        self.assertIn("每 20 分钟看一遍聊天列表", fresh)
        none = self.run_cards({"groups": [], "interval": 20, "running": False, "last": {}})["watch"]
        self.assertIn('class="node watch nokey"', none)
        self.assertIn("巡检停用：没配监控的群", none)
        self.assertIn("还没有配置要盯的群。", none)
        self.assertIn("<i></i>没配群</span>", none)

    def test_a_group_is_kept_as_it_is_named_not_as_markup(self) -> None:
        card = self.run_cards({"groups": ["<b>群</b>"], "interval": 20, "running": False, "last": {"ok": True, "at": "09:05", "new": [{"group": "<b>群</b>"}], "made": [3]}})["watch"]
        self.assertIn("<b>盯着</b>：&lt;b&gt;群&lt;/b&gt;", card)
        self.assertNotIn("<b>群</b>", card)
        self.assertIn("上次巡检 09:05 · 新消息 1 · 交给采集 1 条", card)

    def test_a_dotted_line_runs_from_the_watch_to_the_intake_and_lights_up_while_a_round_is_on(self) -> None:
        idle = self.run_wires({"running": False, "stage": "", "groups": ["狸猫"]}, self.BESIDE)
        self.assertEqual(idle, '<path class="pipe feed" d="M252.0 124.0 C266.0 124.0 266.0 124.0 280.0 124.0"/><circle class="port" cx="280.0" cy="124.0" r="3.5"/>')
        live = self.run_wires({"running": True, "stage": "截屏…", "groups": ["狸猫"]}, self.BESIDE)
        self.assertEqual(live, '<path class="pipe feed live" d="M252.0 124.0 C266.0 124.0 266.0 124.0 280.0 124.0"/><circle class="port live" cx="280.0" cy="124.0" r="3.5"/><path class="pour" d="M252.0 124.0 C266.0 124.0 266.0 124.0 280.0 124.0"/>')
        # From whichever side the intake stands, and the long way round when it is not beside it.
        other = self.run_wires({"running": False}, {"monitor": self.BESIDE["m4"], "m4": self.BESIDE["monitor"]})
        self.assertEqual(other, '<path class="pipe feed" d="M280.0 124.0 C266.0 124.0 266.0 124.0 252.0 124.0"/><circle class="port" cx="252.0" cy="124.0" r="3.5"/>')
        apart = self.run_wires({"running": False}, {"monitor": self.BESIDE["monitor"], "m4": {"offsetLeft": 100, "offsetTop": 400, "offsetWidth": 236, "offsetHeight": 184}})
        self.assertTrue(apart.startswith('<path class="pipe feed" d="M134.0 216.0 '), apart)
        # Not while the flow is being edited, and not when there is no intake to feed.
        self.assertEqual(self.run_wires({"running": True}, self.BESIDE, editing=True), "")
        self.assertEqual(self.run_wires({"running": True}, self.BESIDE, feed=""), "")

    def test_the_watch_opens_its_dialog_and_cannot_be_dragged_like_a_bot(self) -> None:
        script = self.SCRIPT
        self.assertNotIn('<button id="monitor"', PAGE)
        self.assertIn('data-act="monitor" data-watch="monitor"', script)
        self.assertIn("if(!card||card.dataset.watch)return;", script)
        self.assertIn("out[el.dataset.bot||el.dataset.watch]", script)
        self.assertIn("watchKey()]);", script)
        self.assertIn("S.flowFeed=plan.feed||'';", script)
        self.assertIn("<h2 id=\"monitor-title\">巡检</h2>", script)
        self.assertIn("左边的「巡检」", script)
        self.assertNotIn("patrolHtml", script)
        self.assertNotIn("node-patrol", PAGE)
        self.assertIn("eye:'<path", script)
        style = re.search(r"<style>(.*?)</style>", PAGE, re.S).group(1)
        self.assertIn(".pipe.feed{stroke-dasharray:3 6}", style)
        self.assertIn(".patrol.on i{display:inline-block;width:7px;height:7px;", style)

    def test_the_watch_dialog_looks_every_thirty_seconds_and_quickens_only_while_a_round_is_on(self) -> None:
        script = self.SCRIPT
        self.assertIn("const MONITOR_POLL_MS=30000,MONITOR_LIVE_MS=2000;", script)
        self.assertIn("S.monitorPoll=setTimeout(monitorPoll,MONITOR_POLL_MS);", script)
        self.assertIn("setTimeout(monitorPoll,running?MONITOR_LIVE_MS:MONITOR_POLL_MS)", script)
        # Open, the dialog follows the page's own every-second look at the panel: a round is seen as it happens, for no extra asking.
        self.assertIn("if(open&&S.monitor)renderMonitorLive(S.monitor);", script)
        # A round by hand is looked at again the moment it ends, and closing the dialog ends the looking.
        self.assertIn("clearTimeout(S.monitorPoll);await monitorPoll();", script)
        self.assertIn("if(S.monitorPoll)clearTimeout(S.monitorPoll);", script)

    def test_the_watch_dialog_shows_the_round_as_a_terminal_and_never_a_picture(self) -> None:
        script = self.SCRIPT
        # The screen is looked at and let go: no picture is asked for, and none is kept to ask for.
        for absent in ("monitor-shot", "/api/monitor/shot", "d.shot", '<img class="monitor'):
            self.assertNotIn(absent, PAGE)
        self.assertIn('<button type="button" class="button" data-act="monitor-round">立即巡检</button><button type="button" class="icon-button" data-act="close" aria-label="关闭">', script)
        style = re.search(r"<style>(.*?)</style>", PAGE, re.S).group(1)
        self.assertIn(".term-body.busy::after{content:'▍';", style)
        a, b = script.index("const TERM_MARK="), script.index("async function monitorPoll(){")
        check = (
            ESC
            + "const out=(()=>{"
            "const make=()=>({children:[],className:'',dataset:{},textContent:'',scrollTop:0,scrollHeight:600,clientHeight:200,innerHTML:'',flags:null,"
            "classList:{toggle(k,v){const f=this.owner.flags=this.owner.flags||{};if(v)f[k]=1;else delete f[k];},owner:null},"
            "appendChild(c){this.children.push(c);c.parent=this;},remove(){this.parent.children=this.parent.children.filter(x=>x!==this);}});"
            "const live=make(),body=make(),overlay={hidden:false,innerHTML:''};body.classList.owner=body;"
            "const els={'#monitor-live':live,'#monitor-term-body':body,'#overlay':overlay};"
            "const $=sel=>els[sel]||null;const S={},document={createElement:()=>make()};\n" + script[a:b] + "\n"
            "const base={interval:20,model:'glm-5.3-flash',history:[]};"
            "renderMonitorLive(Object.assign({running:false,log:[]},base));"
            "const idle={rows:body.children.map(c=>c.className+'|'+c.textContent),html:live.innerHTML,busy:!!(body.flags&&body.flags.busy)};"
            "const log=[{t:'18:04:03',kind:'stage',text:'截屏…'},{t:'18:04:04',kind:'line',text:'截到屏幕 3024×1964'},{t:'18:04:04',kind:'think',text:'Looking'}];"
            "const on={running:true,stage:'让模型读聊天列表…'};"
            "body.scrollTop=0;"
            "renderMonitorLive(Object.assign({log:log.slice()},base,on));"
            "const first=body.children[0],think=body.children[2],liveHtml=live.innerHTML;"
            "log[2].text+=' for the list.';body.scrollTop=0;"
            "renderMonitorLive(Object.assign({log:log.slice()},base,on));"
            "const kept=body.children[0]===first&&body.children[2]===think,firstText=first.textContent,grown=think.textContent,unmoved=body.scrollTop,busy=!!(body.flags&&body.flags.busy);"
            "body.scrollTop=body.scrollHeight-body.clientHeight-10;"
            "renderMonitorLive(Object.assign({log:log.slice()},base,on));"
            "const followed=body.scrollTop===body.scrollHeight;"
            "renderMonitorLive(Object.assign({running:false,log:[{t:'18:04:20',kind:'done',text:'本轮结束：新消息 0 · 交给采集 0 条 · 17.3 秒'}]},base,{history:[{at:'18:04',ok:true,new:0,made:0,seconds:17.3}]}));"
            "return {idle,kept,firstText,grown,unmoved,followed,busy,liveHtml,rows:body.children.map(c=>c.className+'|'+c.textContent),ended:live.innerHTML,endedBusy:!!(body.flags&&body.flags.busy)};})();"
            "process.stdout.write(JSON.stringify(out));\n"
        )
        out = json.loads(self.run_in_node(check))
        # Nothing has run yet: one line says so, and the list of rounds says it too.
        self.assertEqual(out["idle"]["rows"], ["trow tline|· 还没有跑过一轮。"])
        self.assertIn('<div class="term-body" id="monitor-term-body"></div>', out["idle"]["html"])
        self.assertIn('<span class="mono term-model">glm-5.3-flash</span>', out["idle"]["html"])
        self.assertIn('<li class="note">还没有记录。</li>', out["idle"]["html"])
        self.assertFalse(out["idle"]["busy"])
        # While a round is on, each line keeps its own element and only the one that grew is written again.
        self.assertTrue(out["kept"])
        self.assertEqual(out["firstText"], "18:04:03 ▸ 截屏…")
        self.assertEqual(out["grown"], "18:04:04 … Looking for the list.")
        self.assertTrue(out["busy"])
        self.assertIn("巡检中… 让模型读聊天列表…", out["liveHtml"])
        # It stays at the bottom unless the owner has scrolled up to read.
        self.assertEqual((out["unmoved"], out["followed"]), (0, True))
        # A new round starts its own lines, and the cursor goes out with it.
        self.assertEqual(out["rows"], ["trow tdone|18:04:20 ■ 本轮结束：新消息 0 · 交给采集 0 条 · 17.3 秒"])
        self.assertFalse(out["endedBusy"])
        self.assertIn(" · 17.3 秒", out["ended"])

    def test_the_watch_dialog_says_when_the_next_round_is_and_the_rhythm_by_band(self) -> None:
        script = self.SCRIPT
        a, b = script.index("const TERM_MARK="), script.index("async function monitorPoll(){")
        bands = [{"name": "工作时间", "days": "周一到周五", "on": [1, 2, 3, 4, 5], "from": 540, "to": 1140, "every": 20},
                 {"name": "夜里", "days": "周一到周五", "on": [1, 2, 3, 4, 5], "from": 1380, "to": 540, "every": 60},
                 {"name": "周末", "days": "周六、周日", "on": [6, 7], "from": None, "to": None, "every": 60}]
        check = (
            ESC + "const $=()=>null;const out=(()=>{\n" + script[a:b] + "\n"
            "return [monitorLiveHtml({interval:20,model:'m',history:[],log:[]}),"
            "monitorLiveHtml({interval:20,model:'m',history:[],log:[],next:'21:48',rhythm:{every:60,rule:'周末'},schedule:" + json.dumps(bands, ensure_ascii=False) + "}),"
            "monitorLiveHtml({interval:20,model:'m',history:[],log:[],next:'20:52',rhythm:{every:3,rule:'测试环境'},schedule:" + json.dumps(bands, ensure_ascii=False) + "})];})();"
            "process.stdout.write(JSON.stringify(out));\n"
        )
        plain, weekend, testing = json.loads(self.run_in_node(check))
        # Without a rhythm of the moment the page falls back on the minutes it has always been told.
        self.assertIn("巡检空闲，每 20 分钟自动跑一轮。</p>", plain)
        self.assertNotIn("节奏", plain)
        self.assertIn("巡检空闲，下一轮 21:48，每 60 分钟自动跑一轮（周末）。</p>", weekend)
        self.assertIn('<p class="note" style="margin:12px 0 6px">节奏</p><ul class="monitor-hist">'
                      '<li><span class="mono">周一到周五 09:00–19:00</span> · 每 20 分钟 · 工作时间</li>'
                      '<li><span class="mono">周一到周五 23:00–09:00</span> · 每 60 分钟 · 夜里</li>'
                      '<li style="color:var(--accent);font-weight:650"><span class="mono">周六、周日</span> · 每 60 分钟</li></ul>', weekend)
        # A test environment runs at its one rhythm; the bands are not what is kept, so they are not shown.
        self.assertIn("巡检空闲，下一轮 20:52，每 3 分钟自动跑一轮（测试环境）。</p>", testing)
        self.assertNotIn("节奏", testing)

    def test_the_watch_dialog_switches_reading_inside_conversations_and_says_when_there_is_no_grant(self) -> None:
        script = self.SCRIPT
        # On unless the configuration says otherwise; the owner is told what it costs — a conversation opened is read.
        self.assertIn('<input type="checkbox" id="monitor-deep"\'+(d.deep===false?\'\':\' checked\')+\'><span>点进会话读全文、点开图片（读过的会话在云手机上会变成已读；点的时候云电脑窗口会被提到前面）</span>', script)
        self.assertIn("(d.deep!==false&&d.grant===false?'<p class=\"note\" style=\"margin:0 0 12px\">还没有控制权限：巡检只读列表里的预览，点不进会话。在「系统设置 → 隐私与安全 → 设备控制和数据访问」里把「HLJ Computer Use」打开（系统弹框时点「打开系统设置」）。</p>':'')", script)
        # Ticking it is saved at once, as the only thing changed; nothing else of the watch is sent.
        self.assertIn("if(e.target.id==='monitor-deep'){await monitorDeep(!!e.target.checked);return;}", script)
        self.assertIn("body:JSON.stringify({deep:!!on})", script)
        self.assertIn("status(on?'巡检会点进有新消息的会话读全文。':'巡检只读列表里的预览，不点进会话。');", script)

    def test_the_watch_card_shows_the_rhythm_of_the_moment_and_the_next_round_on_hover(self) -> None:
        base = {"groups": ["狸猫"], "interval": 20, "running": False, "last": {}}
        plain = self.run_cards(dict(base))["watch"]
        self.assertIn('<span class="mono">每 20 分钟</span><span class="node-more">打开监控', plain)
        self.assertIn('title="巡检：定时读反馈群的聊天列表，新消息交给采集">', plain)
        paced = self.run_cards({**base, "rhythm": {"every": 60, "rule": "周末"}, "next": "21:48"})["watch"]
        self.assertIn("每 60 分钟看一遍聊天列表", paced)
        self.assertIn('<span class="mono">每 60 分钟</span><span class="node-more">打开监控', paced)
        self.assertIn('title="巡检：定时读反馈群的聊天列表，新消息交给采集；下一轮 21:48">', paced)
        self.assertIn("m.next||'',(m.rhythm||{}).every||0,(m.rhythm||{}).rule||''];}", self.SCRIPT)




class SheetThreadTests(unittest.TestCase):
    """bot 卡片里的对话按事项分开：顶部是目录，一行一个事项；点哪段只展开哪段。"""

    THREADS = [
        {"item": 17, "title": "客户 13800138001 推荐过酒店", "status": "needs_you", "group": "needs_you", "label": "需要你", "reason": "", "blocks": []},
        {"item": 6, "title": "近期进入大量「无法服务」的客资", "status": "working", "group": "working", "label": "进行中", "reason": "", "blocks": []},
        {"item": 2, "title": "商家退款申请长期无人处理", "status": "done", "group": "closed", "label": "已交报告", "reason": "", "blocks": []},
    ]
    STUBS = r"const icon=()=>'',sic=()=>'';"

    def run_threads(self, threads: list, kept: object, picked: object, wide: bool) -> dict:
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
        a, b = script.index("function threadPick("), script.index("function renderSheet(")
        check = (
            ESC + self.STUBS + "\n" + script[a:b] + "\nconst threads=" + json.dumps(threads) + ";"
            "process.stdout.write(JSON.stringify({pick:threadPick(threads," + json.dumps(kept) + "),"
            "rows:threadIndexHtml(threads," + json.dumps(picked) + "," + json.dumps(wide) + ")}));\n"
        )
        done = subprocess.run([engine, "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_thread_shown_is_the_one_kept_then_the_working_one_then_the_one_waiting_for_the_owner_then_the_newest(self) -> None:
        threads = self.THREADS
        self.assertEqual(self.run_threads(threads, 2, 2, True)["pick"], 2)  # still there: kept
        self.assertEqual(self.run_threads(threads, 99, 2, True)["pick"], 6)  # gone: the one working
        self.assertEqual(self.run_threads([threads[0], threads[2]], None, 2, True)["pick"], 17)  # none working: the one waiting for the owner
        self.assertEqual(self.run_threads([threads[2]], None, 2, True)["pick"], 2)  # nothing else: the newest
        self.assertEqual(self.run_threads([threads[2]], "2", 2, True)["pick"], "2")  # kept as it came, by digits too
        self.assertIsNone(self.run_threads([], None, None, True)["pick"])

    def test_the_index_lists_one_row_per_item_and_marks_the_one_shown(self) -> None:
        rows = self.run_threads(self.THREADS, 2, 2, True)["rows"]
        self.assertEqual((rows.count('data-thread="'), rows.count('aria-selected="true"'), rows.count('class="trow on"')), (3, 1, 1))
        self.assertIn('aria-selected="true" data-thread="2"', rows)
        self.assertEqual(rows.count('aria-expanded="true"'), 1)
        self.assertIn("3 个事项，各占一段", rows)
        # One row says its number, its title and its state; text that could be markup is shown as it is.
        self.assertIn("#17", rows)
        self.assertIn("商家退款申请长期无人处理", rows)
        self.assertIn("需要你", rows)
        marked = self.run_threads([{"item": 3, "title": "<b>报错</b>", "status": "working", "group": "working", "label": "进行中", "reason": "", "blocks": []}], None, 3, True)["rows"]
        self.assertIn("&lt;b&gt;报错&lt;/b&gt;", marked)
        self.assertNotIn("<b>报错</b>", marked)
        # Folded: the list is gone; only the one shown stays under the head line.
        rows = self.run_threads(self.THREADS, 2, 2, False)["rows"]
        self.assertEqual((rows.count('data-thread="'), rows.count('aria-expanded="false"')), (1, 1))
        self.assertIn('aria-selected="true" data-thread="2"', rows)
        self.assertNotIn("#17", rows)

    FAKE_PAGE = r"""
const element=()=>({classList:{toggle(){},add(){},remove(){},contains(){return false}},innerHTML:'',style:{},dataset:{},value:'',hidden:false,setAttribute(){},getAttribute(){return null},
  querySelectorAll(){return []},focus(){},scrollTop:0,addEventListener(){}});
const cache={};
const document={body:element(),addEventListener(){},querySelectorAll(){return []},querySelector:s=>cache[s]||(cache[s]=element()),
  getElementById:s=>cache['#'+s]||(cache['#'+s]=element()),createElement(){return element()},readyState:'loading',documentElement:element(),hidden:false,fonts:null};
const window={addEventListener(){},innerWidth:1440,matchMedia:()=>({matches:false,addEventListener(){}}),location:{hash:''},requestAnimationFrame(){},setTimeout,clearTimeout,setInterval,clearInterval,
  localStorage:{getItem(){return null},setItem(){}}};
const fetch=async()=>({ok:false});
"""

    def draw(self, steps: str) -> str:
        """The card as the page draws it, with the page's own script and a page that is no page: what stands in `#sheet` after `steps` is run."""
        engine = node_binary()
        if not engine:
            self.skipTest("node is not installed")
        script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
        script = script[: script.rindex("init();")]  # the page is not started: only its ways of drawing are asked for
        check = (
            self.FAKE_PAGE + script + "\nS.bots=" + json.dumps([{"id": "m4", "name": "采集", "role": "intake", "model": "glm-5.4", "purpose": "", "status": "idle"}]) + ";"
            "S.dialogs={m4:{threads:" + json.dumps([dict(t, blocks=[{"type": "message", "who": "glm", "text": "第 %s 件事的话" % t["item"], "at": "2026-12-20T00:00:00+00:00"}]) for t in self.THREADS]) + "}};"
            "S.sheet='m4';" + steps + "process.stdout.write(document.querySelector('#sheet').innerHTML);\n"
        )
        done = subprocess.run([engine, "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_the_card_as_drawn_opens_on_one_conversation_under_an_index_of_them_all(self) -> None:
        drawn = self.draw("renderSheet(true);")
        # The index, open, with all three; under it one conversation only — the one working, none being kept.
        self.assertEqual((drawn.count('data-thread="'), drawn.count('<section class="thread">')), (3, 1))
        self.assertIn("3 个事项，各占一段", drawn)
        self.assertIn('aria-selected="true" data-thread="6"', drawn)
        self.assertIn("第 6 件事的话", drawn)
        self.assertNotIn("第 17 件事的话", drawn)
        self.assertNotIn("第 2 件事的话", drawn)
        # Another one picked from the index: it is the one shown, and the index folds to a line.
        drawn = self.draw("renderSheet(true);S.thread['m4']='2';S.threadIndex['m4']=false;renderSheet(true);")
        self.assertEqual((drawn.count('data-thread="'), drawn.count('<section class="thread">'), drawn.count('aria-expanded="false"')), (1, 1, 1))
        self.assertIn("第 2 件事的话", drawn)
        self.assertNotIn("第 6 件事的话", drawn)
        # One conversation only: no index, just it.
        drawn = self.draw("S.dialogs.m4.threads=[S.dialogs.m4.threads[0]];renderSheet(true);")
        self.assertEqual((drawn.count('class="tindex"'), drawn.count('<section class="thread">')), (0, 1))
        self.assertIn("第 17 件事的话", drawn)

    def test_the_card_shows_the_index_only_where_there_is_more_than_one_conversation_and_only_the_one_picked(self) -> None:
        script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
        self.assertIn("const listed=threads.length>1,wide=S.threadIndex[S.sheet]!==false;", script)
        self.assertIn("const shown=listed?threads.filter(t=>String(t.item)===String(picked)):threads;", script)
        self.assertIn("(listed?threadIndexHtml(threads,picked,wide):'')+", script)
        self.assertIn("shown.map(threadHtml).join('')", script)
        self.assertIn("thread:{},threadIndex:{},", script)
        # Picking a row folds the index and starts that conversation at its top; the head line opens the index again; a card opens with it open.
        self.assertIn("if(b.dataset.thread&&S.sheet){S.thread[S.sheet]=b.dataset.thread;S.threadIndex[S.sheet]=false;S.sheetScroll=0;S.sheetSig='';renderSheet(true);return;}", script)
        self.assertIn("if(b.hasAttribute('data-thread-index')&&S.sheet){S.threadIndex[S.sheet]=b.getAttribute('aria-expanded')!=='true';S.sheetSig='';renderSheet(true);return;}", script)
        self.assertIn("S.sheetScroll=0;S.sheetSig='';S.threadIndex[id]=true;closePanes();", script)


if __name__ == "__main__":
    unittest.main()
