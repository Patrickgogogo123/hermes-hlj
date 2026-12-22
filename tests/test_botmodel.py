#!/usr/bin/env python3
"""One bot's model: what comes back from the gateway, and what is asked again where the model says nothing.

Nothing here reaches a gateway: botmodel._post is replaced.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botmodel  # noqa: E402

CONFIG = {"triage_providers": {"zhipu": {"base_url": "https://gateway.invalid/v4", "auth_env": "ZHIPU_API_KEY"}},
          "values": {"ZHIPU_API_KEY": "a-key-for-the-test"}}
INTAKE = {"id": "m4", "name": "采集", "provider": "zhipu", "model": "glm-5.4", "params": {}}


def said(text: str, finish: str = "stop") -> dict[str, Any]:
    return {"choices": [{"finish_reason": finish, "message": {"role": "assistant", "content": text}}]}


def calling(name: str) -> dict[str, Any]:
    return {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": name, "arguments": "{\"title\": \"尾款\"}"}}]}}]}


class CompleteTest(unittest.TestCase):
    def complete(self, replies: list[Any], bot: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """One completion with the gateway's answers given in order; what was asked each time is handed back with the answer."""
        asked: list[dict[str, Any]] = []

        def post(url: str, key: str, payload: dict[str, Any], timeout: int, on_delta: Any = None) -> dict[str, Any]:
            asked.append({"payload": payload, "timeout": timeout})
            reply = replies[len(asked) - 1]
            if isinstance(reply, Exception):
                raise reply
            return reply

        with mock.patch.object(botmodel, "_post", post):
            answer = botmodel.complete(CONFIG, bot or INTAKE, [{"role": "user", "content": "群：门店新系统-反馈群"}], timeout=300)
        return answer, asked

    def test_what_the_model_says_comes_back_as_its_message(self) -> None:
        answer, asked = self.complete([said("这一轮没有新建事项。")])
        self.assertEqual(answer, {"role": "assistant", "content": "这一轮没有新建事项。"})
        self.assertEqual((len(asked), asked[0]["payload"]["max_tokens"], asked[0]["timeout"]), (1, botmodel.ANSWER_TOKENS, 300))

    def test_thinking_that_took_the_whole_room_is_asked_again_with_more_room(self) -> None:
        # Seen with the intake on glm-5.4: finished "length" with 3999 tokens of thinking and not a word of answer.
        answer, asked = self.complete([said("", "length"), calling("make_item")])
        self.assertEqual((asked[0]["payload"]["max_tokens"], asked[1]["payload"]["max_tokens"]), (botmodel.ANSWER_TOKENS, botmodel.ROOMIER_TOKENS))
        self.assertEqual(answer["tool_calls"][0]["function"]["name"], "make_item")
        # A streamed answer carries no finish reason: having said nothing is enough.
        self.assertTrue(botmodel._said_nothing(said("")))
        self.assertFalse(botmodel._said_nothing(said("好了")))

    def test_more_room_is_not_asked_for_where_the_owner_gave_room_or_the_model_spoke(self) -> None:
        answer, asked = self.complete([said("", "length")], {**INTAKE, "params": {"max_tokens": 16000}})
        self.assertEqual((answer["content"], len(asked)), ("", 1))
        answer, asked = self.complete([said("这一轮没有新建事项。")])
        self.assertEqual(len(asked), 1)
        # A call is something said: the tool is run, and the model speaks after it.
        answer, asked = self.complete([calling("run_command")])
        self.assertEqual((len(asked), answer["tool_calls"][0]["function"]["name"]), (1, "run_command"))

    def test_a_gateway_that_will_not_give_more_room_keeps_the_first_answer(self) -> None:
        answer, asked = self.complete([said("", "length"), botmodel.ModelError("HTTP_400")])
        self.assertEqual((answer, len(asked)), ({"role": "assistant", "content": ""}, 2))
        # Anything else that goes wrong on the second asking is the model's own trouble, said as such.
        with self.assertRaises(botmodel.ModelError):
            self.complete([said("", "length"), botmodel.ModelError("MODEL_RATE_LIMITED")])


if __name__ == "__main__":
    unittest.main()
