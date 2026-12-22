#!/usr/bin/env python3
"""One bot's model: an OpenAI-compatible chat completion, with tools.

A bot names the provider it answers on and the variable its key is kept in;
this module turns that into one call. The key is read by name, used for the
call, and never written into a journal row, a log line or an error: what
comes back from a refusal is a code that means the same across providers.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping, Sequence

import triage

# A thinking model spends its budget on reasoning before it writes a word of
# the answer; too small a budget reads as "the model said nothing" instead of
# "the model ran out of room".
ANSWER_TOKENS = 4000
# 回答被思考占满、一个字没说时，再问一次给的余地——裁定和出口出厂就带着这么多。
ROOMIER_TOKENS = 16000
MAX_TOOL_CALLS = 6
MAX_TOOL_RESULT = 24000


class ModelError(Exception):
    """One model could not answer. The reason is a code, never a provider body."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def endpoint(config: Mapping[str, Any], bot: Mapping[str, Any]) -> tuple[str, str]:
    """The address and the key this bot answers with, read by name from the configuration."""
    providers = config.get("triage_providers") or {}
    provider = providers.get(str(bot.get("provider") or ""))
    if not isinstance(provider, dict):
        raise ModelError("MODEL_NOT_CONFIGURED", f"{bot.get('name') or bot.get('id')} 没有配置模型服务商。")
    name = str(provider.get("auth_env") or "").strip()
    key = str((config.get("values") or {}).get(name) or "").strip() if name else ""
    if not key:
        # Only the name of the variable is ever said, never what is in it.
        raise ModelError("MODEL_NO_CREDENTIAL", f"{name or '这个模型'} 的密钥没有配置。")
    return str(provider.get("base_url") or ""), key


def _post(url: str, key: str, payload: dict[str, Any], timeout: int,
          on_delta: Callable[[str, str], None] | None = None) -> dict[str, Any]:
    try:
        # Asked whole, the call is made exactly as it always was.
        if on_delta is None:
            return triage._post(url, key, payload, timeout)
        return triage._post(url, key, payload, timeout, on_delta)
    except triage.TriageError as exc:
        raise ModelError(exc.code, str(exc)) from None


def _payload(model: str, messages: Sequence[Mapping[str, Any]], tools: Sequence[Mapping[str, Any]] | None,
             params: Mapping[str, Any] | None, force: str | None = None, budget: str = "max_tokens") -> dict[str, Any]:
    # A model's room to answer is asked for under one of two names; a provider that refuses the first takes the second.
    params = dict(params) if params else {}
    if budget != "max_tokens" and "max_tokens" in params:
        params[budget] = params.pop("max_tokens")
    payload: dict[str, Any] = {"model": model, "messages": list(messages), budget: ANSWER_TOKENS}
    if tools:
        payload["tools"] = list(tools)
        # A turn that has run out of budget must hand its work in: the tool is named, so the
        # answer is a call to it and not another page of prose.
        payload["tool_choice"] = {"type": "function", "function": {"name": force}} if force else "auto"
    if params:
        payload.update(params)
    return payload


