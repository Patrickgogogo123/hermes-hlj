"""The vendors whose models a bot may run: their marks, and the models each one is selling now.

A bot is drawn with the mark of whoever made its model, so that a team whose
five bots run four vendors' models can be told apart at a glance. A model
whose vendor is not known here leaves the bot with its initial.

The presets are what the page offers when a model is chosen: the vendors in
turn, each with the models it sells now and the provider that answers for
them here. They were read off the vendors' own model pages on 2026-12-16 and
will fall behind. A preset only fills in a form: any model id typed in place
of one is sent the same way. Nothing here reads a credential: a vendor names
the variable its key is kept in.
"""

from __future__ import annotations

from typing import Any, Mapping

import botkeys
from botlogos import MARKS
from bots import catalog

LOGO_ROUTE = "/api/logos/"
# What the page says beside the presets, so that nobody takes them for what the vendor sells this minute.
NOTE = "预设读自各家公开的型号页（2026 年 12 月核对）。型号会更新，以服务商自己的页面为准；也可以直接填别的模型 ID。"

# In the order the page offers them. "families" are the openings of the model ids the vendor is known by, as
# catalog.FAMILIES spells them; "provider" is the alias that answers for its models here, and "" when none does.
VENDORS: tuple[dict[str, Any], ...] = (
    {
        "id": "zhipu", "name": "智谱 GLM", "families": ("glm", "chatglm"), "provider": "zhipu", "models": (
            {"model": "glm-5.4", "note": "旗舰：写代码提升明显"},
            {"model": "glm-5.3-flash", "note": "便宜的一档，看得懂图"},
            {"model": "glm-5.3", "note": "写代码、跑智能体"},
        ),
    },
    {
        "id": "qwen", "name": "通义千问 Qwen", "families": ("qwen", "qwq"), "provider": "dashscope", "models": (
            {"model": "qwen4-max", "note": "旗舰：复杂推理、写代码"},
            {"model": "qwen3.7-plus", "note": "性能、速度和成本均衡"},
            {"model": "qwen3.8-flash", "note": "快，而且便宜"},
        ),
    },
    {
        "id": "deepseek", "name": "DeepSeek", "families": ("deepseek",), "provider": "deepseek", "models": (
            {"model": "deepseek-v4-pro", "note": "更强的一档"},
            {"model": "deepseek-flash", "note": "便宜、快；现由 V4.1-Flash-1214 提供"},
        ),
    },
    {
        "id": "minimax", "name": "MiniMax", "families": ("minimax", "abab"), "provider": "minimax", "models": (
            {"model": "MiniMax-M4", "note": "旗舰：一百万上下文，长程写代码"},
            {"model": "MiniMax-M4-Highspeed", "note": "M4 的高速版，输出快两三倍"},
            {"model": "MiniMax-M3.1-Flash", "note": "便宜的一档，思考深度可调"},
        ),
    },
    {
        "id": "moonshot", "name": "Kimi", "families": ("kimi", "moonshot"), "provider": "moonshot", "models": (
            {"model": "kimi-k3.1-pro", "note": "K3 系列现在的主力"},
            {"model": "kimi-k3.1-pro-highspeed", "note": "K3.1 Pro 的快速版"},
            {"model": "kimi-k3", "note": "上一代 K3"},
        ),
    },
    {
        "id": "openai", "name": "OpenAI", "families": ("gpt", "chatgpt"), "provider": "openai", "models": (
            {"model": "gpt-6.3-astra", "note": "旗舰：最难的推理和写代码"},
            {"model": "gpt-6.2-sol", "note": "日常主力：写代码、跑智能体"},
            {"model": "gpt-6.1-terra", "note": "快：看图、操作电脑、写作"},
            {"model": "gpt-6-luna", "note": "最便宜：大批量的小任务"},
        ),
    },
    {
        "id": "anthropic", "name": "Claude", "families": ("claude",), "provider": "anthropic", "models": (
            {"model": "claude-fable-5-2", "note": "旗舰：高难度推理、长程智能体任务"},
            {"model": "claude-opus-5-5", "note": "长时间写代码和知识工作"},
            {"model": "claude-sonnet-5-5", "note": "速度和智能最均衡"},
            {"model": "claude-haiku-5-5", "note": "最快、最便宜：大批量任务"},
        ),
    },
    {
        "id": "google", "name": "Gemini", "families": ("gemini", "gemma"), "provider": "google", "models": (
            {"model": "gemini-4-neon", "note": "旗舰：复杂软件工程、知识工作、科研"},
            {"model": "gemini-4-carbon", "note": "多模态的知识工作、科研推理"},
            {"model": "gemini-3.8-flash", "note": "上一代 Flash：软件工程、智能体"},
            {"model": "gemini-3.5-flash-lite", "note": "最快、最便宜"},
        ),
    },
    {
        "id": "xai", "name": "Grok", "families": ("grok",), "provider": "xai", "models": (
            {"model": "grok-4.20", "note": "最新的一代"},
            {"model": "grok-4.7", "note": "上一代；推理强度可调"},
        ),
    },
    # Marks without presets: their models are not sold through an endpoint this panel knows how to call.
    {"id": "doubao", "name": "豆包 Doubao", "families": ("doubao",), "provider": "", "models": ()},
    {"id": "hunyuan", "name": "混元 Hunyuan", "families": ("hunyuan",), "provider": "", "models": ()},
    {"id": "mistral", "name": "Mistral", "families": ("mistral", "codestral", "magistral", "pixtral"), "provider": "", "models": ()},
    {"id": "spark", "name": "讯飞星火 Spark", "families": ("spark",), "provider": "", "models": ()},
    {"id": "yi", "name": "零一万物 Yi", "families": ("yi",), "provider": "", "models": ()},
)

