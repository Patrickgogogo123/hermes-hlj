#!/usr/bin/env python3
"""The shape of the flow: which bots stand on it, who hands work to whom, and where the work comes out.

The shape lives in the home as hlj-team/workflow.json. Until the owner changes
it on the page there is no file, and the shape is the one the team ships with:
the intake, every locator, the judge, and below the judge the ways out.

Work only runs downwards: from an intake to anyone below it, from a locator to
a locator or a judge, from a judge to a judge, a fixer or an outlet, from a
fixer to an outlet. An outlet is where an item leaves the flow: a message to a
group, a merge request on GitLab, or a file on this machine. Nothing here talks
to a model or reads a credential; a node is a bot's id (or the name of a way
out), the kinds of item it takes, and the place its card sits.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

import botkeys
from bots import catalog

FILE = "workflow.json"
# Who stands above whom. An edge may join a rank to its own (a locator after a locator, a judge after a judge), never a higher one to a lower.
RANK = {"intake": 0, "locator": 1, "judge": 2, "fixer": 3, "outlet": 4}
OUTLET = "outlet"
# The ways out, by the id of the node that is each one: a message to a group, a merge request, a file on this machine.
# These three are the ids the team ships with; more nodes of the same way may stand beside them, each under its own id,
# named after the way (webhook, webhook-2, …). What makes a node a way out is its "outlet" field, not its id.
OUTLETS = {"outwebhook": "webhook", "outgitlab": "gitlab", "outspec": "spec"}
# The ways out there are: a node says one of these in its "outlet" field, and there may be as many of each as wanted.
WAY_NAMES = ("webhook", "gitlab", "spec")
# What a node made for a way out may be called: letters, digits and dashes, but never a bot's id (those carry no dash).
OUTLET_ID = re.compile(r"^[a-z][a-z0-9-]{0,23}$")
# What each way out takes when the owner has not said: the kind of item it was made for.
OUTLET_TYPES = {"webhook": ("consultation",), "gitlab": ("debug",), "spec": ("requirement",)}
# The variables a group robot's address is kept in, for the way out that sends to a group.
WEBHOOK_ENVS = ("HLJ_FEEDBACK_WEBHOOK_URL", "HLJ_DEEP_WEBHOOK_URL")
# How many cards and lines a flow may be drawn with, and how far from the corner a card may sit.
MAX_NODES = 40
MAX_EDGES = 200
MAX_PLACE = 100000
DOWNHILL = "采集 → 定位 → 裁定 → 修复 → 出口；定位可以再接定位，裁定可以再接裁定；只有裁定和修复能连到出口"
_BRANCH = re.compile(r"^[\w./-]{1,80}$")


def default() -> dict[str, Any]:
    """The shape the team ships with, as it would be written down.

    The judge hands to the fixer and to every way out, and the fixer to GitLab: a bug goes down through a fix
    to a merge request, a question to the group, a wish to a file. With no fixer on the way the merge request
    still opens, with the report in it.
    """
    fixer, (webhook, gitlab, spec) = "fixer", tuple(OUTLETS)
    nodes = [{"id": bot_id, "x": None, "y": None} for bot_id in (catalog.INTAKE, *catalog.LOCATORS, catalog.JUDGE, fixer)]
    nodes += [{"id": outlet, "x": None, "y": None, "outlet": OUTLETS[outlet], "types": list(OUTLET_TYPES[OUTLETS[outlet]])} for outlet in (webhook, gitlab, spec)]
    return {
        "version": 0,
        "nodes": nodes,
        "edges": [{"from": catalog.INTAKE, "to": bot_id} for bot_id in catalog.LOCATORS]
        + [{"from": bot_id, "to": catalog.JUDGE} for bot_id in catalog.LOCATORS]
        + [{"from": catalog.JUDGE, "to": below} for below in (fixer, webhook, spec, gitlab)]
        + [{"from": fixer, "to": gitlab}],
    }


def legacy() -> dict[str, Any]:
    """The shape the team shipped with before there were ways out: the intake, every locator, the judge, and nothing below it.

    An item made before shapes were written on items has none to go by, and still goes this way: its two drafts
    are pushed to the two groups as they always were, never to a fixer or a way out that came later.
    """
    return {
        "version": 0,
        "nodes": [{"id": bot_id, "x": None, "y": None} for bot_id in (catalog.INTAKE, *catalog.LOCATORS, catalog.JUDGE)],
        "edges": [{"from": catalog.INTAKE, "to": bot_id} for bot_id in catalog.LOCATORS] + [{"from": bot_id, "to": catalog.JUDGE} for bot_id in catalog.LOCATORS],
    }


def _place(value: Any) -> int | None:
    """Where a card sits on one axis, in whole pixels. Anything else is no place at all."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return min(MAX_PLACE, max(0, int(value)))


