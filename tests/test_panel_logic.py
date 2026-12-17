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
        between("function layout(flow,room){", "// One sentence on how work goes down the flow"),
        between("function selTools(){", "// A pipe between two bots"),
        between("// ---- the flow as the owner draws it", "// A line being dragged follows the pointer"),
    ])


def card_logic() -> str:
    """The parts that draw a card, name what stands on the flow, and say in a sentence how work goes down it."""
    script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)

    def between(start: str, end: str) -> str:
        a, b = script.index(start), script.index(end, script.index(start))
        return script[a:b]

    return "\n".join([
        between("function nameOf(id){", "function avatar(bot,cls){"),
        between("function nodeState(b){", "// Where every card goes"),
        between("function flowText(){", "function selTools(){"),
        between("function outletSecretHtml(", "// A way out's settings"),
        between("// ---- the ways out", "async function showOutlet(id){"),
        between("function showSettingsTab(", "async function saveSoul(reset){"),
        between("// ---- 新手指引", "// ---- wiring"),
    ])


def picker_logic() -> str:
    """The parts that choose a model out of the vendors' lists: what a dialog opens on, and what a pick fills in."""
    script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
    a, b = script.index("const esc="), script.index("const $=")
    c = script.index("// ---- the models there are to choose from")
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
        if not shutil.which("node"):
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
        done = subprocess.run(["node", "-"], input=check, text=True, capture_output=True)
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
        if not shutil.which("node"):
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
        done = subprocess.run(["node", "-"], input=check, text=True, capture_output=True)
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
        if not shutil.which("node"):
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
        done = subprocess.run(["node", "-"], input=check, text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_way_out_is_drawn_as_a_card_that_says_what_it_takes_and_whether_it_is_ready(self) -> None:
        flow = shipped()
        outlets = [
            {"id": "outwebhook", "way": "webhook", "name": "群消息", "types": ["consultation"], "configured": False, "detail": "还没有配置群的机器人地址"},
            {"id": "outgitlab", "way": "gitlab", "name": "GitLab MR", "types": ["debug"], "configured": True, "detail": "git.example.test"},
            {"id": "outspec", "way": "spec", "name": "spec.md", "types": ["requirement"], "configured": True, "detail": ""},
        ]
        out = self.run_page(flow, "{webhook:nodeHtml(cardOf('outwebhook'),{x:1,y:2}),gitlab:nodeHtml(cardOf('outgitlab'),{x:1,y:2}),spec:nodeHtml(cardOf('outspec'),{x:1,y:2}),names:[nameOf('outwebhook'),nameOf('fixer'),cardOf('outwebhook').role,cardOf('nobody')],text:flowText()}", outlets, [{"id": bot_id, "name": bot_id, "role": ROLES[bot_id]} for bot_id in LIBRARY])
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
        self.assertEqual(out["text"], "m4 把事项派下去；qwen、ds、glm 查日志、查数仓、读代码；glm54 裁定、写稿；fixer 在工作副本里改代码；从出口送出去：群消息（使用咨询）、GitLab MR（排障）、spec.md（需求）。点开任何一个 bot，看它和别的 bot 说了什么。")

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
        self.assertIn("只写进本机的 .env", out["gitlab"])
        self.assertIn('type="text"', out["webhook"])
        self.assertIn("disabled", out["webhook"])
        self.assertNotIn('data-act="outlet-secret-save"', out["webhook"])
        self.assertEqual(out["spec"], "")


class PickTests(unittest.TestCase):
    """The picker as the settings dialog uses it: GLM 5.4's dialog, with glm-5.3-flash in the box and the zhipu provider chosen."""

    def pick(self, steps: str, current: str = "glm-5.3-flash", editable: bool = True, answer: dict = LIST, maker: str = "zhipu") -> dict:
        if not shutil.which("node"):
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
        done = subprocess.run(["node", "-"], input=check, text=True, capture_output=True)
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


if __name__ == "__main__":
    unittest.main()
