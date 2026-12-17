"""The bots of the team: who they are, which model answers for them, what each is for.

A bot's definition ships with the repository. At run time it also has a home
under $HLJ_HOME/hlj-team/bots/<id>/ where its owner may change its name, its
avatar, its model, its provider and its parameters in bot.json, or name another
model in .env, without touching the repository. A bot made on the page is a
folder of its own there with nothing but a bot.json. Nothing here reads a
credential: a bot only names the variable its key is kept in.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent

INTAKE = "m4"
LOCATORS = ("qwen", "ds", "glm")
JUDGE = "glm54"
FIXER = "fixer"
# The kinds of item a team may be handed: something broken, a question about how to use something, and a wish for something new.
TASK_TYPES = ("debug", "consultation", "requirement")

# "provider" is one of the aliases launcher.DEFAULT_TRIAGE_PROVIDERS knows: it
# stands for an endpoint and the name of the variable that holds the key.
# A bot that says "types" takes only those kinds of item; one that says nothing takes them all.
BOTS: tuple[dict[str, Any], ...] = (
    {
        # 名字跟角色走，不跟模型走：采集分发和 MiniMax M4 没有关系，换了模型它还是采集。
        "id": "m4", "name": "采集", "role": "intake", "model": "MiniMax-M4", "provider": "minimax", "params": {},
        "color": "#f8cfa8", "purpose": "收下巡检贴进来的反馈群消息，切成事项派下去",
    },
    {
        "id": "qwen", "name": "Qwen", "role": "locator", "model": "MiniMax-M3.1-Flash", "provider": "minimax",
        # It thinks by default, and a thinking step took 5 to 9 seconds; low effort is the fastest setting it
        # accepts (thinking:{type:disabled} comes back 400), and a measured step took 2.3 seconds.
        "params": {"reasoning_effort": "low"}, "color": "#b3dbf4", "purpose": "独立定位：查日志、查数仓、读代码",
    },
    {
        "id": "ds", "name": "DS", "role": "locator", "model": "deepseek-v4.1-flash-1017", "provider": "dashscope",
        "params": {"enable_thinking": True, "reasoning_effort": "low"}, "color": "#c9b8e8", "purpose": "独立定位：查日志、查数仓、读代码",
    },
    {
        "id": "glm", "name": "GLM", "role": "locator", "model": "glm-5.3-flash", "provider": "zhipu",
        "params": {"enable_thinking": True, "reasoning_effort": "low"}, "color": "#c5dfb5", "purpose": "独立定位：查日志、查数仓、读代码",
    },
    {
        "id": "glm54", "name": "GLM 5.4", "role": "judge", "model": "glm-5.4", "provider": "zhipu",
        # It thinks at high effort before it writes, and what it writes is a verdict and two drafts:
        # with the common budget it spent the whole of it thinking and handed in nothing.
        "params": {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000},
        "color": "#f4c4cf", "purpose": "对照上游的报告裁定，按事项的类型交出结论和两段稿子",
    },
    {
        "id": "fixer", "name": "Fixer", "role": "fixer", "model": "glm-5.4", "provider": "zhipu",
        # It writes code, at length, after thinking it over: the same room as the judge's.
        "params": {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000},
        "color": "#a9dccf", "purpose": "在工作副本里改代码，交出修复", "types": ["debug"],
    },
)

MODEL_NAME = re.compile(r"^[\w.\-:@]{1,120}$")
BOT_ID = re.compile(r"^[a-z][a-z0-9]{0,15}$")
PROVIDER = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
ROLES = ("intake", "locator", "judge", "fixer")
# What a bot made on the page starts from, by the part it plays.
DEFAULTS: dict[str, dict[str, Any]] = {
    "intake": {"params": {}, "purpose": "把读到的事建成事项，派给下游"},
    "locator": {"params": {"reasoning_effort": "low"}, "purpose": "独立定位：查日志、查数仓、读代码"},
    "judge": {"params": {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000}, "purpose": "对照上游的报告裁定，写稿"},
    "fixer": {"params": {"enable_thinking": True, "reasoning_effort": "high", "max_tokens": 16000}, "purpose": "在工作副本里改代码，交出修复"},
}
# The shipped bot whose words a bot made on the page borrows, by the part it plays.
SOUL_OF = {"intake": "m4", "locator": "qwen", "judge": "glm54", "fixer": "fixer"}
COLORS = ("#b3dbf4", "#c9b8e8", "#c5dfb5", "#f8cfa8", "#f4c4cf", "#f3d98a", "#a9dccf", "#d8c4a8")

# The families a model id opens with. A family is read only when what follows it is a separator, a digit or nothing.
FAMILIES: tuple[tuple[str, str], ...] = (
    ("minimax", "MiniMax"), ("deepseek", "DeepSeek"), ("moonshot", "Kimi"), ("doubao", "Doubao"), ("hunyuan", "Hunyuan"),
    ("gemini", "Gemini"), ("claude", "Claude"), ("mistral", "Mistral"), ("qwen", "Qwen"), ("glm", "GLM"), ("kimi", "Kimi"),
    ("gpt", "GPT"), ("llama", "Llama"), ("ernie", "ERNIE"), ("spark", "Spark"), ("yi", "Yi"), ("grok", "Grok"),
)
# A snapshot's date on the end of an id, as in deepseek-v4.1-flash-1017.
_SNAPSHOT = re.compile(r"[-_.:]\d{4,8}$")
# What separates the words of an id. A dot is not one of them: it is the dot in 5.3.
_SEPARATORS = re.compile(r"[-_:]+")
# The dash that stands for that dot, as in claude-opus-5-5: a digit, a dash, and one digit before the next separator or the end.
_VERSION_DOT = re.compile(r"(?<=\d)-(\d)(?=[-_.:]|$)")
# The one letter that opens a version, as the v of v4.1 and the k of k2.9.
_VERSION_LETTER = re.compile(r"^[a-z](?=\d)")


def _word(word: str) -> str:
    """One word of a model's name: an ordinary word is capitalised; a version keeps its digits and dots, and the letter before them is a capital."""
    if any(char.isdigit() for char in word):
        return _VERSION_LETTER.sub(lambda match: match.group(0).upper(), word)
    return word.capitalize()