def complete(config: Mapping[str, Any], bot: Mapping[str, Any], messages: Sequence[Mapping[str, Any]],
             tools: Sequence[Mapping[str, Any]] | None = None, timeout: int = 120,
             force: str | None = None, on_delta: Callable[[str, str], None] | None = None) -> dict[str, Any]:
    """One completion, as the assistant message the gateway sent.

    What a gateway adds for its own use (a reasoning trace, a refusal) is left
    out of the message: it is not part of the conversation and some gateways
    refuse it back. With `on_delta` the answer is asked for as it forms, and
    each piece is handed over as it arrives — "think" for the model's
    reasoning, "say" for its answer — while what comes back is the same message.
    """
    base_url, key = endpoint(config, bot)
    try:
        url = triage._endpoint(base_url)
    except triage.TriageError as exc:
        raise ModelError(exc.code, str(exc)) from None
    model = str(bot.get("model") or "").strip()
    if not model:
        raise ModelError("MODEL_NOT_CONFIGURED", "这个 bot 没有指定模型。")
    params = bot.get("params") or {}

    def ask(kept_params: Mapping[str, Any] | None, kept_force: str | None,
            budget: str = "max_tokens") -> dict[str, Any]:
        body = _payload(model, messages, tools, kept_params, kept_force, budget)
        if on_delta is not None:
            body["stream"] = True
        return _post(url, key, body, timeout, on_delta)

    try:
        value = ask(params, force)
    except ModelError as exc:
        if exc.code != "HTTP_400":
            raise
        # A gateway that does not know a thinking parameter, or a named tool, answers 400. What
        # the model says matters more than either, so each is dropped in turn rather than losing
        # the bot for the whole turn.
        tries = [(None, force)] if params else []
        tries += [(params, None)] if force else []
        tries += [(None, None)] if params and force else []
        for kept_params, kept_force in tries:
            try:
                value = ask(kept_params, kept_force)
                break
            except ModelError as retry_exc:
                if retry_exc.code != "HTTP_400":
                    raise
        else:
            # Nothing the model has to say was the trouble: the newest reasoning models count the room to answer
            # under another name, and refuse the one everyone else takes.
            try:
                value = ask(params, force, "max_completion_tokens")
            except ModelError as retry_exc:
                if retry_exc.code != "HTTP_400":
                    raise
                raise exc from None
    if _said_nothing(value) and _room(params) < ROOMIER_TOKENS:
        # The newest reasoning models count their thinking inside the room to answer, and on a long matter spend all
        # of it there: finished "length", not a word said (seen with the intake on glm-5.4, where a hand-over of a
        # conversation read in full came to nothing). Asked again with more room it answers — up to what the judge and
        # the outlets are shipped with. A gateway that will not give that much room keeps the first answer; anything
        # else that goes wrong is the model's own trouble and is said as such.
        try:
            value = ask({**params, "max_tokens": ROOMIER_TOKENS}, force)
        except ModelError as exc:
            if exc.code != "HTTP_400":
                raise
    message = _message(value)
    if message is None:
        raise ModelError("MODEL_BAD_RESPONSE", "模型没有返回消息。")
    answer: dict[str, Any] = {"role": "assistant", "content": _words(message.get("content"))}
    calls = message.get("tool_calls")
    if isinstance(calls, list):
        parsed: list[dict[str, Any]] = []
        for call in calls[:MAX_TOOL_CALLS]:
            function = call.get("function") if isinstance(call, dict) else None
            name = str((function or {}).get("name") or "").strip()
            if not name:
                continue
            parsed.append({
                "id": str(call.get("id") or f"call_{len(parsed)}"),
                "type": "function",
                "function": {"name": name, "arguments": str((function or {}).get("arguments") or "{}")},
            })
        if parsed:
            answer["tool_calls"] = parsed
    return answer


def _message(value: Mapping[str, Any]) -> dict[str, Any] | None:
    """The assistant message in what the gateway sent, or None where it sent none."""
    choices = value.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice, dict) else None
    return dict(message) if isinstance(message, dict) else None


def _words(content: Any) -> str:
    """What the message says, as one string: some gateways answer in parts, and only the words are kept."""
    if isinstance(content, list):
        return "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return content if isinstance(content, str) else ""


def _said_nothing(value: Mapping[str, Any]) -> bool:
    """Whether the model came back with neither a word nor a call: it spent its whole room to answer on thinking."""
    message = _message(value)
    if message is None:
        return False
    return not _words(message.get("content")).strip() and not message.get("tool_calls")


def _room(params: Mapping[str, Any] | None) -> int:
    """The room to answer that the bot's parameters ask for; the module's own where they ask for none."""
    try:
        return int((params or {}).get("max_tokens") or ANSWER_TOKENS)
    except (TypeError, ValueError):
        return ANSWER_TOKENS


def arguments(call: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments of a tool call, whatever the gateway's quoting was."""
    raw = (call.get("function") or {}).get("arguments")
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def tool_message(call: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, Any]:
    """The answer to one tool call, in the shape every OpenAI-compatible gateway accepts."""
    return {
        "role": "tool",
        "tool_call_id": str(call.get("id") or ""),
        "content": json.dumps(result, ensure_ascii=False)[:MAX_TOOL_RESULT],
    }
