"""The five bots of the team: who they are, which model answers for them, what each is for.

A bot's definition ships with the repository. At run time it also has a home
under $HLJ_HOME/hlj-team/bots/<id>/ where its owner may change its name, its
avatar and its model in bot.json, or name another model in .env, without
touching the repository. Nothing here reads a credential: a bot only names
the variable its key is kept in.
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

# "provider" is one of the aliases launcher.DEFAULT_TRIAGE_PROVIDERS knows: it
# stands for an endpoint and the name of the variable that holds the key.
BOTS: tuple[dict[str, Any], ...] = (
    {
        "id": "m4", "name": "M4", "role": "intake", "model": "MiniMax-M4", "provider": "minimax", "params": {},
        "color": "#f8cfa8", "purpose": "在无影云里扫两个反馈群，切成事项并派出去",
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
        "color": "#f4c4cf", "purpose": "对照三份报告裁定，写稿并推送",
    },
)

MODEL_NAME = re.compile(r"^[\w.\-:@]{1,120}$")
BOT_ID = re.compile(r"^[a-z][a-z0-9]{0,15}$")


def soul(bot_id: str) -> str:
    """The bot's soul as it ships."""
    return (HERE / bot_id / "SOUL.md").read_text(encoding="utf-8").strip()


def definitions(config: dict[str, Any] | None = None, values: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """Every bot as it runs here: what ships, then its home's bot.json, then a model named in the settings.

    `values` is the merged view of the home's .env and the process environment.
    """
    settings = dict(values or (config or {}).get("values") or {})
    result: list[dict[str, Any]] = []
    for base in BOTS:
        bot = dict(base)
        if config is not None:
            try:
                saved = json.loads((Path(config["bots_root"]) / bot["id"] / "bot.json").read_text(encoding="utf-8"))
            except (OSError, ValueError, KeyError, TypeError):
                saved = {}
            if isinstance(saved, dict):
                for key in ("name", "avatar"):
                    text = str(saved.get(key) or "").strip()
                    if text:
                        bot[key] = text[:80]
                model = str(saved.get("model") or "").strip()
                if MODEL_NAME.fullmatch(model):
                    bot["model"] = model
        override = str(settings.get(f"HLJ_BOT_{bot['id'].upper()}_MODEL") or "").strip()
        if MODEL_NAME.fullmatch(override):
            bot["model"] = override
        bot["soul"] = soul(bot["id"])
        result.append(bot)
    return result


def by_id(bots: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {bot["id"]: bot for bot in bots}
