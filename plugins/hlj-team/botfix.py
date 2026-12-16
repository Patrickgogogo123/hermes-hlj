#!/usr/bin/env python3
"""The working copy a bot fixes code in: made from the code snapshot, read and written only inside, taken away again.

The team's code snapshot (repository_root/<group>/<repo>, shallow clones) is read-only and shared by every bot, so a bot that owes
a fix never edits it. For one item, prepare makes a separate working copy of one repository with `git worktree add --detach`; the
bot reads and writes there through the guards of this module; changes lists what differs from HEAD, to be sent on to GitLab; clean
takes the copy away. Every refusal is a FixError: a code for the caller, a short Chinese sentence for the model, never a secret.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path
from typing import Any, Mapping

GIT_TIMEOUT = 60
# A file a bot reads or writes whole. Code is far smaller; the cap keeps a data file out of a message.
MAX_FILE_BYTES = 2 * 1024 * 1024
# What one change carries to be sent on: a bigger file is named, not read.
MAX_CHANGE_BYTES = 1024 * 1024
MAX_CHANGES = 200
MAX_LINES = 400


class FixError(Exception):
    """Why a step of a fix could not be done: `code` is an upper-snake word the caller branches on, `message` a sentence for the model."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _git(where: Any, *args: str) -> str:
    """One git command's stdout, or a FixError with git's last words: they name no secret, so the model may see them."""
    try:
        done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise FixError("FIX_GIT", f"git {args[0]} 超过 {GIT_TIMEOUT} 秒没有返回。") from None
    except OSError as exc:
        raise FixError("FIX_GIT", f"git 没能启动：{type(exc).__name__}。") from None
    if done.returncode != 0:
        raise FixError("FIX_GIT", f"git {args[0]} 失败：{(done.stderr or '').strip()[:200]}")
    return done.stdout or ""


def _int(value: Any, default: int) -> int:
    """A number a model sent, or the default for words. Never below one: lines start at one."""
    with suppress(TypeError, ValueError):
        return max(1, int(value))
    return default


def _shown(relative: Any) -> str:
    """A path the way results carry it: as the caller gave it, with forward slashes and no leading ./ (pathlib drops both)."""
    text = str(relative or "").strip().replace("\\", "/")
    return Path(text).as_posix() if text else ""


def _private(folder: Path) -> None:
    """A folder and the parents it lacks, each closed to all but the owner. Not mkdir -p: it leaves the parents open."""
    if not folder.parent.is_dir():
        _private(folder.parent)
    with suppress(FileExistsError):
        folder.mkdir(mode=0o700)


def _text(data: bytes, legacy: bool = False) -> str | None:
    """File bytes as text, or None when they are not text: a NUL byte, or bytes no encoding tried makes sense of.

    Reading may fall back to the GBK of older Chinese projects (legacy). A change to be sent on may not: GitLab must
    get the file's own bytes, not another encoding's idea of them.
    """
    for encoding in ("utf-8", "gbk") if legacy else ("utf-8",):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        return None if "\x00" in text else text
    return None


def _load(path: Path) -> tuple[str | None, bool]:
    """A file as the text of one change, and whether it is too big to be one. (None, False) is a file that is not text."""
    try:
        return (None, True) if path.stat().st_size > MAX_CHANGE_BYTES else (_text(path.read_bytes()), False)
    except OSError:
        return None, False


def _at(work: Any, relative: Any) -> Path:
    """inside() for a model: a copy that is not there is named as such, a path it cannot use as such."""
    path = inside(work, relative)
    if path is None:
        raise FixError("FIX_PATH", "工作副本不存在。" if not Path(work).is_dir() else "只能用工作副本里的相对路径。")
    return path


def work_dir(config: Mapping[str, Any], number: int) -> Path:
    """Where the working copy of one item lives: data_dir/work/fix/<item>. Nothing is made here; prepare does that."""
    return Path(str(config["data_dir"])) / "work" / "fix" / str(int(number))


