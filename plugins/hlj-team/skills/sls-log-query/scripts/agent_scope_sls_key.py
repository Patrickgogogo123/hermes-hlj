#!/usr/bin/env python3
"""Manage the local shared key used by AgentScope SLS queries."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import os
import re
import secrets
import stat
import sys
import tempfile
from pathlib import Path


API_KEY_ENV = "AGENT_SCOPE_SLS_API_KEY"
KEY_DIR = Path.home() / ".config" / "hlj-ai-agents"
KEY_FILE = KEY_DIR / "agent-scope-sls-key"
KEY_PATTERN = re.compile(r"[0-9a-f]{64}")


def validate_key(key: str) -> str:
    if not KEY_PATTERN.fullmatch(key):
        raise ValueError("AgentScope 原始密钥必须是 64 位小写十六进制字符串")
    return key


def check_directory() -> None:
    try:
        info = KEY_DIR.lstat()
    except FileNotFoundError as exc:
        raise ValueError(f"密钥目录不存在：{KEY_DIR}") from exc
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError(f"密钥目录必须由当前用户拥有且权限为 700：{KEY_DIR}")


def check_file() -> None:
    try:
        info = KEY_FILE.lstat()
    except FileNotFoundError as exc:
        raise ValueError(f"未找到 AgentScope 密钥文件：{KEY_FILE}") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError(f"密钥文件必须由当前用户拥有且权限为 600：{KEY_FILE}")


def read_key() -> str:
    env_key = os.environ.get(API_KEY_ENV)
    # A blank value is the template's empty line exported into the environment; it names no key.
    if env_key is not None and env_key.strip():
        return validate_key(env_key)
    check_directory()
    check_file()
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        fd = os.open(KEY_FILE, flags)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
                raise ValueError("AgentScope 密钥文件权限不安全")
            raw = source.read(128)
    except OSError as exc:
        raise ValueError(f"无法安全读取 AgentScope 密钥文件：{KEY_FILE}") from exc
    try:
        return validate_key(raw.decode("ascii").removesuffix("\n"))
    except UnicodeDecodeError as exc:
        raise ValueError("AgentScope 密钥文件格式无效") from exc


def save_key(key: str, replace: bool) -> None:
    validate_key(key)
    KEY_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    check_directory()
    if KEY_FILE.exists() or KEY_FILE.is_symlink():
        check_file()
        if not replace:
            raise ValueError(f"密钥文件已存在；轮换时请显式传入 --replace：{KEY_FILE}")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=KEY_DIR, prefix=".agent-scope-sls-key-", delete=False) as output:
            temporary = Path(output.name)
            output.write(key + "\n")
            output.flush()
            os.fsync(output.fileno())
        if replace:
            os.replace(temporary, KEY_FILE)
        else:
            os.link(temporary, KEY_FILE)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate or import the shared AgentScope SLS key on this computer.")
    parser.add_argument("action", choices=["generate", "import"])
    parser.add_argument("--replace", action="store_true", help="明确允许替换本机已有密钥文件")
    args = parser.parse_args()
    try:
        key = secrets.token_hex(32) if args.action == "generate" else getpass.getpass("输入已有共享原始密钥：")
        save_key(key, args.replace)
    except (ValueError, OSError, EOFError) as exc:
        print(f"AgentScope 密钥设置失败：{exc}", file=sys.stderr)
        return 1
    print(f"密钥已保存：{KEY_FILE}")
    print(f"Apollo agent.sls.query.api-key-sha256：{hashlib.sha256(key.encode('ascii')).hexdigest()}")
    if args.action == "generate":
        print("新密钥需由管理员更新 Apollo 摘要后才能使用；其他成员请导入同一把共享密钥")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
