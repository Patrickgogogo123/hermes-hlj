#!/usr/bin/env python3
"""The panel's own assistant: a model that answers in words and acts on the panel.

The owner says what they want in one line — a bot made, a bot moved, another
group robot wired in — and the assistant asks for whatever is still missing,
then does the work through the same doors the page itself uses. It holds no
powers of its own: every change goes through the functions behind the panel's
own routes, passed in as `ops`, so there is no second way into the panel to
keep safe. The model that answers for it and the provider it answers on live
in the home as hlj-team/assist.json; its key is the provider's own.

Credentials pass through this module once, on the way into a writer, and are
never put in a reply, an action line or an error.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping, Sequence

import botgraph
import botkeys
import botmodel
from bots import catalog

# A conversation that turns into work takes a few rounds of tool calls; past this the answer
# is "come at it in steps" rather than a silent hang.
ROUNDS = 6
# What the page sends back of its own side of the talk.
HISTORY_MESSAGES = 16
HISTORY_CHARS = 4000
TEXT_CHARS = 8000
MAX_ACTIONS = 20

FILE = "assist.json"
DEFAULT_SETTINGS = {"provider": "zhipu", "model": "glm-5.3-flash"}

Ops = dict[str, Callable[..., Any]]


# ---------------------------------------------------------------- what it runs on, and what it is told

def settings_path(config: Mapping[str, Any]) -> Any:
    return botgraph.path(config).parent / FILE


def settings(config: Mapping[str, Any]) -> dict[str, Any]:
    """The model the assistant answers with: what the home chose, else the one it ships with."""
    doc = botkeys.read_json(settings_path(config))
    chosen = doc if isinstance(doc, dict) else {}
    provider = str(chosen.get("provider") or DEFAULT_SETTINGS["provider"]).strip()
    model = str(chosen.get("model") or DEFAULT_SETTINGS["model"]).strip()
    known = provider in (config.get("triage_providers") or {})
    return {"provider": provider if known else str(DEFAULT_SETTINGS["provider"]), "model": model or str(DEFAULT_SETTINGS["model"]), "ready": known}


def save_settings_file(config: Mapping[str, Any], payload: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
    """Choose the model the assistant answers with. The page's own picker offers the same list."""
    providers = config.get("triage_providers") or {}
    provider = str(payload.get("provider") or "").strip()
    model = str(payload.get("model") or "").strip()
    if provider not in providers:
        return {"ok": False, "error": "没有这个服务商。"}, 200
    if not catalog.MODEL_NAME.fullmatch(model):
        return {"ok": False, "error": "模型 ID 只能用字母、数字和 . - _ : @，最多 120 个字符。"}, 200
    try:
        botkeys.write_json(settings_path(config), {"provider": provider, "model": model})
    except OSError:
        return {"ok": False, "error": "没能写进配置文件。"}, 500
    return {"ok": True, **settings(config)}, 200


def _bot_for(config: Mapping[str, Any]) -> dict[str, Any]:
    chosen = settings(config)
    return {"id": "assist", "name": "助手", "provider": chosen["provider"], "model": chosen["model"], "params": {"enable_thinking": False}}


SYSTEM = (
    "你是 HLJ 排障面板的助手，替主人在面板上动手：建 bot、改 bot 的模型/角色/名字、加出口、连线、断线、"
    "保存密钥、查看事项。规则：\n"
    "1. 动手前先看 panel_overview，弄清现状，别凭空猜 id 和模型。\n"
    "2. 信息不全时先问，一次只问最要紧的一两条；能自己从现状推出来的不要问（比如默认出口该接哪类事项）。\n"
    "3. 主人要的和你判断的都做完后，用工具动手，再用一两句话汇报做了什么、有什么要注意的。别报密钥的值，只说存进了哪个变量。\n"
    "4. 事项的处理是小队的活，别替流程下结论；主人问进展就用 list_items 看。\n"
    "5. 一次改动一步到位，别重复做已经做成的事。说话简短，用中文。"
)

