#!/usr/bin/env python3
"""The working copy a bot fixes code in: made from the snapshot without touching it, used only inside, and taken away again."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import botfix  # noqa: E402

BAD_REPO, NO_REPO = "FIX_BAD_REPO", "FIX_NO_REPO"
PATH, BINARY, TOO_BIG, GIT = "FIX_PATH", "FIX_BINARY", "FIX_TOO_BIG", "FIX_GIT"


def git(folder: Any, *args: str) -> str:
    """One git command's output. Anything it says on stderr is a failure of the test, not of the code under it."""
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


def worktrees(repo: Path) -> set[str]:
    """The folders git knows as working copies of a repository."""
    return {line[len("worktree "):] for line in git(repo, "worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")}


class Case(unittest.TestCase):
    """A scratch home with a code snapshot of one repository, laid out like the real one: <root>/snap/<group>/<repo>."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.config = {"data_dir": self.root / "data", "repository_root": self.root / "snap"}
        # No git configuration of this machine, and nothing of its identity, reaches the scratch repository.
        environment = {
            "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(self.root / "home"),
            "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        patcher = mock.patch.dict(os.environ, environment)
        patcher.start()
        self.addCleanup(patcher.stop)

    def snapshot(self) -> Path:
        """One repository with two commits; its HEAD is what a working copy is made from."""
        repo = self.config["repository_root"] / "limao" / "order"
        (repo / "src").mkdir(parents=True)
        (repo / "README.md").write_text("# order\n", encoding="utf-8")
        (repo / "src" / "a.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        git(repo, "init", "-q")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "first")
        (repo / "src" / "b.py").write_text("x = 1\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "second")
        return repo

    def prepared(self, number: int = 7, repo: str = "limao/order") -> str:
        """A working copy for one item, as the string prepare hands out; the snapshot is made first when it is not there yet."""
        if not (self.config["repository_root"] / "limao" / "order").exists():
            self.snapshot()
        return str(botfix.prepare(self.config, number, repo)["work"])

    def failure(self, call: Callable[..., Any], *args: Any) -> botfix.FixError:
        """The FixError a call ends in, checked for an upper-snake code and a sentence the model can act on."""
        with self.assertRaises(botfix.FixError) as caught:
            call(*args)
        error = caught.exception
        self.assertRegex(error.code, r"^FIX_[A-Z_]+$")
        self.assertTrue(error.message.strip())
        return error

    def refusal(self, code: str, call: Callable[..., Any], *args: Any) -> botfix.FixError:
        error = self.failure(call, *args)
        self.assertEqual(error.code, code)
        return error

    def files(self, folder: Path) -> dict[str, bytes]:
        """Every file of a tree by its path, git's own bookkeeping left out."""
        return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file() and ".git" not in path.parts}