def inside(work: Path, relative: Any) -> Path | None:
    """A path inside the working copy, resolved; None for anything else. `work` may also be the string prepare returned.

    The guard of the snapshot reader (bottools._inside) and one rule more: an empty, absolute or climbing path is no location, and a
    symlink is followed to where it really points, so one that leaves the copy is refused. And .git, git's own bookkeeping, is never a
    file to hand out, by whichever link it is reached.
    """
    text = str(relative or "").strip().replace("\\", "/")
    candidate = Path(text)
    if not text or text.startswith("/") or ":" in text or "\x00" in text or candidate.is_absolute() or ".." in candidate.parts or ".git" in candidate.parts:
        return None
    root = Path(work)
    try:
        resolved = (root / candidate).resolve()
        named = resolved.relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):  # up to Python 3.12 a link that points at itself makes resolve give up
        return None
    if not root.is_dir() or not named.parts or ".git" in named.parts:
        return None  # a copy that is not there has nothing inside; the copy itself is not a file in it
    try:
        os.stat(resolved)
    except FileNotFoundError:
        pass  # not there yet: a write makes it
    except OSError:
        # From Python 3.13 resolve hands back a link that goes round as it is; stat still cannot reach what it names.
        return None
    return resolved


def read(work: Path, relative: Any, start: int = 1, count: int = 120) -> dict:
    """A slice of one text file of the working copy, the way the snapshot reader shows code: lines without their ends."""
    path = _at(work, relative)
    try:
        if not path.is_file():
            raise FixError("FIX_PATH", "工作副本里没有这个文件。")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise FixError("FIX_TOO_BIG", "文件超过 2 MiB，读不了。")
        text = _text(path.read_bytes(), legacy=True)
    except OSError as exc:
        raise FixError("FIX_PATH", f"文件读不出来：{type(exc).__name__}。") from None
    if text is None:
        raise FixError("FIX_BINARY", "这个文件不是文本，读不了。")
    lines = text.splitlines()
    start, count = max(1, _int(start, 1)), min(_int(count, 120), MAX_LINES)
    chosen = lines[start - 1:start - 1 + count]
    # Truncated says there is a next page; lines before `start` were skipped on purpose.
    return {"path": _shown(relative), "start": start, "total": len(lines), "lines": chosen, "truncated": start - 1 + len(chosen) < len(lines)}


def write(work: Path, relative: Any, content: str) -> dict:
    """Create or replace one text file of the working copy, parents included. An empty file is a file; bytes and a NUL are not text."""
    path = _at(work, relative)
    if not isinstance(content, str) or "\x00" in content:
        raise FixError("FIX_BINARY", "写入的内容必须是文本，里面不能有 NUL 字节。")
    data = content.encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise FixError("FIX_TOO_BIG", "写入的内容超过 2 MiB。")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)  # the bytes as given: line ends stay, so git gives back exactly what was written
    except OSError as exc:
        raise FixError("FIX_PATH", f"文件写不进去：{type(exc).__name__}。") from None
    return {"path": _shown(relative), "bytes": len(data)}


def changes(work: Path) -> list[dict]:
    """What differs from HEAD in the working copy, new files included: what is sent on to GitLab.

    Each entry names a file and says added, modified or deleted, with the file's new text; a deleted file has none. Every path goes
    through the guard of a read, so a link that leaves the copy is never followed. What cannot be had as text is still named, with
    binary or oversize set, so the caller can refuse instead of sending half a change.
    """
    work = Path(work)
    if not work.is_dir():
        raise FixError("FIX_PATH", "工作副本不存在。")
    # -z gives names verbatim (a Chinese or spaced name is not escaped); -uall names each file of a new folder, not the folder.
    records = _git(work, "status", "--porcelain", "-z", "--untracked-files=all").split("\0")
    result: list[dict[str, Any]] = []
    position = 0
    while position < len(records) and len(result) < MAX_CHANGES:
        record = records[position]
        position += 1
        if len(record) < 4:
            continue
        staged, status, name = record[0], record[1], record[3:]
        if "R" in record[:2] or "C" in record[:2]:
            position += 1  # a rename or copy says the name it came from next
        if status == "D" and staged in "AC":
            continue  # new, and gone again before HEAD ever had it: nothing differs
        # Two letters: what was staged, and what was done to it since. What HEAD never had is added.
        item: dict[str, Any] = {"path": _shown(name), "status": "deleted" if status == "D" else "added" if staged in "?A" else "modified", "content": ""}
        path = inside(work, name)
        if item["status"] != "deleted":
            text, oversize = _load(path) if path is not None and path.is_file() else (None, False)
            if oversize:
                item["oversize"] = True  # named, not read: too big to go as one change
            elif text is None:
                item["binary"] = True  # not text, or a link that leaves the copy: the caller refuses it
            else:
                item["content"] = text
        result.append(item)
    return result