def family(model: Any) -> str:
    """The family a model id opens with, as it is spelled in FAMILIES: "glm" for "glm-5.3-flash". "" when none is known."""
    low = str(model or "").strip().lower()
    for prefix, _family in FAMILIES:
        if low.startswith(prefix) and (len(low) == len(prefix) or low[len(prefix)] in "-_.:0123456789"):
            return prefix
    return ""


def model_label(model: Any) -> str:
    """What a bot is called when its model was chosen later: the model's family and version, written as a name.

    "glm-5.3-flash" is "GLM 5.3 Flash", "deepseek-v4.1-flash-1017" is "DeepSeek V4.1 Flash" and "claude-opus-5-5" is "Claude Opus 5.5".
    A model whose family is not known here keeps its id as it was written.
    """
    text = str(model or "").strip()
    prefix = family(text)
    if not prefix:
        return text
    known = next(label for start, label in FAMILIES if start == prefix)
    rest = _SNAPSHOT.sub("", text[len(prefix):]).strip("-_.: ")
    return " ".join([known, *(_word(word) for word in _SEPARATORS.split(_VERSION_DOT.sub(r".\1", rest)) if word)])


def soul(bot_id: str) -> str:
    """The bot's soul as it ships."""
    return (HERE / bot_id / "SOUL.md").read_text(encoding="utf-8").strip()


# The words a bot's owner writes for it alone sit under this heading, on top of the level's own words.
OWN_HEADING = "## 你自己的守则"


def own_soul(config: Mapping[str, Any] | None, bot_id: str) -> str:
    """The words this one bot was given in its home folder: "" when its owner wrote none.

    This layer is additive by design: the level's words always speak first.
    """
    try:
        return (Path(config["bots_root"]) / bot_id / "SOUL.md").read_text(encoding="utf-8").strip()
    except (OSError, KeyError, TypeError):
        return ""


def level_soul(config: Mapping[str, Any] | None, bot_id: str) -> str:
    """The level's words: what ships for this bot, or — for one made on the page — for the part it plays."""
    try:
        return soul(bot_id)
    except OSError:
        pass  # not one of the bots that ship: its part's words are read from its own folder
    made = _made(saved_of(config, bot_id), bot_id, dict((config or {}).get("values") or {}))
    return (str(made["soul"]) if made else "")


def soul_of(config: Mapping[str, Any] | None, bot_id: str) -> tuple[str, bool]:
    """The words the bot runs on: the level's, and — when its owner wrote some — its own underneath them.

    Two layers on purpose: every bot of a level shares the level's 定位词, and each bot may add
    rules of its own on top. The second value says whether an own layer exists.
    """
    base, own = level_soul(config, bot_id), own_soul(config, bot_id)
    return (base + "\n\n" + OWN_HEADING + "\n\n" + own, True) if own else (base, False)


def _titled(text: str, name: str) -> str:
    """A soul under the name the bot goes by now: its first line is the only one that says who it is."""
    head, separator, tail = text.partition("\n")
    return f"# {name}{separator}{tail}" if head.startswith("# ") else text