class PrepareTests(Case):
    def test_a_working_copy_is_a_detached_checkout_of_head_and_the_snapshot_is_only_read(self) -> None:
        repo = self.snapshot()
        before = self.files(repo)
        result = botfix.prepare(self.config, 7, "limao/order")
        work = botfix.work_dir(self.config, 7)
        self.assertEqual((result["repo"], result["work"]), ("limao/order", str(work)))
        self.assertEqual(result["commit"], git(repo, "rev-parse", "HEAD").strip())
        self.assertEqual(result["branch"], git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip())
        self.assertEqual(git(work, "rev-parse", "HEAD").strip(), result["commit"])
        self.assertEqual(git(work, "branch", "--show-current").strip(), "")  # on no branch: a fix is files, not a commit
        self.assertEqual(self.files(work), before)
        self.assertEqual(botfix.changes(work), [])
        # Git knows the copy belongs to the snapshot; the way back to the snapshot lies beside the copy for clean.
        self.assertEqual(worktrees(repo) - {str(repo)}, {str(work)})
        self.assertEqual(json.loads(Path(str(work) + ".json").read_text(encoding="utf-8")), {"repo": str(repo)})
        # Every folder made for the copy is closed to all but the owner.
        for folder in (work.parent.parent, work.parent, work):
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700, folder)
        # Nothing was written into the snapshot.
        self.assertEqual(self.files(repo), before)
        self.assertEqual(git(repo, "status", "--porcelain"), "")

    def test_what_is_done_in_the_copy_never_reaches_the_snapshot(self) -> None:
        repo = self.snapshot()
        head, branch = git(repo, "rev-parse", "HEAD").strip(), git(repo, "branch", "--show-current").strip()
        work = self.prepared()
        botfix.write(work, "src/a.py", "def add(a, b):\n    return a - b\n")
        botfix.write(work, "src/new.py", "x = 2\n")
        (Path(work) / "src" / "b.py").unlink()
        self.assertEqual([change["path"] for change in botfix.changes(work)], ["src/a.py", "src/b.py", "src/new.py"])
        self.assertEqual((repo / "src" / "a.py").read_text(encoding="utf-8"), "def add(a, b):\n    return a + b\n")
        self.assertEqual((repo / "src" / "b.py").read_text(encoding="utf-8"), "x = 1\n")
        self.assertFalse((repo / "src" / "new.py").exists())
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        self.assertEqual((git(repo, "rev-parse", "HEAD").strip(), git(repo, "branch", "--show-current").strip()), (head, branch))

    def test_preparing_an_item_again_takes_the_old_copy_away_and_starts_from_the_new_head(self) -> None:
        repo = self.snapshot()
        first = botfix.prepare(self.config, 7, " limao/order/")
        botfix.write(first["work"], "src/left.py", "left over\n")
        # The snapshot moves on meanwhile.
        (repo / "src" / "c.py").write_text("c = 3\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "third")
        second = botfix.prepare(self.config, 7, "limao/order")
        self.assertEqual((second["repo"], second["work"]), ("limao/order", first["work"]))
        self.assertEqual(second["commit"], git(repo, "rev-parse", "HEAD").strip())
        self.assertNotEqual(second["commit"], first["commit"])
        self.assertEqual(botfix.changes(second["work"]), [])
        self.assertFalse((Path(second["work"]) / "src" / "left.py").exists())
        self.assertTrue((Path(second["work"]) / "src" / "c.py").is_file())
        # One copy is there, not one behind the other.
        self.assertEqual(worktrees(repo) - {str(repo)}, {second["work"]})
        self.assertEqual(git(repo, "worktree", "list", "--porcelain").count(f"worktree {second['work']}\n"), 1)

    def test_the_copy_is_made_from_a_shallow_clone_as_the_real_snapshots_are(self) -> None:
        repo = self.snapshot()
        shallow = self.config["repository_root"] / "limao" / "shallow"
        git(self.root, "clone", "-q", "--depth", "1", f"file://{repo}", str(shallow))
        self.assertEqual(git(shallow, "rev-parse", "--is-shallow-repository").strip(), "true")
        result = botfix.prepare(self.config, 3, "limao/shallow")
        self.assertEqual(result["commit"], git(shallow, "rev-parse", "HEAD").strip())
        self.assertEqual((botfix.changes(result["work"]), self.files(Path(result["work"]))), ([], self.files(shallow)))
        # A snapshot that is on no branch gives no branch name.
        git(shallow, "checkout", "-q", "--detach")
        self.assertEqual(botfix.prepare(self.config, 3, "limao/shallow")["branch"], "")

    def test_a_repository_that_is_not_a_folder_of_the_snapshot_is_refused_and_nothing_is_made(self) -> None:
        self.snapshot()
        plain = self.config["repository_root"] / "plain"
        plain.mkdir()
        (plain / "x.txt").write_text("x\n", encoding="utf-8")
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (self.config["repository_root"] / "away").symlink_to(elsewhere)
        for repo, codes in (
            ("", BAD_REPO), ("  ", BAD_REPO), (".", BAD_REPO), ("..", BAD_REPO), ("../x", BAD_REPO), ("/etc", (BAD_REPO, NO_REPO)),
            ("nope", NO_REPO), ("limao/nope", NO_REPO), ("a\\b", BAD_REPO), ("C:/x", BAD_REPO), ("limao/../..", BAD_REPO),
            ("plain", BAD_REPO), ("limao/order/.git", BAD_REPO), ("away", BAD_REPO),
        ):
            with self.subTest(repo=repo):
                self.assertIn(self.failure(botfix.prepare, self.config, 1, repo).code, codes)
        self.assertFalse((self.config["data_dir"] / "work").exists())

    def test_with_no_snapshot_at_all_there_is_nothing_to_prepare_from(self) -> None:
        self.assertEqual(self.failure(botfix.prepare, self.config, 1, "limao/order").code, NO_REPO)
        self.assertFalse(self.config["data_dir"].exists())

    def test_what_git_refuses_is_reported_as_git_and_leaves_no_empty_copy_behind(self) -> None:
        empty = self.config["repository_root"] / "limao" / "empty"
        empty.mkdir(parents=True)
        git(empty, "init", "-q")  # a repository without a commit has no HEAD to copy
        error = self.refusal(GIT, botfix.prepare, self.config, 1, "limao/empty")
        self.assertIn("HEAD", error.message)  # git's own words, which name no secret
        self.assertFalse(os.path.lexists(botfix.work_dir(self.config, 1)))


class InsideTests(Case):
    def test_only_a_path_that_lies_in_the_copy_is_handed_out(self) -> None:
        work = self.prepared()
        wanted = Path(work) / "src" / "a.py"
        self.assertEqual(botfix.inside(work, "src/a.py"), wanted)  # the string prepare returned
        self.assertEqual(botfix.inside(Path(work), "./src/a.py"), wanted)  # a Path, with a leading ./
        self.assertEqual(botfix.inside(work, "src\\a.py"), wanted)  # read as the snapshot reader reads it
        for path in (".git/config", "src/.git/config", "../x", "src/../../x", "src/../a.py", "/etc/passwd", "", "  ", ".", None, "a\x00b", "a:b"):
            with self.subTest(path=path):
                self.assertIsNone(botfix.inside(work, path))
        # A copy that is not there has nothing inside.
        self.assertIsNone(botfix.inside(self.root / "nowhere", "src/a.py"))

    def test_a_symlink_is_followed_only_while_it_stays_inside_the_copy(self) -> None:
        work = Path(self.prepared())
        (self.root / "outside.txt").write_text("outside\n", encoding="utf-8")
        (work / "escape").symlink_to(self.root)  # a link to a folder outside the copy
        (work / "alias.py").symlink_to(work / "src" / "a.py")  # a link to a file of the copy
        (work / "bookkeeping").symlink_to(work / ".git")  # a link to git's own bookkeeping
        (work / "loop").symlink_to("loop")  # a link to itself
        self.assertIsNone(botfix.inside(work, "escape"))
        self.assertIsNone(botfix.inside(work, "escape/outside.txt"))
        self.assertIsNone(botfix.inside(work, "bookkeeping/config"))
        self.assertIsNone(botfix.inside(work, "loop"))
        self.assertEqual(botfix.inside(work, "alias.py"), work / "src" / "a.py")
        # read and write go through the same guard.
        self.assertEqual(botfix.read(work, "alias.py")["lines"][0], "def add(a, b):")
        self.refusal(PATH, botfix.read, work, "escape/outside.txt")
        self.refusal(PATH, botfix.write, work, "escape/outside.txt", "changed\n")
        self.assertEqual((self.root / "outside.txt").read_text(encoding="utf-8"), "outside\n")


class ReadTests(Case):
    def test_lines_are_given_from_start_for_count_and_never_more_than_four_hundred(self) -> None:
        work = self.prepared()
        botfix.write(work, "src/many.txt", "".join(f"line {number}\n" for number in range(1, 1001)))
        self.assertEqual(
            botfix.read(work, "./src/many.txt", 2, 3),
            {"path": "src/many.txt", "start": 2, "total": 1000, "lines": ["line 2", "line 3", "line 4"], "truncated": True},
        )
        page = botfix.read(work, "src/many.txt", 1, 100000)
        self.assertEqual((page["start"], len(page["lines"]), page["lines"][-1], page["truncated"]), (1, 400, "line 400", True))
        self.assertEqual(
            botfix.read(work, "src/many.txt", 998, 10),
            {"path": "src/many.txt", "start": 998, "total": 1000, "lines": ["line 998", "line 999", "line 1000"], "truncated": False},
        )
        # The defaults, and numbers that are no numbers: at least one line, from line one at the earliest.
        self.assertEqual(len(botfix.read(work, "src/many.txt")["lines"]), 120)
        self.assertEqual(botfix.read(work, "src/many.txt", 0, 0)["lines"], ["line 1"])
        self.assertEqual(len(botfix.read(work, "src/many.txt", "two", None)["lines"]), 120)
        # Past the end there is nothing left to read.
        self.assertEqual(botfix.read(work, "src/many.txt", 5000), {"path": "src/many.txt", "start": 5000, "total": 1000, "lines": [], "truncated": False})

    def test_what_is_read_is_what_was_written_even_in_chinese_and_with_its_line_ends(self) -> None:
        work = self.prepared()
        text = "def 问候(名字):\n    return f'你好，{名字}'\n"
        self.assertEqual(botfix.write(work, "src/中文/问候.py", text), {"path": "src/中文/问候.py", "bytes": len(text.encode("utf-8"))})
        self.assertEqual((Path(work) / "src" / "中文" / "问候.py").read_bytes(), text.encode("utf-8"))
        page = botfix.read(work, "src/中文/问候.py")
        self.assertEqual((page["path"], page["total"], page["lines"], page["truncated"]), ("src/中文/问候.py", 2, ["def 问候(名字):", "    return f'你好，{名字}'"], False))
        botfix.write(work, "crlf.txt", "a\r\nb\r\n")
        self.assertEqual(botfix.read(work, "crlf.txt")["lines"], ["a", "b"])
        # A file of an older project, written in GBK, can be read. It is not handed on as text though: GitLab would get a
        # re-encoding, not the file. What goes on keeps its bytes as they are.
        (Path(work) / "gbk.txt").write_bytes("姓名\n".encode("gbk"))
        self.assertEqual(botfix.read(work, "gbk.txt")["lines"], ["姓名"])
        found = {change["path"]: change for change in botfix.changes(work)}
        self.assertEqual(found["gbk.txt"], {"path": "gbk.txt", "status": "added", "content": "", "binary": True})
        self.assertEqual({path: found[path]["content"] for path in ("crlf.txt", "src/中文/问候.py")}, {"crlf.txt": "a\r\nb\r\n", "src/中文/问候.py": text})

    def test_what_is_not_text_is_refused_as_binary_and_what_is_too_big_as_too_big(self) -> None:
        work = self.prepared()
        (Path(work) / "blob.bin").write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF")  # a picture's first bytes
        (Path(work) / "nul.txt").write_bytes(b"text\x00with a NUL\n")
        (Path(work) / "big.txt").write_text("x" * (2 * 1024 * 1024 + 1), encoding="utf-8")
        (Path(work) / "edge.txt").write_text("x" * (2 * 1024 * 1024), encoding="utf-8")
        self.refusal(BINARY, botfix.read, work, "blob.bin")
        self.refusal(BINARY, botfix.read, work, "nul.txt")
        self.refusal(TOO_BIG, botfix.read, work, "big.txt")
        self.assertEqual(botfix.read(work, "edge.txt")["total"], 1)  # the cap itself is still allowed

    def test_what_is_not_a_file_of_the_copy_is_refused_as_a_path(self) -> None:
        work = self.prepared()
        for path in ("src/nope.py", "src", ".git", ".git/config", "../README.md", ""):
            with self.subTest(path=path):
                self.refusal(PATH, botfix.read, work, path)
        self.refusal(PATH, botfix.read, self.root / "nowhere", "src/a.py")


class WriteTests(Case):
    def test_one_file_is_made_where_its_parents_are_lacking(self) -> None:
        work = self.prepared()
        self.assertEqual(botfix.write(work, "pkg/deep/mod.py", "x = 1\n"), {"path": "pkg/deep/mod.py", "bytes": 6})
        self.assertEqual((Path(work) / "pkg" / "deep" / "mod.py").read_bytes(), b"x = 1\n")
        self.assertEqual(botfix.write(work, "empty.txt", ""), {"path": "empty.txt", "bytes": 0})  # an empty file is a file
        self.assertEqual(botfix.write(work, "./src\\c.py", "c\n")["path"], "src/c.py")
        # Writing over a file replaces it whole.
        botfix.write(work, "src/a.py", "a longer first text\n")
        self.assertEqual(botfix.write(work, "src/a.py", "short\n"), {"path": "src/a.py", "bytes": 6})
        self.assertEqual(botfix.read(work, "src/a.py")["lines"], ["short"])

    def test_what_is_not_a_path_in_the_copy_or_not_text_is_refused_and_nothing_is_written(self) -> None:
        work = self.prepared()
        botfix.write(work, "blocker", "x\n")
        for path in ("../x", ".git/config", "/etc/passwd", "", "src", "blocker/child.py"):
            with self.subTest(path=path):
                self.refusal(PATH, botfix.write, work, path, "x\n")
        self.refusal(BINARY, botfix.write, work, "x.py", b"bytes")
        self.refusal(BINARY, botfix.write, work, "x.py", "a\x00b")
        self.refusal(TOO_BIG, botfix.write, work, "x.py", "x" * (2 * 1024 * 1024 + 1))
        self.refusal(PATH, botfix.write, self.root / "nowhere", "x.py", "x\n")
        # Nothing of that reached the disk.
        self.assertEqual([change["path"] for change in botfix.changes(work)], ["blocker"])
        self.assertEqual(botfix.read(work, "blocker")["lines"], ["x"])
        self.assertFalse((self.root / "x").exists())
        self.assertFalse((self.root / "nowhere").exists())


class ChangesTests(Case):
    def test_every_file_that_differs_from_head_is_named_with_what_it_now_holds(self) -> None:
        repo = self.snapshot()
        work = self.prepared()
        botfix.write(work, "src/new.py", "print(1)\n")
        botfix.write(work, "src/a.py", "print('changed')\n")
        botfix.write(work, "pkg/deep/mod.py", "x = 1\n")  # a new folder: its files are named, not the folder
        botfix.write(work, "中文 目录/说明.md", "# 中文\n")  # a name with a space and Chinese characters is not escaped
        (Path(work) / "README.md").unlink()
        (Path(work) / "src" / "b.py").rename(Path(work) / "src" / "moved.py")
        found = {change["path"]: change for change in botfix.changes(work)}
        for path, content in (("src/new.py", "print(1)\n"), ("pkg/deep/mod.py", "x = 1\n"), ("中文 目录/说明.md", "# 中文\n"), ("src/moved.py", "x = 1\n")):
            self.assertEqual(found[path], {"path": path, "status": "added", "content": content}, path)
        self.assertEqual(found["src/a.py"], {"path": "src/a.py", "status": "modified", "content": "print('changed')\n"})
        for path in ("README.md", "src/b.py"):
            self.assertEqual(found[path], {"path": path, "status": "deleted", "content": ""}, path)
        self.assertEqual(len(found), 7)
        # The snapshot still has all of it as it was.
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        self.assertTrue((repo / "README.md").is_file())

    def test_what_cannot_be_handed_over_as_text_is_named_not_read_and_the_list_stops_at_two_hundred(self) -> None:
        work = self.prepared()
        (Path(work) / "blob.bin").write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF")
        botfix.write(work, "huge.py", "x = 1\n" * 300000)  # 1.5 MB of text: more than one change may carry
        botfix.write(work, "exact.py", "x" * (1024 * 1024))  # exactly what one change may carry
        (self.root / "outside.py").write_text("outside\n", encoding="utf-8")
        (Path(work) / "link.py").symlink_to(self.root / "outside.py")  # a link that leaves the copy: never followed
        found = {change["path"]: change for change in botfix.changes(work)}
        self.assertEqual(found["blob.bin"], {"path": "blob.bin", "status": "added", "content": "", "binary": True})
        self.assertEqual(found["huge.py"], {"path": "huge.py", "status": "added", "content": "", "oversize": True})
        self.assertEqual(found["link.py"], {"path": "link.py", "status": "added", "content": "", "binary": True})
        self.assertEqual(found["exact.py"], {"path": "exact.py", "status": "added", "content": "x" * (1024 * 1024)})
        for number in range(205):
            botfix.write(work, f"many/{number:03}.txt", "x\n")
        listed = botfix.changes(work)
        self.assertEqual((len(listed), len({change["path"] for change in listed})), (200, 200))

    def test_a_folder_that_is_no_working_copy_has_no_changes_to_list(self) -> None:
        plain = self.root / "plain"
        plain.mkdir()
        self.refusal(PATH, botfix.changes, self.root / "nowhere")
        self.refusal(GIT, botfix.changes, plain)


class CleanTests(Case):
    def test_the_copy_is_taken_away_and_git_no_longer_lists_it(self) -> None:
        repo = self.snapshot()
        head = git(repo, "rev-parse", "HEAD").strip()
        work = self.prepared()
        botfix.write(work, "src/new.py", "x\n")  # work not handed in does not keep the copy alive
        self.assertIn(work, worktrees(repo))
        self.assertTrue(botfix.clean(self.config, 7))
        self.assertFalse(os.path.lexists(work))
        self.assertFalse(os.path.lexists(work + ".json"))
        self.assertNotIn(work, worktrees(repo))
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        self.assertEqual(git(repo, "rev-parse", "HEAD").strip(), head)
        # The folder above it stays, and a new copy can be made in the same place.
        self.assertTrue((self.config["data_dir"] / "work" / "fix").is_dir())
        self.assertEqual(self.prepared(), work)
        self.assertIn(work, worktrees(repo))

    def test_clean_says_nothing_was_there_when_nothing_was(self) -> None:
        self.snapshot()
        self.assertFalse(botfix.clean(self.config, 7))  # never prepared
        self.assertFalse(botfix.clean({"data_dir": self.root / "elsewhere"}, 7))  # no data directory at all
        work = self.prepared()
        self.assertTrue(botfix.clean(self.config, 7))
        self.assertFalse(botfix.clean(self.config, 7))  # already taken away

    def test_taking_one_copy_away_leaves_its_neighbours_alone(self) -> None:
        repo = self.snapshot()
        one, two = self.prepared(1), self.prepared(2)
        botfix.write(two, "src/kept.py", "kept\n")
        self.assertTrue(botfix.clean(self.config, 1))
        self.assertFalse(os.path.lexists(one))
        self.assertEqual([change["path"] for change in botfix.changes(two)], ["src/kept.py"])
        self.assertEqual(worktrees(repo) - {str(repo)}, {two})

    def test_a_copy_deleted_by_hand_is_forgotten_by_git(self) -> None:
        repo = self.snapshot()
        work = self.prepared(7)
        shutil.rmtree(work)  # the folder is gone; git still lists it
        self.assertIn(work, worktrees(repo))
        self.assertTrue(botfix.clean(self.config, 7))
        self.assertNotIn(work, worktrees(repo))
        self.assertFalse(os.path.lexists(work + ".json"))
        # With the note gone too, clean finds nothing to take away; the next prepare still gets a clean copy there.
        work = self.prepared(8)
        shutil.rmtree(work)
        Path(work + ".json").unlink()
        self.assertFalse(botfix.clean(self.config, 8))
        self.assertEqual(self.prepared(8), work)
        self.assertEqual(worktrees(repo) - {str(repo)}, {work})
        self.assertEqual(git(repo, "worktree", "list", "--porcelain").count(f"worktree {work}\n"), 1)

    def test_what_lies_outside_the_fix_folder_is_never_deleted(self) -> None:
        fix = self.config["data_dir"] / "work" / "fix"
        fix.mkdir(parents=True)
        precious = self.root / "precious"
        precious.mkdir()
        (precious / "keep.txt").write_text("keep\n", encoding="utf-8")
        (fix / "7").symlink_to(precious)  # something that looks like a copy but leads elsewhere
        self.assertFalse(botfix.clean(self.config, 7))
        self.assertEqual((precious / "keep.txt").read_text(encoding="utf-8"), "keep\n")
        self.assertTrue((fix / "7").is_symlink())


if __name__ == "__main__":
    unittest.main()
