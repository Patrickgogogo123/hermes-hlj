#!/usr/bin/env python3
"""Read the WeCom window once per task, in memory, with a vision model.

The picture never reaches the task directory. It is captured into a private
temporary directory, read into memory, and that directory is removed before
the next line of code runs. Only the text the model read is kept, as evidence.
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import triage


DEFAULT_APP = "企业微信"
DEFAULT_MODEL = "MiniMax/MiniMax-M4"
_APP_NAME = re.compile(r"^[\w\u4e00-\u9fff .()-]{1,40}$")
_READ_PROMPT = (
    "这是一张企业微信窗口的截图。请逐字读出窗口里可见的消息正文和会话名，"
    "按从上到下的顺序输出纯文本，不要解释，不要补充截图里没有的内容。"
)


class ScreenError(Exception):
    """The window could not be captured or read. The reason is a code."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def _applescript(app: str) -> str:
    if not _APP_NAME.fullmatch(app or ""):
        raise ScreenError("SCREEN_BAD_APP_NAME", "窗口所属应用的名字含有不允许的字符。")
    return (
        'tell application "System Events" to tell process "' + app + '" '
        'to get {position, size} of window 1'
    )


def bounds(app: str = DEFAULT_APP) -> tuple[int, int, int, int]:
    """(x, y, width, height) of the application's front window."""
    try:
        completed = subprocess.run(
            ["osascript", "-e", _applescript(app)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20, check=False,
        )
    except FileNotFoundError:
        raise ScreenError("SCREEN_NO_OSASCRIPT", "这台机器没有 osascript，无法定位窗口。") from None
    except subprocess.TimeoutExpired:
        raise ScreenError("SCREEN_BOUNDS_TIMEOUT", "查询窗口位置超时。") from None
    if completed.returncode != 0:
        raise ScreenError("SCREEN_WINDOW_NOT_FOUND", "找不到该应用的窗口，或没有辅助功能权限。")
    numbers = [int(value) for value in re.findall(r"-?\d+", completed.stdout or "")]
    if len(numbers) < 4 or numbers[2] <= 0 or numbers[3] <= 0:
        raise ScreenError("SCREEN_WINDOW_NOT_FOUND", "窗口位置返回的结果无法解析。")
    return numbers[0], numbers[1], numbers[2], numbers[3]


def capture(app: str = DEFAULT_APP) -> bytes:
    """The window as PNG bytes. The file it is written to is deleted on return."""
    x, y, width, height = bounds(app)
    with tempfile.TemporaryDirectory(prefix=".screen-") as raw_dir:
        os.chmod(raw_dir, 0o700)
        target = Path(raw_dir) / "window.png"
        try:
            completed = subprocess.run(
                ["screencapture", "-x", "-t", "png", "-R", f"{x},{y},{width},{height}", str(target)],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False,
            )
        except FileNotFoundError:
            raise ScreenError("SCREEN_NO_SCREENCAPTURE", "这台机器没有 screencapture。") from None
        except subprocess.TimeoutExpired:
            raise ScreenError("SCREEN_CAPTURE_TIMEOUT", "截屏超时。") from None
        if completed.returncode != 0 or not target.is_file():
            raise ScreenError("SCREEN_CAPTURE_FAILED", "截屏失败，或没有屏幕录制权限。")
        return target.read_bytes()


def read_text(image: bytes, base_url: str, api_key: str, model: str = DEFAULT_MODEL, timeout: int = 120) -> str:
    """The text a vision model reads from the picture."""
    if not image:
        raise ScreenError("SCREEN_EMPTY_IMAGE", "截图为空。")
    url = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
    messages: list[dict[str, Any]] = [{
        "role": "user",
        "content": [
            {"type": "text", "text": _READ_PROMPT},
            {"type": "image_url", "image_url": {"url": url}},
        ],
    }]
    try:
        value = triage._post(
            triage._endpoint(base_url), api_key,
            {"model": model, "messages": messages, "max_tokens": 1500},
            timeout,
        )
    except triage.TriageError as exc:
        raise ScreenError(exc.code, str(exc)) from None
    choices = value.get("choices")
    message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
    text = str((message or {}).get("content") or "").strip()
    if not text:
        raise ScreenError("SCREEN_EMPTY_READ", "模型没有读出任何文字。")
    return text