def _source(config: Mapping[str, Any], repo: str) -> tuple[Path, str]:
    """The folder of one repository under the code snapshot, and its name as a path under the snapshot's root."""
    text = str(repo or "").strip()
    name = Path(text.strip("/"))
    if "\\" in text or ":" in text or "\x00" in text or not name.parts or ".." in name.parts or name.is_absolute():
        raise FixError("FIX_BAD_REPO", "仓库要写成代码快照下的相对路径，例如 limao/order。")
    root = Path(str(config.get("repository_root") or "")).expanduser()
    if not root.is_dir():
        raise FixError("FIX_NO_REPO", "这台机器上没有代码快照。")
    try:
        source = (root / name).resolve()  # resolved on both sides: a link that leads out of the snapshot is no repository of it
        source.relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):
        raise FixError("FIX_BAD_REPO", "仓库要写成代码快照下的相对路径，例如 limao/order。") from None
    if not source.is_dir():
        raise FixError("FIX_NO_REPO", f"代码快照里没有这个仓库：{name.as_posix()}。")
    try:
        is_tree = _git(source, "rev-parse", "--is-inside-work-tree").strip() == "true"  # false for a bare repository
    except FixError:
        is_tree = False
    if not is_tree:
        raise FixError("FIX_BAD_REPO", "这个目录不是 git 仓库，开不出工作副本。")
    return source, name.as_posix()


def prepare(config: Mapping[str, Any], number: int, repo: str) -> dict:
    """A fresh working copy of one snapshot repository for one item: at the snapshot's HEAD, on no branch.

    The snapshot is only read. The copy is a git worktree of it under data_dir; nothing is written under repository_root.
    A copy left from an earlier turn is taken away first, so a bot starts from HEAD alone.
    """
    source, name = _source(config, repo)
    work = work_dir(config, number)
    clean(config, number)
    # A copy deleted by hand stays registered in the snapshot, and git refuses to make one there again until that is pruned.
    _git(source, "worktree", "prune")
    try:
        _private(work)
        _git(source, "worktree", "add", "--detach", str(work), "HEAD")
    except (FixError, OSError) as exc:
        with suppress(OSError):
            work.rmdir()  # only an empty folder goes: the one made here and never filled
        if isinstance(exc, FixError):
            raise
        raise FixError("FIX_PATH", f"工作目录建不出来：{type(exc).__name__}。") from None
    commit = _git(work, "rev-parse", "HEAD").strip()
    branch = _git(source, "rev-parse", "--abbrev-ref", "HEAD").strip()
    # The way back to the repository is kept beside the copy: clean needs it to take the copy away properly.
    with suppress(OSError):
        work.with_name(work.name + ".json").write_text(json.dumps({"repo": str(source)}) + "\n", encoding="utf-8")
    return {"repo": name, "work": str(work), "commit": commit, "branch": "" if branch == "HEAD" else branch}


def _owner(note: Path) -> Path | None:
    """The snapshot repository a copy was made from, as prepare wrote it down beside the copy; None when that is gone."""
    with suppress(OSError, ValueError, AttributeError):
        source = Path(str(json.loads(note.read_text(encoding="utf-8")).get("repo") or ""))
        if source.is_dir():
            return source
    return None


def clean(config: Mapping[str, Any], number: int) -> bool:
    """Take a working copy away, with the record git keeps of it in its repository. False when there was none.

    Nothing here raises: a copy may be half gone, its note lost, its repository moved, and each part is done when it can be.
    The folder is deleted by hand only when it is still there, and only under data_dir/work/fix.
    """
    work, removed = work_dir(config, number), False
    note = work.with_name(work.name + ".json")
    source = _owner(note)
    for args in (("worktree", "remove", "--force", str(work)), ("worktree", "prune")) if source is not None else ():
        with suppress(FixError):
            _git(source, *args)
            removed = removed or args[1] == "remove"
    try:
        under = (Path(str(config["data_dir"])) / "work" / "fix").resolve() in work.resolve().parents
    except (OSError, RuntimeError):
        under = False  # not under its own folder: whatever is there is not ours to delete
    if under and os.path.lexists(work):
        with suppress(OSError):
            work.unlink() if work.is_symlink() else shutil.rmtree(work)
            removed = True
    with suppress(OSError):
        note.unlink()
        removed = True
    return removed