_BY_FAMILY = {prefix: vendor["id"] for vendor in VENDORS for prefix in vendor["families"]}
# The providers that take a switch to turn a model's thinking on. The others refuse it, and a refused call is
# retried with no parameter at all, which takes the answer's room away with it.
THINKING_SWITCH = ("dashscope", "zhipu")


def vendor_of(model: Any) -> str:
    """The vendor whose mark a bot running this model wears: "" when the model's family is not known here."""
    return _BY_FAMILY.get(catalog.family(model), "")


def vendor_named(provider: str) -> dict[str, Any] | None:
    """The vendor that answers on this provider's endpoint, if one does."""
    return next((vendor for vendor in VENDORS if provider and vendor["provider"] == provider), None)


def tile(vendor: str) -> str:
    """A vendor's mark on a white tile, as a picture of its own. "" when there is no mark for it.

    The tile is the size and shape of the tile a bot's initial is written on, so that either reads as the bot.
    """
    mark = MARKS.get(vendor)
    if not mark:
        return ""
    # A mark drawn in the page's own colour (currentColor) is given one here: a picture has no page to take it from.
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
        '<rect x="1" y="1" width="126" height="126" rx="30" fill="#ffffff" stroke="#000000" stroke-opacity=".1"/>'
        '<g color="#1f1f1f" transform="translate(24.4 24.4) scale(3.3)">' + mark + "</g></svg>"
    )


def params_for(role: str, provider: str) -> dict[str, Any]:
    """The parameters a bot playing this part sends a model on this provider: the part's own, without what the provider refuses."""
    params = dict(catalog.DEFAULTS.get(role, {}).get("params") or {})
    if provider not in THINKING_SWITCH:
        params.pop("enable_thinking", None)
    return params


def presets(config: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """The vendors with models to offer, each with whether it can be called from this home and whether its key is there.

    Whether a key is there is said by the name of its variable only.
    """
    config = config or {}
    providers = config.get("triage_providers") or {}
    values = config.get("values") or {}
    shown: list[dict[str, Any]] = []
    for vendor in VENDORS:
        if not vendor["models"]:
            continue
        provider = providers.get(vendor["provider"])
        known = isinstance(provider, dict)
        key = botkeys.status(values, provider.get("auth_env")) if known else {"key_name": "", "has_key": False}
        shown.append({
            "id": vendor["id"], "name": vendor["name"], "provider": vendor["provider"], "ready": known,
            "key_name": str(key.get("key_name") or ""), "has_key": bool(key.get("has_key")),
            "models": [
                {
                    "model": model["model"], "name": catalog.model_label(model["model"]), "note": model["note"],
                    "params": {role: params_for(role, vendor["provider"]) for role in catalog.ROLES},
                }
                for model in vendor["models"]
            ],
        })
    return shown