def _types(value: Any) -> list[str] | None:
    """What a node takes, as the owner said it: None when they said nothing (it takes everything), [] when nothing of it holds."""
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        return []
    said = {str(entry).strip() for entry in value}
    return [task_type for task_type in catalog.TASK_TYPES if task_type in said] or []


def way_of(node: Mapping[str, Any]) -> str:
    """Which way out a node is, said on itself; the shipped ids keep saying it the old way, by their name."""
    node_id = str(node.get("id") or "")
    said = str(node.get("outlet") or "").strip()
    if node_id in OUTLETS:
        return OUTLETS[node_id]
    return said if said in OUTLET_TYPES else ""


def _settings(way: str, value: Any) -> dict[str, Any]:
    """What an outlet is told besides the kinds it takes: the branch a merge request aims at, the variable a robot's address is in."""
    if not isinstance(value, Mapping):
        return {}
    if way == "gitlab":
        branch = str(value.get("branch") or "").strip()
        return {"branch": branch} if _BRANCH.fullmatch(branch) else {}
    if way == "webhook":
        env = str(value.get("env") or "").strip()
        return {"env": env} if env in WEBHOOK_ENVS else {}
    return {}


def normalize(doc: Any) -> dict[str, list[dict[str, Any]]] | None:
    """Whatever came in, brought to the shape that is kept. None when it is not a shape at all.

    A node is an id and its place, and for a way out also the kinds it takes and what it is told. A line joins
    two nodes that are both there, never one node to itself, and the same line twice is one line. Whatever does
    not hold is left out rather than refused here: whether what is left can run is a question for validate.
    """
    if not isinstance(doc, Mapping):
        return None
    raw_nodes, raw_edges = doc.get("nodes"), doc.get("edges")
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        return None
    nodes: list[dict[str, Any]] = []
    ids: set[str] = set()
    for node in raw_nodes[:MAX_NODES]:
        if not isinstance(node, Mapping):
            continue
        bot_id = node.get("id")
        if not isinstance(bot_id, str) or bot_id in ids:
            continue
        way = way_of(node)
        # A bot's id is its own; a node made for a way out may also be called after the way (webhook, webhook-2, …).
        if not (catalog.BOT_ID.fullmatch(bot_id) or (way and OUTLET_ID.fullmatch(bot_id))):
            continue
        kept: dict[str, Any] = {"id": bot_id, "x": _place(node.get("x")), "y": _place(node.get("y"))}
        types = _types(node.get("types"))
        if way:
            # A way out always says what it takes: what the owner said, or what it was made for.
            kept["outlet"] = way
            kept["types"] = types if types else list(OUTLET_TYPES[way])
            settings = _settings(way, node.get("settings"))
            if settings:
                kept["settings"] = settings
        elif types is not None:
            kept["types"] = types
        nodes.append(kept)
        ids.add(bot_id)
    edges: list[dict[str, str]] = []
    drawn: set[tuple[str, str]] = set()
    for edge in raw_edges[:MAX_EDGES]:
        if not isinstance(edge, Mapping):
            continue
        start, end = edge.get("from"), edge.get("to")
        if not isinstance(start, str) or not isinstance(end, str):
            continue
        if start not in ids or end not in ids or start == end or (start, end) in drawn:
            continue
        drawn.add((start, end))
        edges.append({"from": start, "to": end})
    return {"nodes": nodes, "edges": edges}