# The names of the parts, as the page says them.
ROLE_NAMES = {"intake": "采集", "locator": "定位", "judge": "裁定", "fixer": "修复", "outlet": "出口"}

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "panel_overview",
            "description": "看一眼面板现状：有哪些 bot（角色/模型/服务商/有没有密钥）、流程连线、出口、服务商、最近的事项。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_bot",
            "description": "新建一个 bot 并放上流程图。role 是它在流程里的位置（intake 采集 / locator 定位 / judge 裁定 / fixer 修复）；model 是模型 ID；provider 是服务商别名。",
            "parameters": {
                "type": "object",
                "properties": {
                    "role": {"type": "string", "enum": ["intake", "locator", "judge", "fixer"]},
                    "model": {"type": "string"},
                    "provider": {"type": "string"},
                    "name": {"type": "string", "description": "给它起的名字，可选。"},
                    "purpose": {"type": "string", "description": "一句话说明它的职责，可选。"},
                },
                "required": ["role", "model", "provider"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "change_bot",
            "description": "改一个已有的 bot：名字、模型、服务商、角色（等于挪到另一条带上）、模型参数。给哪些字段就改哪些。",
            "parameters": {
                "type": "object",
                "properties": {
                    "bot_id": {"type": "string"},
                    "name": {"type": "string"},
                    "model": {"type": "string"},
                    "provider": {"type": "string"},
                    "role": {"type": "string", "enum": ["locator", "judge", "fixer"]},
                    "params": {"type": "object"},
                },
                "required": ["bot_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "connect",
            "description": "在流程图上连一条线：from 的活儿干完交给 to。只能顺着 采集→定位→裁定→修复→出口 往下连。",
            "parameters": {"type": "object", "properties": {"from": {"type": "string"}, "to": {"type": "string"}}, "required": ["from", "to"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "disconnect",
            "description": "断开流程图上一条线。",
            "parameters": {"type": "object", "properties": {"from": {"type": "string"}, "to": {"type": "string"}}, "required": ["from", "to"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_outlet",
            "description": "加一个出口节点：way 是 webhook（推群消息）/ gitlab（建 MR）/ spec（写 spec.md）。同一类出口可以有多个，比如两个群机器人各推一个群。",
            "parameters": {
                "type": "object",
                "properties": {
                    "way": {"type": "string", "enum": ["webhook", "gitlab", "spec"]},
                    "types": {"type": "array", "items": {"type": "string", "enum": ["debug", "consultation", "requirement"]}, "description": "接哪几类事项，缺省按出口类型给默认。"},
                },
                "required": ["way"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_node",
            "description": "把一个节点（bot 或出口）从流程图上拿掉；连着它的线一起断。bot 本体还在库里，没有删掉。",
            "parameters": {"type": "object", "properties": {"node_id": {"type": "string"}}, "required": ["node_id"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "monitor_groups",
            "description": "看或改监控的群：巡检每轮盯哪些企业微信群。action=list 列出；action=add 加一个群；action=remove 删一个群。这个列表同时管着面板自己的自动巡检。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "add", "remove"]},
                    "group": {"type": "string", "description": "action=add/remove 时的群名，要和企业微信里显示的名字一致。"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_soul",
            "description": "给某个 bot 写它自己这层的提示词（守则），叠在它那一级的定位词之上；每层共用定位词，每个 bot 的守则可以不同。text 留空就清掉自己的守则。第一行要用 # 起个标题。",
            "parameters": {"type": "object", "properties": {"bot_id": {"type": "string"}, "text": {"type": "string"}}, "required": ["bot_id", "text"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_secret",
            "description": "把主人给的密钥/地址存进本机 .env 的对应变量：服务商的 key（auth_env 名）、群机器人地址（HLJ_FEEDBACK_WEBHOOK_URL / HLJ_DEEP_WEBHOOK_URL）、GitLab 令牌（GITLAB_TOKEN）。",
            "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "value": {"type": "string"}}, "required": ["name", "value"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "try_provider_key",
            "description": "存之前试一下某服务商的 key 好不好使：花一个 token 问模型一声，不动任何文件。",
            "parameters": {"type": "object", "properties": {"provider": {"type": "string"}, "value": {"type": "string"}}, "required": ["provider", "value"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_items",
            "description": "看事项：编号、标题、状态。status 缺省给未结的，填 all 看全部。",
            "parameters": {"type": "object", "properties": {"status": {"type": "string", "enum": ["open", "all"]}}},
        },
    },
]


# ---------------------------------------------------------------- the flow edits, done here where the graph lives

def _shape_edit(config: Mapping[str, Any], edit: Callable[[dict[str, Any]], dict[str, Any]] | None) -> tuple[dict[str, Any], list[str]]:
    """Load the flow, let `edit` change it, keep it. What was wrong with it comes back in words."""
    shape = botgraph.load(config)
    if edit is not None:
        shape = edit(shape)
    kept, problems = botgraph.save(config, shape)
    return kept, problems


def _compact(answer: Any, status: int) -> dict[str, Any]:
    """What of a route's answer the model needs: the words it may act on, not the payload the page would draw."""
    value = answer if isinstance(answer, dict) else {}
    kept = {key: value[key] for key in ("ok", "error", "id", "name", "placed", "warning", "dropped", "message") if key in value}
    if "ok" not in kept:
        kept["ok"] = status == 200
    return kept


def way_label(way: str) -> str:
    """The way out's name as the page says it."""
    return {"webhook": "群消息", "gitlab": "GitLab MR", "spec": "spec.md"}.get(way, way)


def _tool_call(name: str, args: Mapping[str, Any], config: Mapping[str, Any], ops: Ops, actions: list[str]) -> dict[str, Any]:
    if name == "panel_overview":
        return ops["overview"]()
    if name == "create_bot":
        out = _compact(*ops["make_bot"]({key: args[key] for key in ("role", "model", "provider", "name", "purpose") if key in args}))
        if out.get("ok"):
            actions.append(f"建了 bot {args.get('name') or out.get('id')}（{ROLE_NAMES.get(str(args.get('role')), args.get('role'))} · {args.get('model')}）")
        return out
    if name == "change_bot":
        out = _compact(*ops["save_settings"](str(args.get("bot_id") or ""), {key: args[key] for key in ("name", "model", "provider", "role", "params") if key in args}))
        if out.get("ok"):
            done = "、".join(str(args[key]) for key in ("name", "model", "provider", "role") if key in args) or "参数"
            actions.append(f"改了 bot {args.get('bot_id')}（{done}）")
        return out
    if name == "write_soul":
        bot_id, text = str(args.get("bot_id") or ""), str(args.get("text") or "")
        out = _compact(*ops["save_soul"](bot_id, {"soul": text}))
        if out.get("ok"):
            actions.append(("写了" if text.strip() else "清掉了") + f" bot {bot_id} 自己的守则")
        return out
    if name in ("connect", "disconnect"):
        a, b = str(args.get("from") or ""), str(args.get("to") or "")

        def edit(shape: dict[str, Any]) -> dict[str, Any]:
            edges = [edge for edge in shape["edges"] if not (str(edge["from"]) == a and str(edge["to"]) == b)]
            if name == "connect" and not any(str(edge["from"]) == a and str(edge["to"]) == b for edge in edges):
                edges = edges + [{"from": a, "to": b}]
            return {"nodes": shape["nodes"], "edges": edges}

        kept, problems = _shape_edit(config, edit)
        # A missing id never reaches the validator: it is named here instead.
        on_flow = {str(node.get("id")) for node in kept["nodes"]}
        if a not in on_flow or b not in on_flow:
            return {"ok": False, "error": "流程图上没有这个节点。"}
        if problems:
            return {"ok": False, "error": problems[0]}
        if name == "connect":
            actions.append(f"连了线 {a} → {b}")
        else:
            actions.append(f"断了线 {a} → {b}")
        return {"ok": True}
    if name == "add_outlet":
        way = str(args.get("way") or "")
        if way not in botgraph.WAY_NAMES:
            return {"ok": False, "error": "出口类型只有 webhook、gitlab、spec。"}
        types = args.get("types") if isinstance(args.get("types"), list) else None
        bad = [kind for kind in (types or []) if kind not in ("debug", "consultation", "requirement")]
        if bad:
            return {"ok": False, "error": "事项类型只有 debug、consultation、requirement。"}
        before = {str(node.get("id")) for node in botgraph.load(config)["nodes"]}
        created: list[str] = []

        def edit(shape: dict[str, Any]) -> dict[str, Any]:
            taken = before | {str(node.get("id")) for node in shape["nodes"]}
            serial, node_id = 1, way
            while node_id in taken:
                serial += 1
                node_id = f"{way}-{serial}"
            created.append(node_id)
            node: dict[str, Any] = {"id": node_id, "x": None, "y": None, "outlet": way, "types": list(types) if types else list(botgraph.OUTLET_TYPES[way])}
            return {"nodes": [*shape["nodes"], node], "edges": shape["edges"]}

        kept, problems = _shape_edit(config, edit)
        if problems:
            return {"ok": False, "error": problems[0]}
        node_id = created[-1] if created else way
        actions.append(f"加了出口 {node_id}（{way_label(way)}）")
        return {"ok": True, "id": node_id}
    if name == "remove_node":
        node_id = str(args.get("node_id") or "")

        def edit(shape: dict[str, Any]) -> dict[str, Any]:
            return {
                "nodes": [node for node in shape["nodes"] if str(node.get("id")) != node_id],
                "edges": [edge for edge in shape["edges"] if str(edge["from"]) != node_id and str(edge["to"]) != node_id],
            }

        before = {str(node.get("id")) for node in botgraph.load(config)["nodes"]}
        kept, problems = _shape_edit(config, edit)
        if problems:
            return {"ok": False, "error": problems[0]}
        after = {str(node.get("id")) for node in kept["nodes"]}
        if node_id not in before:
            return {"ok": False, "error": "流程图上没有这个节点。"}
        if node_id in after:
            return {"ok": False, "error": "没能拿掉这个节点。"}
        actions.append(f"拿掉了节点 {node_id}")
        return {"ok": True}
    if name == "save_secret":
        out = _compact(*ops["save_secret"](str(args.get("name") or ""), str(args.get("value") or "")))
        if out.get("ok"):
            actions.append(f"把密钥存进了 {out.get('name')}")
        return out
    if name == "try_provider_key":
        return _compact(*ops["try_key"](str(args.get("provider") or ""), str(args.get("value") or "")))
    if name == "list_items":
        return ops["list_items"](str(args.get("status") or "open"))
    if name == "monitor_groups":
        action = str(args.get("action") or "list")
        group = str(args.get("group") or "").strip()
        if action == "list":
            return _compact(*ops["monitor_list"]())
        if not group:
            return {"ok": False, "error": "要说出群的名字。"}
        out = _compact(*ops["monitor_change"](action, group))
        if out.get("ok"):
            actions.append(("加了监控群" if action == "add" else "删掉了监控群") + f"「{group}」")
        return out
    return {"ok": False, "error": "没有这个工具。"}


# ---------------------------------------------------------------- the conversation itself

def _messages(text: str, history: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    past = [
        {"role": "assistant" if str(entry.get("role")) == "assistant" else "user", "content": str(entry.get("text") or "")[:HISTORY_CHARS]}
        for entry in history[-HISTORY_MESSAGES:]
        if str(entry.get("text") or "").strip()
    ]
    return [{"role": "system", "content": SYSTEM}, *past, {"role": "user", "content": str(text or "")[:TEXT_CHARS]}]


def run(config: Mapping[str, Any], text: str, history: Sequence[Mapping[str, Any]], ops: Ops) -> tuple[dict[str, Any], int]:
    """One exchange: the owner's words in, the assistant's answer and what it did out."""
    chosen = settings(config)
    if not chosen["ready"]:
        return {"ok": False, "error": "助手还没有可用的模型服务商，先在设置里配好服务商的密钥。"}, 200
    messages, actions = _messages(text, history), []
    try:
        for _ in range(ROUNDS):
            answer = botmodel.complete(config, _bot_for(config), messages, TOOLS)
            calls = answer.get("tool_calls") or []
            if not calls:
                reply = str(answer.get("content") or "").strip()
                if not reply and actions:
                    reply = "做好了：" + "；".join(actions[-3:])
                return {"ok": True, "reply": reply, "actions": actions}, 200
            messages.append({key: answer[key] for key in ("role", "content", "tool_calls") if key in answer})
            for call in calls:
                args = botmodel.arguments(call)
                try:
                    result = _tool_call(str((call.get("function") or {}).get("name") or ""), args, config, ops, actions)
                except (OSError, ValueError, KeyError) as exc:
                    result = {"ok": False, "error": f"本机操作失败：{type(exc).__name__}"}
                messages.append(botmodel.tool_message(call, result))
                if len(actions) >= MAX_ACTIONS:
                    break
            if len(actions) >= MAX_ACTIONS:
                return {"ok": True, "reply": "一口气做了不少，先到这儿；剩下的再说一声。", "actions": actions}, 200
    except botmodel.ModelError as exc:
        if not actions:
            return {"ok": False, "error": _why(exc)}, 200
        return {"ok": True, "reply": f"做了一半模型断了（{_why(exc)}）。已做：{'；'.join(actions)}", "actions": actions}, 200
    return {"ok": True, "reply": "这事儿步骤太多，说小一点我来一步步做。", "actions": actions}, 200


def _why(exc: botmodel.ModelError) -> str:
    """A model refusal, in words the owner can act on; only the code is read, never the provider's body."""
    labels = {
        "MODEL_NO_CREDENTIAL": f"密钥没有配置（{exc.message}）",
        "MODEL_NOT_CONFIGURED": exc.message,
        "MODEL_AUTH_FAILED": "服务商不认这把密钥",
        "MODEL_NO_QUOTA": "这个服务商的余额用完了",
        "MODEL_RATE_LIMITED": "被服务商限流了，过会儿再试",
        "MODEL_NOT_FOUND": "这个模型 ID 服务商不认",
        "MODEL_NOT_ACTIVATED": "这个模型还没开通",
        "MODEL_UPSTREAM_ERROR": "服务商那边出了问题",
    }
    return labels.get(exc.code, "模型没有答上来")