def saved_of(config: dict[str, Any] | None, bot_id: str) -> dict[str, Any]:
    """What the home says about a bot in its bot.json: a dict, or nothing when there is none or it cannot be read."""
    if config is None:
        return {}
    try:
        value = json.loads((Path(config["bots_root"]) / bot_id / "bot.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def made_ids(config: dict[str, Any] | None) -> list[str]:
    """The bots made on this page: a folder shaped like an id, with a bot.json in it, that is not one of the shipped ones."""
    if config is None:
        return []
    shipped = {base["id"] for base in BOTS}
    try:
        folders = sorted(Path(config["bots_root"]).iterdir())
    except OSError:
        return []
    return [folder.name for folder in folders if folder.is_dir() and folder.name not in shipped and BOT_ID.fullmatch(folder.name) and (folder / "bot.json").is_file()]


def _model(settings: Mapping[str, str], bot_id: str, model: str) -> str:
    override = str(settings.get(f"HLJ_BOT_{bot_id.upper()}_MODEL") or "").strip()
    return override if MODEL_NAME.fullmatch(override) else model


def _named(saved: Mapping[str, Any], shipped: str | None, shipped_model: str | None, model: str) -> str:
    """A bot's name: the one its owner gave it; else the one it ships with, for as long as it runs the model it
    ships with; else the name of the model it runs."""
    custom = str(saved.get("name") or "").strip()
    if custom:
        return custom[:80]
    if shipped is not None and model == shipped_model:
        return shipped
    return model_label(model)


def _made(saved: Mapping[str, Any], bot_id: str, settings: Mapping[str, str]) -> dict[str, Any] | None:
    """A bot made on the page, from its bot.json alone. None when the file does not say enough for it to run."""
    role = str(saved.get("role") or "")
    model = str(saved.get("model") or "").strip()
    provider = str(saved.get("provider") or "").strip()
    if role not in ROLES or not MODEL_NAME.fullmatch(model) or not PROVIDER.fullmatch(provider):
        return None
    params = saved.get("params")
    model = _model(settings, bot_id, model)
    name = _named(saved, None, None, model)
    made = {
        "id": bot_id, "name": name, "role": role, "model": model, "provider": provider,
        "params": dict(params) if isinstance(params, dict) else dict(DEFAULTS[role]["params"]),
        "color": str(saved.get("color") or "").strip() or COLORS[sum(ord(char) for char in bot_id) % len(COLORS)],
        "purpose": (str(saved.get("purpose") or "").strip() or DEFAULTS[role]["purpose"])[:200],
        "soul": _titled(soul(SOUL_OF[role]), name),
    }
    # What it takes is said on the flow, by the node it stands on; here only what the owner wrote in its bot.json is kept.
    types = _types(saved.get("types"))
    if types:
        made["types"] = types
    return made


def _types(value: Any) -> list[str]:
    """The kinds of item a bot takes, out of what was written: only the ones there are."""
    if not isinstance(value, (list, tuple)):
        return []
    said = {str(entry).strip() for entry in value}
    return [task_type for task_type in TASK_TYPES if task_type in said]


def definitions(config: dict[str, Any] | None = None, values: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """Every bot that can stand on the flow: what ships with the home's say over it, then the bots made on this page.

    `values` is the merged view of the home's .env and the process environment.
    """
    settings = dict(values or (config or {}).get("values") or {})
    result: list[dict[str, Any]] = []
    for base in BOTS:
        saved = saved_of(config, base["id"])
        bot = dict(base)
        for key in ("name", "avatar"):
            text = str(saved.get(key) or "").strip()
            if text:
                bot[key] = text[:80]
        model = str(saved.get("model") or "").strip()
        provider = str(saved.get("provider") or "").strip()
        if MODEL_NAME.fullmatch(model):
            bot["model"] = model
        if PROVIDER.fullmatch(provider):
            bot["provider"] = provider
        if isinstance(saved.get("params"), dict):
            bot["params"] = dict(saved["params"])
        # The owner may have moved this bot to another part: the bands stay, the bot does not. The entry itself does not move.
        role = str(saved.get("role") or "")
        if role in ("locator", "judge", "fixer"):
            bot["role"] = role
        bot["model"] = _model(settings, bot["id"], str(bot["model"]))
        bot["name"] = _named(saved, base["name"], base["model"], str(bot["model"]))
        bot["soul"] = _titled(soul_of(config, bot["id"])[0], str(bot["name"]))
        result.append(bot)
    for bot_id in made_ids(config):
        bot = _made(saved_of(config, bot_id), bot_id, settings)
        if bot is not None:
            # What its owner wrote over the words of its part is what it goes by, as for any shipped bot.
            bot["soul"] = _titled(soul_of(config, bot_id)[0], str(bot["name"]))
            result.append(bot)
    return result


def by_id(bots: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {bot["id"]: bot for bot in bots}
