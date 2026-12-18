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
# The talk itself, kept under the home so that it is the same from every browser that opens the panel.
CHAT_FILE = "assist-chat.json"
CHAT_KEEP = 60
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


def chat_path(config: Mapping[str, Any]) -> Any:
    return botgraph.path(config).parent / CHAT_FILE


def _load_history(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    doc = botkeys.read_json(chat_path(config))
    entries = doc.get("messages") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        return []
    kept = [
        {"role": "assistant" if str(entry.get("role")) == "assistant" else "user", "text": str(entry.get("text") or ""),
         **({"actions": [str(line) for line in entry["actions"]]} if isinstance(entry.get("actions"), list) and entry["actions"] else {}),
         **({"err": True} if entry.get("err") else {})}
        for entry in entries
        if isinstance(entry, dict) and str(entry.get("text") or "").strip() and str(entry.get("role")) in ("user", "assistant")
    ]
    return kept[-CHAT_KEEP:]


def history(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The talk so far, as the page shows it: the last CHAT_KEEP lines, oldest first."""
    return _load_history(config)


def append(config: Mapping[str, Any], role: str, text: str, actions: Sequence[str] | None = None, err: bool = False) -> None:
    """Add one line to the talk kept under the home. A line without words is not kept."""
    words = str(text or "").strip()
    if not words:
        return
    entry: dict[str, Any] = {"role": "assistant" if str(role) == "assistant" else "user", "text": words[:HISTORY_CHARS]}
    if actions:
        entry["actions"] = [str(line)[:200] for line in list(actions)[:MAX_ACTIONS]]
    if err:
        entry["err"] = True
    kept = _load_history(config) + [entry]
    try:
        botkeys.write_json(chat_path(config), {"messages": kept[-CHAT_KEEP:]})
    except OSError:
        # A talk that cannot be written is still answered; it is only not remembered.
        pass


def clear_history(config: Mapping[str, Any]) -> bool:
    """Forget the talk. Whether there was one to forget says if anything changed."""
    path = chat_path(config)
    try:
        if path.exists():
            path.unlink()
            return True
    except OSError:
        return False
    return False


def _bot_for(config: Mapping[str, Any]) -> dict[str, Any]:
    chosen = settings(config)
    return {"id": "assist", "name": "助手", "provider": chosen["provider"], "model": chosen["model"], "params": {"enable_thinking": False}}


SYSTEM = (
    "你是 HLJ 排障面板的主聊天总控，替主人在面板上动手：建 bot、改 bot 的模型/角色/名字、加出口、连线、断线、"
    "保存密钥、看事项进展、评论或重试事项、回答 bot 的提问、管理 GitLab 账号并拉取仓库。规则：\n"
    "1. 动手前先看 panel_overview，弄清现状，别凭空猜 id 和模型。\n"
    "2. 信息不全时先问，一次只问最要紧的一两条；能自己从现状推出来的不要问（比如默认出口该接哪类事项）。\n"
    "3. 主人要的和你判断的都做完后，用工具动手，再用一两句话汇报做了什么、有什么要注意的。别报密钥或令牌的值，只说存进了哪个变量。\n"
    "4. 查证、裁定和修复是小队的活，别替流程下结论。主人问某个问题到哪一步了，用 item_progress 查；要看全部事项用 list_items；"
    "要把新问题或新需求交给采集 bot，用 create_item 新建事项；评论、重试、取消或标记完成、改类型分别用 comment_item、retry_item、close_item、set_item_type。\n"
    "5. 对外动作（推群消息、建 MR）是发给别人看的：先把要发出去的内容原样告诉主人，等主人明确确认后，才调用 answer_ask 并带 confirmed=true；"
    "主人没确认就不要带 confirmed=true。回答 bot 的普通提问、停止回合分别用 answer_ask、stop_turn。\n"
    "6. GitLab：gitlab_account 的 action=status 看状态（含本地保存位置）、verify 验证令牌、save 保存账号（地址、令牌或本地保存位置 root）；拉取全部仓库用 pull_repos，看进度用 pull_status。"
    "令牌只转给工具，不要在回复、动作或提问里重复它的值。\n"
    "7. 一次改动一步到位，别重复做已经做成的事。说话简短，用中文。"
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
    {
        "type": "function",
        "function": {
            "name": "item_progress",
            "description": "查某个事项到哪一步了：按编号或关键词查，给出阶段、定位报告、裁定、修复、出口、待答提问与待确认、最近评论和经过。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "事项编号，或标题/描述里的关键词。"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_item",
            "description": "新建一个事项：把主人说的问题或需求原话交给流程图上的采集 bot，小队照常切类型、派发和处理。",
            "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "comment_item",
            "description": "在某个事项下发一条评论。",
            "parameters": {
                "type": "object",
                "properties": {"number": {"type": "integer", "description": "事项编号。"}, "text": {"type": "string", "description": "评论内容。"}},
                "required": ["number", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "retry_item",
            "description": "重试某个事项失败的环节。",
            "parameters": {"type": "object", "properties": {"number": {"type": "integer", "description": "事项编号。"}}, "required": ["number"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_item",
            "description": "结束一个事项：status=canceled 取消，status=done 标记完成；reason 可选，说明原因。",
            "parameters": {
                "type": "object",
                "properties": {
                    "number": {"type": "integer", "description": "事项编号。"},
                    "status": {"type": "string", "enum": ["canceled", "done"]},
                    "reason": {"type": "string", "description": "取消或标记完成的原因，可选。"},
                },
                "required": ["number", "status"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_item_type",
            "description": "改一个事项的类型：debug（排障）/ consultation（答疑）/ requirement（需求）。只在事项还没送出去之前有用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "number": {"type": "integer", "description": "事项编号。"},
                    "task_type": {"type": "string", "enum": ["debug", "consultation", "requirement"]},
                },
                "required": ["number", "task_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "answer_ask",
            "description": "回答 bot 的提问，或确认/拒绝它要做的对外动作（推群消息、建 MR）。choice 是选项编号（提问有选项时），text 是补充或回答；"
            "confirmed 只在主人明确确认对外动作后才填 true：不是提问而是推送/MR 确认时，没带 confirmed=true 面板会拒绝。",
            "parameters": {
                "type": "object",
                "properties": {
                    "ask_id": {"type": "string", "description": "待答项的 id。"},
                    "text": {"type": "string", "description": "回答或补充说明，可选。"},
                    "choice": {"type": ["integer", "null"], "description": "选项编号，没有就留空。"},
                    "confirmed": {"type": "boolean", "description": "主人已明确确认对外动作时才填 true。"},
                },
                "required": ["ask_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_turn",
            "description": "停止一个正在跑的回合。",
            "parameters": {"type": "object", "properties": {"turn_id": {"type": "string", "description": "回合的 id。"}}, "required": ["turn_id"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gitlab_account",
            "description": "GitLab 账号：action=status 看有没有令牌、账号名和本地保存位置；action=verify 只验证令牌不保存；action=save 保存地址、令牌或本地保存位置"
            "（给了 token 会先验证，失败则不写）。host 缺省为默认地址；token 留空表示用已保存的令牌；root 是代码快照的本地保存位置，要写完整的绝对路径；令牌的值不会出现在回复、动作或报错里。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "verify", "save"]},
                    "host": {"type": "string", "description": "GitLab 地址，可选。"},
                    "token": {"type": "string", "description": "GitLab 令牌，可选。"},
                    "root": {"type": "string", "description": "代码快照的本地保存位置，完整的绝对路径，可选。"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pull_repos",
            "description": "开始把已配置 GitLab 账号下的全部仓库拉到代码快照目录，后台运行；同一时间只跑一个任务。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pull_status",
            "description": "看拉取 GitLab 仓库的进度：是否在跑、当前仓库、已克隆/更新/跳过/失败数量、问题列表和报错。",
            "parameters": {"type": "object", "properties": {}},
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


# ---------------------------------------------------------------- the doors the main chat reaches through

# What an item may be closed as, and what kind it may be set to: the same values the panel's own routes take.
CLOSE_STATUSES = {"canceled": "取消", "done": "标记完成"}
TASK_TYPES = ("debug", "consultation", "requirement")
GITLAB_ACCOUNT_ACTIONS = ("status", "verify", "save")
# Said when the page/server that runs the assistant did not wire a door for a tool.
NO_DOOR = "面板没有提供这个能力。"


def _envelope(value: Any) -> dict[str, Any]:
    """A door's answer as one dict: a route hands back (dict, status) or just the dict."""
    if isinstance(value, tuple):
        value = value[0] if value else {}
    return dict(value) if isinstance(value, Mapping) else {"ok": False, "error": "面板没有给出结果。"}


def _redact(value: Any, secret: str) -> Any:
    """Take a secret out of whatever a door handed back, so it never reaches the model or the page."""
    if not secret:
        return value
    if isinstance(value, str):
        return value.replace(secret, "***")
    if isinstance(value, Mapping):
        return {key: _redact(item, secret) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, secret) for item in value]
    return value


def _call_door(ops: Ops, key: str, *args: Any) -> dict[str, Any]:
    """Hand a tool's work to the panel's own function; a missing door is said, not raised."""
    door = ops.get(key)
    if not callable(door):
        return {"ok": False, "error": NO_DOOR}
    try:
        return _envelope(door(*args))
    except Exception as exc:  # a door that breaks is reported by type only; its message may carry what it was given
        return {"ok": False, "error": f"本机操作失败：{type(exc).__name__}"}


def _number(args: Mapping[str, Any], key: str = "number") -> int | None:
    """An item number as the model sent it: a whole number, or digits in a string."""
    value = args.get(key)
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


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
    if name == "item_progress":
        query = str(args.get("query") or "").strip()
        if not query:
            return {"ok": False, "error": "要说出事项编号或关键词。"}
        return _call_door(ops, "item_progress", query)
    if name == "create_item":
        text = str(args.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "要说出要做什么。"}
        out = _call_door(ops, "create_item", text)
        if out.get("ok"):
            actions.append("把这件事交给了采集 bot")
        return out
    if name == "comment_item":
        number = _number(args)
        text = str(args.get("text") or "").strip()
        if number is None or not text:
            return {"ok": False, "error": "要说出事项编号和评论内容。"}
        out = _call_door(ops, "comment", number, text)
        if out.get("ok"):
            actions.append(f"评论了事项 #{number}")
        return out
    if name == "retry_item":
        number = _number(args)
        if number is None:
            return {"ok": False, "error": "要说出事项编号。"}
        out = _call_door(ops, "retry_item", number)
        if out.get("ok"):
            actions.append(f"重试了事项 #{number}")
        return out
    if name == "close_item":
        number = _number(args)
        status = str(args.get("status") or "").strip()
        reason = str(args.get("reason") or "").strip()
        if number is None:
            return {"ok": False, "error": "要说出事项编号。"}
        if status not in CLOSE_STATUSES:
            return {"ok": False, "error": "只能把事项取消（canceled）或标记完成（done）。"}
        out = _call_door(ops, "close_item", number, status, reason)
        if out.get("ok"):
            actions.append(f"{CLOSE_STATUSES[status]}了事项 #{number}")
        return out
    if name == "set_item_type":
        number = _number(args)
        task_type = str(args.get("task_type") or "").strip()
        if number is None:
            return {"ok": False, "error": "要说出事项编号。"}
        if task_type not in TASK_TYPES:
            return {"ok": False, "error": "事项类型只有 debug、consultation、requirement。"}
        out = _call_door(ops, "set_type", number, {"task_type": task_type})
        if out.get("ok"):
            actions.append(f"把事项 #{number} 的类型改成了 {task_type}")
        return out
    if name == "answer_ask":
        ask_id = str(args.get("ask_id") or "").strip()
        text = str(args.get("text") or "")
        choice = args.get("choice")
        confirmed = args.get("confirmed", False)
        if not ask_id:
            return {"ok": False, "error": "要说出待答项的 id。"}
        if choice is not None and (isinstance(choice, bool) or not isinstance(choice, int)):
            return {"ok": False, "error": "choice 只能是选项编号（数字），没有就留空。"}
        out = _call_door(ops, "answer_ask", ask_id, choice, text, confirmed)
        if out.get("ok"):
            actions.append(f"确认了对外动作 {ask_id}" if confirmed else f"回答了待答项 {ask_id}")
        return out
    if name == "stop_turn":
        turn_id = str(args.get("turn_id") or "").strip()
        if not turn_id:
            return {"ok": False, "error": "要说出回合的 id。"}
        out = _call_door(ops, "stop_turn", turn_id)
        if out.get("ok"):
            actions.append(f"停止了回合 {turn_id}")
        return out
    if name == "gitlab_account":
        action = str(args.get("action") or "").strip()
        host = str(args.get("host") or "").strip()
        token = str(args.get("token") or "")
        root = str(args.get("root") or "").strip()
        if action not in GITLAB_ACCOUNT_ACTIONS:
            return {"ok": False, "error": "GitLab 账号只有 status、verify、save 三种动作。"}
        out = _redact(_call_door(ops, "gitlab_account", action, host, token, root), token)
        if out.get("ok") and action == "save":
            where = str(out.get("host") or host or "").strip()
            folder = str(out.get("repo_root") or root or "").strip()
            deed = "保存了 GitLab 账号" + (f"（{where}）" if where else "")
            if root:
                deed += f"，本地保存位置 {folder}"
            actions.append(deed)
        return out
    if name == "pull_repos":
        out = _call_door(ops, "gitlab_pull_start")
        if out.get("ok"):
            actions.append("开始拉取 GitLab 仓库")
        return out
    if name == "pull_status":
        return _call_door(ops, "gitlab_pull_status")
    return {"ok": False, "error": "没有这个工具。"}


# ---------------------------------------------------------------- the conversation itself

def _messages(text: str, history: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    past = [
        {"role": "assistant" if str(entry.get("role")) == "assistant" else "user", "content": str(entry.get("text") or "")[:HISTORY_CHARS]}
        for entry in history[-HISTORY_MESSAGES:]
        if str(entry.get("text") or "").strip()
    ]
    return [{"role": "system", "content": SYSTEM}, *past, {"role": "user", "content": str(text or "")[:TEXT_CHARS]}]


def run(config: Mapping[str, Any], text: str, history: Sequence[Mapping[str, Any]] | None, ops: Ops) -> tuple[dict[str, Any], int]:
    """One exchange: the owner's words in, the assistant's answer and what it did out.

    Without a history the talk kept under the home is the context, and both lines of this
    exchange are added to it. With one, it is only the context given here and nothing is kept.
    """
    own = history is None
    answer, status = _exchange(config, text, _load_history(config) if own else history, ops)
    if own:
        append(config, "user", text)
        if answer.get("ok"):
            append(config, "assistant", str(answer.get("reply") or ""), answer.get("actions"))
        else:
            append(config, "assistant", str(answer.get("error") or "助手没能答上来。"), err=True)
    return answer, status


def _exchange(config: Mapping[str, Any], text: str, history: Sequence[Mapping[str, Any]], ops: Ops) -> tuple[dict[str, Any], int]:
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
