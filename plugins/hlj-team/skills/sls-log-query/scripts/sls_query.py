"""Minimal validation and masking helpers for the AgentScope-only wrapper.

This deliberately omits the original local Alibaba Cloud SDK query path.
"""

from __future__ import annotations

import datetime as dt
import json
import re


MAX_LIMIT = 50
MAX_WINDOW_SECONDS = 7 * 24 * 60 * 60

_MASKS = (
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~-]{12,}"), "Bearer ***"),
    (re.compile(r'(?i)("?(?:password|passwd|pwd|secret|token|access[_-]?key|authorization|cookie)"?\s*[:=]\s*"?)([^"\s,;&}]+)'), r"\1***"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "<jwt>"),
    (re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"), lambda m: m.group(0)[:4] + "**********" + m.group(0)[-4:]),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), lambda m: m.group(0)[:3] + "****" + m.group(0)[-4:]),
)


def fail(message: str, code: int = 1) -> None:
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False, indent=2))
    raise SystemExit(code)


def parse_time(value: str) -> int:
    text = value.strip()
    if text.isdigit():
        return int(text)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return int(dt.datetime.fromisoformat(text).timestamp())
    except ValueError:
        fail("时间格式不支持：请使用 Unix 秒或 ISO 时间。", 3)


def mask_text(value: str) -> str:
    masked = value
    for pattern, replacement in _MASKS:
        masked = pattern.sub(replacement, masked)
    return masked