def _downhill(start: str, end: str) -> bool:
    """Whether work may run from one part to another."""
    if end == OUTLET:
        return start in ("judge", "fixer")
    if start == OUTLET:
        return False
    if RANK[start] < RANK[end]:
        return True
    return RANK[start] == RANK[end] and start != "intake"


def _goes_round(shape: Mapping[str, Any]) -> bool:
    """Whether the lines lead back to where they started. Work that goes round never ends."""
    waiting = {node["id"]: 0 for node in shape["nodes"]}
    feeds: dict[str, list[str]] = {node["id"]: [] for node in shape["nodes"]}
    for edge in shape["edges"]:
        waiting[edge["to"]] += 1
        feeds[edge["from"]].append(edge["to"])
    queue = [bot_id for bot_id, count in waiting.items() if not count]
    seen = 0
    while queue:
        seen += 1
        for nxt in feeds[queue.pop(0)]:
            waiting[nxt] -= 1
            if not waiting[nxt]:
                queue.append(nxt)
    return seen != len(waiting)


def validate(roles: Mapping[str, str], shape: Mapping[str, Any]) -> list[str]:
    """What is wrong with a shape as a flow, in words for the owner. Nothing back means it can run.

    `roles` says what part each bot plays; a way out plays "outlet".
    """
    problems: list[str] = []
    if not shape["nodes"]:
        problems.append("流程图上至少要留一个节点。")
    for node in shape["nodes"]:
        if node["id"] not in roles:
            problems.append(f"没有叫 {node['id']} 的 bot。")
        if node.get("types") is not None and not node["types"]:
            problems.append(f"{node['id']} 至少要接一类事项：排障、使用咨询或需求。")
    for edge in shape["edges"]:
        start, end = edge["from"], edge["to"]
        if start in roles and end in roles and not _downhill(roles[start], roles[end]):
            problems.append(f"连线只能往下走（{DOWNHILL}），{start} 连不到 {end}。")
    if not problems and _goes_round(shape):
        problems.append("连线绕成了一个圈：工作只能往下流，不能回到上游。")
    return problems


def path(config: Mapping[str, Any]) -> Path:
    return Path(config["data_dir"]) / FILE


def load(config: Mapping[str, Any]) -> dict[str, Any]:
    """The shape as it stands: the one kept in the home, or the shipped one where nothing was ever kept.

    A shape kept at version 0 is the shipped one with its cards moved: nobody drew a line of their own yet. If it is the
    shape as it shipped before there were ways out, the shape the team ships now stands in its place, where the cards were put.
    """
    doc = botkeys.read_json(path(config))
    shape = normalize(doc)
    if shape is None:
        return default()
    version = doc.get("version")
    kept = version if isinstance(version, int) and not isinstance(version, bool) and version >= 0 else 0
    if kept == 0 and _same(shape, legacy()):
        return reshaped(shape)
    return {"version": kept, **shape}


def reshaped(shape: Mapping[str, Any]) -> dict[str, Any]:
    """The shipped shape, with every card that was kept where it was put."""
    placed = {node["id"]: node for node in shape["nodes"]}
    return {"version": 0, "nodes": [{**node, "x": placed.get(node["id"], node).get("x"), "y": placed.get(node["id"], node).get("y")} for node in default()["nodes"]], "edges": default()["edges"]}


