#!/usr/bin/env python3
"""Everything a machine needs after `git clone`, checked in one pass.

`doctor.py` answers "is this home installed". This answers the question that costs a run:
will the squad actually find anything? The repository cannot carry the other services' code,
the query keys or the model provider files, so each of those is checked by using it the way
a bot will: a real log query that must return lines, a real warehouse query, a real pull
from GitLab, and a snapshot that really holds code.

Nothing here prints a credential: a key is only ever named, never shown.
Exit code 0 means every channel answered.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "hlj-team"))

import bottools  # noqa: E402
import bothost  # noqa: E402
import launcher  # noqa: E402

Check = tuple[str, str, str]  # status, name, detail


def _doctor() -> Any:
    """The existing checks, loaded rather than copied."""
    spec = importlib.util.spec_from_file_location("hlj_doctor", Path(__file__).resolve().parent / "doctor.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def run_script(script: Path, argv: list[str], config: dict[str, Any], timeout: int = 180,
                cwd: Path | None = None) -> dict[str, Any]:
    """One tool script, run the way a bot runs it. SLS answers in JSON; the warehouse tool
    answers in plain text, so the exit code is what says whether it worked."""
    done = subprocess.run([sys.executable, str(script), *argv], cwd=str(cwd or script.parent),
                          env=bottools.child_env(config), stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout)
    try:
        parsed = json.loads(done.stdout)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        return {**parsed, "ok": parsed.get("ok", done.returncode == 0), "returncode": done.returncode}
    text = done.stdout.strip()
    return {"ok": done.returncode == 0, "text": text, "returncode": done.returncode,
            "error": "" if done.returncode == 0 else (done.stderr.strip() or text or f"退出码 {done.returncode}")[:300]}


def check_bots(config: dict[str, Any]) -> list[Check]:
    """Every bot names the variable its key is kept in; here it is only ever named."""
    checks: list[Check] = []
    bots = bothost.bots(config)
    for bot in bots:
        provider = (config.get("triage_providers") or {}).get(str(bot.get("provider") or ""), {})
        name = str(provider.get("auth_env") or "")
        has = bool(name and str((config.get("values") or {}).get(name) or "").strip())
        status = "PASS" if has else ("WARN" if bot.get("role") == "intake" else "FAIL")
        checks.append((status, f"bot key {bot['id']}",
                       f"{name or '没有服务商'} {'已配置' if has else '没有配置'}（{bot.get('model')}）"))
    judge = next((bot for bot in bots if bot.get("role") == "judge"), None)
    if judge is not None:
        budget = int((judge.get("params") or {}).get("max_tokens") or 0)
        checks.append(("PASS" if budget >= 8000 else "FAIL", "judge budget",
                       f"max_tokens={budget}" + ("" if budget >= 8000 else "：思考会吃光预算，裁判交不出裁定")))
    return checks


def check_snapshot(config: dict[str, Any], minimum: int) -> list[Check]:
    root = Path(str(config.get("repository_root") or "")).expanduser()
    if not root.is_dir():
        return [("FAIL", "code snapshot", f"{root} 不存在：定位员只能依据日志")]
    files = sum(1 for _ in bottools._walk(root))
    checks: list[Check] = [("PASS" if files >= minimum else "FAIL", "code snapshot",
                            f"{root} 里可检索的代码文件 {files} 个"
                            + ("" if files >= minimum else f"（少于 {minimum}，等于没有代码）"))]
    written = str((config.get("values") or {}).get("HLJ_REPO_ROOT") or "").strip()
    detected = launcher._detected(Path(config["home"])).get("HLJ_REPO_ROOT", "")
    if written and detected and Path(written).expanduser().resolve() != Path(detected).expanduser().resolve():
        checks.append(("WARN", "code root source",
                       f".env 写的是 {written}，但安装清单里的 {detected} 优先：改 .env 不生效"))
    return checks


def check_gitlab(config: dict[str, Any], skip: bool) -> list[Check]:
    root = Path(str(config.get("repository_root") or "")).expanduser()
    urls: list[str] = []
    if root.is_dir():
        for git_dir in [*sorted(root.glob("*/*/.git")), *sorted(root.glob("*/.git"))]:
            if not git_dir.is_dir():
                continue
            done = subprocess.run(["git", "-C", str(git_dir.parent), "remote", "get-url", "origin"],
                                  capture_output=True, text=True, timeout=60)
            if done.returncode == 0 and done.stdout.strip():
                urls.append(done.stdout.strip())
    if not urls:
        return [("INFO", "gitlab pull", "代码目录里没有 git 仓库可核对")]
    if skip:
        return [("INFO", "gitlab pull", f"跳过网络检查（{len(urls)} 个仓库）")]
    broken: list[str] = []
    for url in urls[:5]:
        done = subprocess.run(["git", "ls-remote", url, "HEAD"], capture_output=True, text=True, timeout=120,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if done.returncode != 0 or not done.stdout.strip():
            broken.append(url)
    checks: list[Check] = [("PASS" if not broken else "FAIL", "gitlab pull",
                            f"{len(urls[:5])} 个仓库可拉取" if not broken else "拉不动：" + "、".join(broken))]
    token = str((config.get("values") or {}).get("GITLAB_TOKEN") or "").strip()
    if not token:
        checks.append(("INFO", "gitlab token", "没有 GITLAB_TOKEN：只能更新已有仓库，无法枚举账号下全部仓库"))
        return checks
    host = urlparse(urls[0]).netloc
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://{host}/api/v4/user",
                                                           headers={"PRIVATE-TOKEN": token}), timeout=30) as answer:
            checks.append(("PASS" if answer.status == 200 else "FAIL", "gitlab token", "可用，能枚举账号下的仓库"))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        checks.append(("FAIL", "gitlab token", f"不可用：{type(exc).__name__}"))
    return checks


def check_sls(config: dict[str, Any], args: argparse.Namespace) -> list[Check]:
    if args.skip_network:
        return [("INFO", "sls", "跳过网络检查")]
    plan = run_script(bottools.SLS_SCRIPT, ["--environment", "prod", "--service", args.sls_service,
                                            "--keyword", args.sls_keyword, "--minutes", str(args.sls_minutes),
                                            "--limit", "1", "--timeout", "90", "--plan"], config)
    if not plan.get("ok"):
        return [("FAIL", "sls route", f"路由不通：{str(plan.get('error'))[:160]}")]
    logs = run_script(bottools.SLS_SCRIPT, ["--environment", "prod", "--service", args.sls_service,
                                            "--keyword", args.sls_keyword, "--minutes", str(args.sls_minutes),
                                            "--limit", "5", "--timeout", "90"], config)
    count = logs.get("count")
    # An answer with no rows is the failure that costs a run its accuracy; HTTP 200 alone is not "通".
    checks: list[Check] = [("PASS" if isinstance(count, int) and count > 0 else "FAIL", "sls query",
                            f"最近 {args.sls_minutes} 分钟查到 {count} 条"
                            + ("" if count else "（接口有响应但没有数据，等于不通）"))]
    if args.sls_from and args.sls_to:
        old = run_script(bottools.SLS_SCRIPT, ["--environment", "prod", "--service", args.sls_service,
                                               "--keyword", args.sls_keyword, "--from", args.sls_from,
                                               "--to", args.sls_to, "--limit", "5", "--timeout", "90"], config)
        count = old.get("count")
        checks.append(("PASS" if isinstance(count, int) and count > 0 else "FAIL", "sls time window",
                       f"{args.sls_from} ~ {args.sls_to} 查到 {count} 条"
                       + ("" if count else "（要查的时间段取不到日志）")))
    return checks


def check_dws(config: dict[str, Any], table: str, skip: bool) -> list[Check]:
    try:
        import pymysql  # noqa: F401
        checks: list[Check] = [("PASS", "warehouse driver", "pymysql 可用")]
    except ImportError:
        return [("FAIL", "warehouse driver", "本机 python3 没有 pymysql：python3 -m pip install pymysql")]
    if skip:
        return checks + [("INFO", "warehouse", "跳过网络检查")]
    # The tool counts its calls per working directory: this check gets one of its own, so that it
    # neither uses up nor depends on the quota a run is about to spend.
    with tempfile.TemporaryDirectory(prefix=".deploy-check-") as workdir:
        # --like matches the table name alone; the full name is what schema takes.
        tables = run_script(bottools.DWS_SCRIPT, ["tables", "--like", table.rsplit(".", 1)[-1]], config, cwd=Path(workdir))
        if not tables.get("ok"):
            return checks + [("FAIL", "warehouse", f"连不上：{str(tables.get('error'))[:160]}")]
        if table not in str(tables.get("text") or ""):
            return checks + [("FAIL", "warehouse", f"数仓里找不到表 {table}")]
        schema = run_script(bottools.DWS_SCRIPT, ["schema", table], config, cwd=Path(workdir))
    checks.append(("PASS" if schema.get("ok") and table in str(schema.get("text") or "") else "FAIL", "warehouse",
                   "表结构可读" if schema.get("ok") else f"读表结构失败：{str(schema.get('error'))[:160]}"))
    return checks


def check_zcode(config: dict[str, Any]) -> list[Check]:
    """A headless ZCode needs both provider files, or it exits at once without saying why."""
    builtin = str(os.environ.get("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE")
                  or "/Applications/ZCode.app/Contents/Resources/config/provider/zcode-builtin.json")
    personal = Path(config["zcode_data_dir"]) / "provider_config.json"
    checks: list[Check] = [("PASS" if Path(builtin).expanduser().is_file() else "WARN", "zcode builtin providers",
                            builtin + ("" if Path(builtin).expanduser().is_file()
                                       else "：无头 ZCode 找不到内置服务商，会立刻退出；导出 ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"))]
    checks.append(("PASS" if personal.is_file() else "WARN", "zcode model configuration",
                   str(personal) + ("" if personal.is_file() else "：还没生成，重跑 ./install.sh")))
    return checks


def check_images(config: dict[str, Any]) -> list[Check]:
    value = str((config.get("values") or {}).get("HLJ_BOT_IMAGES") or "on").strip().lower()
    off = value in ("off", "0", "no", "false")
    checks: list[Check] = [("WARN" if off else "PASS", "bot images",
                            f"HLJ_BOT_IMAGES={value}" + ("：截图不会发给定位员" if off else "；单张超过 5MB 的图只写文件名"))]
    attachments = Path(config["data_dir"]) / "attachments"
    try:
        attachments.mkdir(parents=True, exist_ok=True)
        probe = attachments / ".deploy-check"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(("PASS", "upload directory", str(attachments)))
    except OSError as exc:
        checks.append(("FAIL", "upload directory", f"{attachments} 写不进去：{exc}"))
    return checks


def collect(home: Path, args: argparse.Namespace) -> list[tuple[str, list[Check]]]:
    """Every section, as (title, checks)."""
    config = bothost.bot_config(home, {})
    return [
        ("安装与引擎（doctor）", _doctor().check(home)),
        ("小队模型", check_bots(config)),
        ("代码", check_snapshot(config, args.min_code_files) + check_gitlab(config, args.skip_network)),
        ("日志", check_sls(config, args)),
        ("数仓", check_dws(config, args.dws_table, args.skip_network)),
        ("无头 ZCode", check_zcode(config)),
        ("截图", check_images(config)),
    ]


def report(sections: list[tuple[str, list[Check]]]) -> tuple[int, int]:
    """Print them; how many failed and how many warned."""
    failures = warnings = 0
    for title, checks in sections:
        print(f"\n{title}", flush=True)
        width = max((len(name) for _, name, _ in checks), default=0)
        for status, name, detail in checks:
            print(f"  {status:4}  {name:<{width}}  {detail}", flush=True)
            failures += status == "FAIL"
            warnings += status == "WARN"
    return failures, warnings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=str(launcher.default_home()))
    parser.add_argument("--sls-service", default="hplus")
    parser.add_argument("--sls-keyword", default="error")
    parser.add_argument("--sls-minutes", type=int, default=180)
    parser.add_argument("--sls-from", help="要查的时间段开始，例如 2026-12-08 00:00:00")
    parser.add_argument("--sls-to", help="要查的时间段结束，例如 2026-12-08 23:59:59")
    parser.add_argument("--dws-table", default="emr_dlf.hlj_ods.hlj_pi_xiu__beta_recommend__wechat_send_record")
    parser.add_argument("--min-code-files", type=int, default=500)
    parser.add_argument("--skip-network", action="store_true", help="不查 SLS、数仓和 GitLab")
    args = parser.parse_args()

    home = Path(args.home).expanduser().resolve()
    print(f"部署体检 {time.strftime('%H:%M:%S')}  home={home}", flush=True)
    failures, warnings = report(collect(home, args))

    print("", flush=True)
    if failures:
        print(f"{failures} 项失败、{warnings} 项警告：这台机器还不能开工。", flush=True)
        return 1
    print(f"全部通过（{warnings} 项警告）：可以开工。", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
