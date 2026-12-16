#!/usr/bin/env python3
"""Fill in what the repository cannot carry, by asking for it in the terminal.

`git clone` brings the code and nothing else: the bots' models and keys, the SLS query key,
the warehouse account and the code snapshot directory all live in $HLJ_HOME/.env on each
machine. This asks for what is missing, one thing at a time, writes it into that file (600;
a value is never printed), and with --verify runs the deployment check afterwards.

What is already set is left alone unless --force is given. Answering nothing skips an item
and writes nothing for it. Without a terminal it only lists what is missing.

A default can come from another home's .env (--from-home) or from answers saved by an earlier
run (--defaults, written by --save-defaults): Enter takes it, and a saved secret is never shown.

The code the bots read is fetched too: everything a GitLab token can list, otherwise the
addresses another directory already has checked out (--repos-from). Clones are shallow, and a
repository with local changes is reported, never overwritten.
"""
from __future__ import annotations

import argparse
import getpass
import importlib.util
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import launcher  # noqa: E402
from bots import catalog  # noqa: E402

SLS_HELPER = ROOT / "plugins" / "hlj-team" / "skills" / "sls-log-query" / "scripts" / "agent_scope_sls_key.py"
GITLAB_HOST = "git.hunliji.com"


def _module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _model_name(value: str) -> str:
    if not catalog.MODEL_NAME.fullmatch(value):
        raise ValueError("模型名只能由字母、数字和 . - _ : @ 组成")
    return value


def _directory(value: str) -> str:
    """The code directory; one that is not there yet is made, as a new machine has none."""
    path = Path(value).expanduser()
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"建不出这个目录：{exc}") from exc
    if not path.is_dir():
        raise ValueError("这不是一个目录")
    return str(path.resolve())


def _sls_key(value: str) -> str:
    return _module("hlj_agent_scope_sls_key", SLS_HELPER).validate_key(value)