def _same(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """Whether two shapes carry work the same way. Where a card sits does not count."""
    def nodes(shape: Mapping[str, Any]) -> set[tuple[Any, ...]]:
        return {(node["id"], str(node.get("outlet") or ""), tuple(node.get("types") or ()), tuple(sorted((node.get("settings") or {}).items()))) for node in shape["nodes"]}
    return nodes(a) == nodes(b) and {
        (edge["from"], edge["to"]) for edge in a["edges"]
    } == {(edge["from"], edge["to"]) for edge in b["edges"]}


def parts(config: Mapping[str, Any], shape: Mapping[str, Any] | None = None) -> dict[str, str]:
    """What part every node on a shape plays: the bots', and "outlet" for the ways out there.

    Without a shape to go by, only the shipped ways out are named; every node of a shape that says
    what it is counts too, so a flow may carry any number of ways out of the same kind.
    """
    roles = {bot["id"]: str(bot["role"]) for bot in catalog.definitions(config)}
    if shape is None:
        roles.update({outlet: OUTLET for outlet in OUTLETS})
        return roles
    roles.update({node["id"]: OUTLET for node in shape["nodes"] if way_of(node)})
    return roles


def save(config: Mapping[str, Any], doc: Any) -> tuple[dict[str, Any], list[str]]:
    """Keep the shape the owner drew. What comes back is the shape as it now stands, and what was wrong with it.

    The version moves only when the shape itself did: where a card sits is not how work flows,
    so moving one changes nothing that an item on its way would notice.
    """
    shape = normalize(doc)
    if shape is None:
        return load(config), ["流程图的格式不对。"]
    problems = validate(parts(config, shape), shape)
    if problems:
        return load(config), problems
    current = load(config)
    kept = {"version": int(current["version"]) + (0 if _same(current, shape) else 1), **shape}
    try:
        botkeys.write_json(path(config), kept)
    except OSError:
        return current, ["没能写进流程图文件。"]
    return kept, []


def plan(shape: Mapping[str, Any], source: str) -> dict[str, Any]:
    """The part of the flow an item goes through, from the bot that made it downwards.

    It is written on the item when the item is made, so that a flow changed
    later leaves an item already on its way alone. `nodes` is in the order work
    reaches them; `up` and `down` say who hands to each and who each hands to.
    `outlets`, `types` and `settings` say of each node whether it is a way out,
    which kinds of item it takes (only where that was said), and what it is told.
    """
    down: dict[str, list[str]] = {}
    for edge in shape.get("edges") or []:
        down.setdefault(str(edge["from"]), []).append(str(edge["to"]))
    reached: list[str] = []
    seen: set[str] = set()
    frontier = list(down.get(source, []))
    while frontier:
        bot_id = frontier.pop(0)
        if bot_id in seen:
            continue
        seen.add(bot_id)
        reached.append(bot_id)
        frontier.extend(down.get(bot_id, []))
    # In the order work arrives: nobody before everyone above it.
    waiting = {bot_id: 0 for bot_id in reached}
    for bot_id in reached:
        for nxt in down.get(bot_id, []):
            if nxt in seen:
                waiting[nxt] += 1
    queue = [bot_id for bot_id in reached if not waiting[bot_id]]
    order: list[str] = []
    while queue:
        bot_id = queue.pop(0)
        order.append(bot_id)
        for nxt in down.get(bot_id, []):
            if nxt in seen:
                waiting[nxt] -= 1
                if not waiting[nxt]:
                    queue.append(nxt)
    # A shape that was never checked may go round; what is left is kept at the end rather than lost.
    order.extend(bot_id for bot_id in reached if bot_id not in order)
    kept = {str(node.get("id")): node for node in shape.get("nodes") or [] if isinstance(node, Mapping)}
    return {
        "v": int(shape.get("version") or 0), "source": source, "nodes": order,
        "up": {bot_id: [above for above in order if bot_id in down.get(above, [])] for bot_id in order},
        # The maker of an item is named too, under its own id: whoever hands the item out reads who is right below it here.
        "down": {
            **{bot_id: [nxt for nxt in down.get(bot_id, []) if nxt in seen] for bot_id in order},
            source: [nxt for nxt in down.get(source, []) if nxt in seen],
        },
        "outlets": {bot_id: way_of(kept[bot_id]) for bot_id in order if way_of(kept.get(bot_id) or {})},
        "types": {bot_id: list(kept[bot_id]["types"]) for bot_id in order if isinstance((kept.get(bot_id) or {}).get("types"), list)},
        "settings": {bot_id: dict(kept[bot_id].get("settings") or {}) for bot_id in order if way_of(kept.get(bot_id) or {})},
    }


def public(config: Mapping[str, Any]) -> dict[str, Any]:
    """The shape for the page: each node with the part its bot plays, so the page need not guess."""
    shape = load(config)
    roles = parts(config, shape)
    return {
        "version": shape["version"], "edges": shape["edges"],
        "nodes": [{**node, "role": roles.get(node["id"], ""), "outlet": way_of(node)} for node in shape["nodes"]],
    }
