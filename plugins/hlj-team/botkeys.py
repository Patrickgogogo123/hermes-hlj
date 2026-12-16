#!/usr/bin/env python3
"""What the owner types into the page, and where it is kept under the home.

A key travels one way. It comes in the body of one request, it is written to
the home's .env, and nothing here ever hands it back: what a save answers is
the name of the variable and whether it now holds something.

Every file the page writes under the home goes through write_private: replaced
whole by one that was private from the moment it was made.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any, Mapping

import launcher

MAX_VALUE = 512
# The line launcher.load_env reads: an optional "export", a name, "=".
DEFINITION = re.compile(r"^\s*(?:export\s+)?(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=")


def variable(name: Any) -> str:
    """The name a key may be kept under: an upper-case variable that nothing else on this path uses."""
    text = str(name or "").strip()
    if not launcher._AUTH_ENV_NAME.fullmatch(text) or text in launcher.RESERVED_ENV:
        raise ValueError("这个变量名不能用来存密钥。")
    return text


def value_of(value: Any) -> str:
    """A key as it is written: one run of characters, with nothing around it that .env would strip."""
    text = str(value if isinstance(value, str) else "").strip()
    if not text:
        raise ValueError("密钥不能为空。")
    if len(text) > MAX_VALUE:
        raise ValueError(f"密钥太长了（最多 {MAX_VALUE} 个字符）。")
    if any(char.isspace() for char in text) or text[0] in "\"'" or text[-1] in "\"'":
        raise ValueError("密钥里有空格、换行或引号，请检查后重新粘贴。")
    return text


def defines(line: str, name: str) -> bool:
    match = DEFINITION.match(line)
    return match is not None and match.group("name") == name


def status(values: Mapping[str, str], name: str) -> dict[str, Any]:
    """Whether a key is there, and whether the shell's copy of it will outlive the file's: by name only."""
    name = str(name or "")
    return {
        "key_name": name,
        "has_key": bool(name and str(values.get(name) or "").strip()),
        "from_shell": bool(name and name in launcher.SHELL_ENV),
    }


def _lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def write_private(path: Path, text: str) -> None:
    """Replace a file under the home by one that was private from the moment it was made, as the SLS key is written.

    Nothing that reads the file sees it half done: the new one takes the old one's place in a single step.
    """
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=str(path.parent), prefix="." + path.name + ".", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
            os.replace(temporary, path)
        except BaseException:
            with suppress(OSError):
                temporary.unlink()
            raise
    # A file that was already there keeps nothing of a looser mode it may have had.
    with suppress(OSError):
        os.chmod(path, 0o600)


def read_json(path: Path) -> Any:
    """A file written by write_json, or None when there is none or it cannot be read."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path: Path, value: Any) -> None:
    write_private(Path(path), json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def save(home: Path | str, name: Any, value: Any) -> dict[str, Any]:
    """Put a key in the home's .env under its name.

    The first line that defines a name is the one that takes effect, so that
    is the line replaced; a file without one gets a new line at the end. Every
    other line stays as it was.
    """
    name = variable(name)
    value = value_of(value)
    lines = _lines(_env(home))
    replaced = False
    for index, line in enumerate(lines):
        if not replaced and defines(line, name):
            lines[index] = f"{name}={value}"
            replaced = True
    if not replaced:
        lines.append(f"{name}={value}")
    write_private(_env(home), "\n".join(lines) + "\n")
    return {"name": name, "replaced": replaced}


def unset(home: Path | str, name: Any) -> bool:
    """Take a name out of the home's .env. Whether anything was taken says if the file changed."""
    name = variable(name)
    path = _env(home)
    lines = _lines(path)
    kept = [line for line in lines if not defines(line, name)]
    if len(kept) == len(lines):
        return False
    write_private(path, "\n".join(kept) + ("\n" if kept else ""))
    return True


def _env(home: Path | str) -> Path:
    return Path(home).expanduser() / ".env"