def key_slots(config: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """The variable each vendor's key is kept in, and which bots answer with it."""
    providers = config.get("triage_providers") or {}
    slots: dict[str, list[str]] = {}
    for bot in catalog.BOTS:
        name = str((providers.get(bot["provider"]) or {}).get("auth_env") or "")
        if name:
            slots.setdefault(name, []).append(str(bot["name"]))
    return sorted(slots.items())


class Init:
    """One run of the questions: what was asked, what was answered, what is written."""

    def __init__(self, home: Path, force: bool, interactive: bool,
                 defaults: dict[str, str] | None = None, apply_defaults: bool = False) -> None:
        self.home = home
        self.force = force
        self.interactive = interactive
        self.defaults = dict(defaults or {})
        self.apply_defaults = apply_defaults
        self.path = home / ".env"
        self.values = launcher.load_env(self.path)
        self.updates: dict[str, str] = {}
        self.unfilled: list[str] = []
        self.optional: list[str] = []

    def current(self, name: str) -> str:
        return str(self.values.get(name) or os.environ.get(name) or "").strip()

    def ask(self, name: str, label: str, *, secret: bool = False, default: str = "",
            check: Callable[[str], str] | None = None, optional: bool = False) -> None:
        """One question. Enter takes the default; an optional item that is left out does not
        hold the machine back."""
        if self.current(name) and not self.force:
            print(f"  {name}：已配置，跳过")
            return
        fallback = self.defaults.get(name) or default
        if not self.interactive:
            if self.apply_defaults and fallback:
                try:
                    self.updates[name] = check(fallback) if check else fallback
                except ValueError as exc:
                    print(f"  {name}：默认值不能用（{exc}）")
                    (self.optional if optional else self.unfilled).append(name)
                    return
                print(f"  {name}：用默认值填上")
                return
            print(f"  {name}：没有配置（{label}）")
            (self.optional if optional else self.unfilled).append(name)
            return
        # A saved secret is never shown, only said to be there.
        shown = "已保存的默认值" if secret and fallback else fallback
        tip = f"  {name}（{label}）" + (f"，回车用 {shown}" if fallback else "，回车跳过") + "："
        for _ in range(3):
            raw = (getpass.getpass(tip) if secret else input(tip)).strip() or fallback
            if not raw:
                break
            try:
                self.updates[name] = check(raw) if check else raw
            except ValueError as exc:
                print(f"    {exc}")
                continue
            print(f"    已记下 {name}")
            return
        print("    跳过")
        (self.optional if optional else self.unfilled).append(name)


def write_env(path: Path, updates: dict[str, str]) -> None:
    """Put the answers into the .env, in place: the first definition of a name wins, as everywhere
    else here, so that line is the one that changes; a name the file does not have is appended."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    first: dict[str, int] = {}
    for index, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        name, separator, _ = line.partition("=")
        if separator:
            first.setdefault(name.strip(), index)
    for name, value in updates.items():
        if name in first:
            lines[first[name]] = f"{name}={value}"
        else:
            lines.append(f"{name}={value}")
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def load_defaults(path: Path) -> dict[str, str]:
    """Answers saved by an earlier run; anything unreadable is simply no default."""
    try:
        data = json.loads(path.expanduser().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(name): str(value) for name, value in data.items() if str(value or "").strip()}


def save_defaults(path: Path, values: dict[str, str]) -> None:
    """Keep this run's answers for the next one. It holds keys, so it is 600 like the .env."""
    path = path.expanduser()
    kept = load_defaults(path)
    kept.update(values)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(kept, handle, ensure_ascii=False, indent=1, sort_keys=True)
        handle.write("\n")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def git(repo: Path, *argv: str, timeout: int = 900) -> tuple[int, str, str]:
    done = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    return done.returncode, done.stdout.strip(), done.stderr.strip()


def checkouts(root: Path) -> list[Path]:
    return [*sorted(path.parent for path in root.glob("*/*/.git") if path.is_dir()),
            *sorted(path.parent for path in root.glob("*/.git") if path.is_dir())]


def repo_urls(root: Path) -> list[tuple[str, str]]:
    """Every checkout under a directory, as (its name relative to it, where to clone it from):
    its origin address, or the directory itself when it has none."""
    found: list[tuple[str, str]] = []
    for repo in checkouts(root):
        code, url, _ = git(repo, "remote", "get-url", "origin", timeout=60)
        found.append((repo.relative_to(root).as_posix(), url if code == 0 and url else str(repo)))
    return sorted(found)


def account_repos(host: str, group: str, token: str) -> list[tuple[str, str]]:
    """What the account owns, and everything it is a member of; one repository may be in both."""
    seen: dict[str, str] = {}
    for url in (f"https://{host}/api/v4/users/{group}/projects?owned=true&per_page=100",
                f"https://{host}/api/v4/projects?membership=true&per_page=100"):
        with urllib.request.urlopen(urllib.request.Request(url, headers={"PRIVATE-TOKEN": token}), timeout=60) as answer:
            for project in json.loads(answer.read().decode("utf-8", "replace")):
                seen[project["path_with_namespace"]] = project["http_url_to_repo"]
    return sorted(seen.items())


def sync_repos(root: Path, repos: list[tuple[str, str]]) -> tuple[int, int, list[str]]:
    """Shallow clone what is missing and bring what is there up to date; local work is never touched."""
    cloned = updated = 0
    problems: list[str] = []
    for name, url in repos:
        target = root / name
        if not (target / ".git").exists():
            if target.exists() and any(target.iterdir()):
                problems.append(f"{name}：目录已存在但不是 git 仓库，没动")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            done = subprocess.run(["git", "clone", "--depth", "1", "--quiet", url, str(target)], capture_output=True,
                                  text=True, timeout=1800, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
            if done.returncode != 0:
                problems.append(f"{name}：克隆失败")
                continue
            cloned += 1
        else:
            _, branch, _ = git(target, "rev-parse", "--abbrev-ref", "HEAD")
            code, _, _ = git(target, "fetch", "--depth", "1", "--quiet", "origin", branch)
            if code != 0:
                problems.append(f"{name}：拉取失败")
                continue
            _, head, _ = git(target, "rev-parse", "HEAD")
            _, newest, _ = git(target, "rev-parse", "FETCH_HEAD")
            if head == newest:
                continue
            _, dirty, _ = git(target, "status", "--porcelain")
            if dirty:
                problems.append(f"{name}：有本地改动，没更新")
                continue
            code, _, _ = git(target, "reset", "--hard", "--quiet", "FETCH_HEAD")
            if code != 0:
                problems.append(f"{name}：无法更新到最新")
                continue
            updated += 1
        _, head, _ = git(target, "rev-parse", "--short", "HEAD")
        _, when, _ = git(target, "log", "-1", "--format=%cd", "--date=format:%Y-%m-%d %H:%M")
        print(f"    {name}  {head}  {when}", flush=True)
    return cloned, updated, problems


def confirm(question: str, interactive: bool, automatic: bool, default_yes: bool) -> bool:
    if automatic:
        return True
    if not interactive:
        return False
    answer = input(question + ("[Y/n]：" if default_yes else "[y/N]：")).strip().lower()
    return answer not in ("n", "no") if default_yes else answer in ("y", "yes")


def pull_code(init: "Init", root: Path, args: argparse.Namespace, interactive: bool) -> None:
    """Get the code the bots read: everything the account has when a token says so, otherwise
    the addresses another directory already has checked out."""
    if not interactive and not init.apply_defaults:
        print("\n没有终端可问：先不拉代码（加 --yes 才会自动拉）。")
        return
    have = repo_urls(root)
    token = init.updates.get("GITLAB_TOKEN") or init.current("GITLAB_TOKEN")
    if have and not token:
        print(f"\n代码目录里已有 {len(have)} 个仓库。")
        if not confirm("  要更新到最新吗？", interactive, init.apply_defaults, default_yes=False):
            return
        repos = have
    else:
        repos: list[tuple[str, str]] = []
        if token:
            try:
                repos = account_repos(args.gitlab_host, args.gitlab_group, token)
                print(f"\nGitLab 账号 {args.gitlab_group} 下有 {len(repos)} 个仓库。")
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                print(f"\nGitLab 列举仓库失败（{type(exc).__name__}），改用已有的仓库地址。")
        if not repos:
            source = Path(args.repos_from).expanduser() if args.repos_from else None
            if source is None and args.from_home:
                source = Path(str(launcher.worker_config(Path(args.from_home).expanduser()).get("repository_root") or "")).expanduser()
            repos = repo_urls(source) if source and source.is_dir() else []
            if repos:
                print(f"\n照着 {source} 里已有的 {len(repos)} 个仓库地址来拉。")
        if not repos:
            print("\n没有 GITLAB_TOKEN，也没有别的目录可以照着拉：先自己 clone，或填 GITLAB_TOKEN 后重跑。")
            return
        if not confirm(f"  要把这 {len(repos)} 个仓库拉到 {root} 吗？", interactive, init.apply_defaults, default_yes=True):
            return
    print(f"  拉到 {root}（浅克隆，只取最新一次提交）", flush=True)
    cloned, updated, problems = sync_repos(root, repos)
    print(f"  {cloned} 个新克隆，{updated} 个已更新", flush=True)
    for problem in problems:
        print(f"  ! {problem}", flush=True)


def sync_manifest(home: Path, root: str, interactive: bool) -> None:
    """The install manifest's value wins over the .env one; say so, and offer to make them agree."""
    path = home / "hlj-team" / "install-manifest.json"
    if not root:
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    detected = data.get("detected") if isinstance(data, dict) else None
    if not isinstance(detected, dict) or str(detected.get("HLJ_REPO_ROOT") or "") == root:
        return
    print(f"\n安装清单里的 HLJ_REPO_ROOT 是 {detected.get('HLJ_REPO_ROOT')}，它优先于 .env。")
    if not interactive or input("  把它改成刚填的目录吗？[y/N]：").strip().lower() not in ("y", "yes"):
        return
    detected["HLJ_REPO_ROOT"] = root
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("  已更新安装清单")


def verify(home: Path, skip_network: bool) -> int:
    check = _module("hlj_deploy_check", Path(__file__).resolve().parent / "deploy_check.py")
    args = argparse.Namespace(
        home=str(home), sls_service="hplus", sls_keyword="error", sls_minutes=180, sls_from=None, sls_to=None,
        dws_table="emr_dlf.hlj_ods.hlj_pi_xiu__beta_recommend__wechat_send_record",
        min_code_files=500, skip_network=skip_network,
    )
    print("\n部署体检", flush=True)
    failures, warnings = check.report(check.collect(home, args))
    print("")
    if failures:
        print(f"{failures} 项失败、{warnings} 项警告：还不能开工。")
        return 1
    print(f"全部通过（{warnings} 项警告）：可以开工。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=str(launcher.default_home()))
    parser.add_argument("--force", action="store_true", help="已经配好的也重新问一遍")
    parser.add_argument("--verify", action="store_true", help="写完后跑一遍部署体检")
    parser.add_argument("--skip-network", action="store_true", help="体检时不连 SLS、数仓和 GitLab")
    parser.add_argument("--defaults", help="默认值文件（JSON）；默认 $HLJ_HOME/init-defaults.json，存在就载入")
    parser.add_argument("--from-home", help="把另一个 home 的 .env 当默认值；--defaults 给的值优先")
    parser.add_argument("--save-defaults", action="store_true", help="把这次填的存成默认值，下次回车即用")
    parser.add_argument("--yes", action="store_true", help="不提问：缺什么就用默认值填上")
    parser.add_argument("--repos-from", help="照着这个目录里已有的仓库地址来拉代码")
    parser.add_argument("--gitlab-host", default=GITLAB_HOST)
    parser.add_argument("--gitlab-group", default="limao")
    parser.add_argument("--no-clone", action="store_true", help="只问代码目录，不拉代码")
    args = parser.parse_args()

    home = Path(args.home).expanduser().resolve()
    if not (home / ".env").is_file():
        print(f"{home / '.env'} 还不存在：先跑 ./install.sh，再回来填。")
        return 1
    interactive = sys.stdin.isatty() and not args.yes
    print(f"初始化 {home}" + ("" if interactive else ("（不提问：用默认值填）" if args.yes else "（没有终端可问：只列出缺什么）")))

    defaults_path = Path(args.defaults).expanduser() if args.defaults else home / "init-defaults.json"
    defaults: dict[str, str] = {}
    if args.from_home:
        defaults.update(launcher.load_env(Path(args.from_home).expanduser() / ".env"))
    defaults.update(load_defaults(defaults_path))
    if defaults:
        print(f"已载入默认值 {len(defaults)} 项（不显示值）")

    init = Init(home, args.force, interactive, defaults, args.yes)
    config = launcher.worker_config(home)

    print("\n小队模型")
    for bot in catalog.BOTS:
        init.ask(f"HLJ_BOT_{bot['id'].upper()}_MODEL", f"{bot['name']}（{bot['role']}）用的模型",
                 default=str(bot["model"]), check=_model_name)

    print("\n模型密钥（输入时不回显）")
    for name, users in key_slots(config):
        init.ask(name, "、".join(users) + " 用", secret=True)

    print("\nSLS 查询密钥")
    init.ask("AGENT_SCOPE_SLS_API_KEY", "64 位十六进制；也可以之后用 agent_scope_sls_key.py import 导入",
             secret=True, check=_sls_key)

    print("\n数仓只读账号（四项齐了才启用）")
    init.ask("HLJ_DWS_HOST", "数仓地址")
    init.ask("HLJ_DWS_PORT", "数仓端口", default="9030")
    init.ask("HLJ_DWS_USER", "只读账号")
    init.ask("HLJ_DWS_PASSWORD", "密码", secret=True)

    print("\n可选")
    init.ask("GITLAB_TOKEN", "拉取账号下全部代码仓库用；不填就只更新已有仓库", secret=True, optional=True)
    init.ask("DEEPSEEK_API_KEY", "主线路故障时的备用线路", secret=True, optional=True)

    print("\n代码快照目录")
    default_root = str(home / "repos") if (home / "repos").is_dir() else ""
    init.ask("HLJ_REPO_ROOT", "定位员读代码的目录（没有就建一个）", default=default_root, check=_directory)
    root_value = init.updates.get("HLJ_REPO_ROOT") or init.current("HLJ_REPO_ROOT")
    if root_value and not args.no_clone:
        pull_code(init, Path(root_value), args, interactive)

    if init.updates:
        write_env(init.path, init.updates)
        print(f"\n已写入 {len(init.updates)} 项到 {init.path}（权限 600；值不打印）")
        if args.save_defaults:
            save_defaults(defaults_path, init.updates)
            print(f"已把这次填的 {len(init.updates)} 项存成默认值：{defaults_path}（权限 600，含密钥）")
    else:
        print("\n没有改动。")
    sync_manifest(home, init.updates.get("HLJ_REPO_ROOT") or init.current("HLJ_REPO_ROOT"), interactive)

    if init.unfilled:
        print("还缺：" + "、".join(init.unfilled))
        if not interactive:
            print(f"在终端里运行本脚本逐项填写，或把这些变量写进 {init.path}。")
    elif init.optional:
        print("可选的没填：" + "、".join(init.optional))
    if args.verify:
        return verify(home, args.skip_network)
    if init.unfilled:
        return 1
    print("初始化完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
