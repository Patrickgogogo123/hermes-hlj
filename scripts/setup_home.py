#!/usr/bin/env python3
"""Install/refresh the HLJ Hermes profile into a HERMES_HOME.

Idempotent and safe to re-run:

* plugin and skill code is refreshed from this repository; a symlink to
  somewhere else stops the install before anything is written;
* config.yaml is rendered once (use --force to regenerate, a .bak is kept);
* machine-specific binary paths are detected and verified here, never committed;
* worker engine files (codex config / zcode provider) are generated from .env;
* no secret is printed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PLACEHOLDERS = (
    "HLJ_REPO_ROOT",
    "HLJ_CODEX_BIN",
    "HLJ_ZCODE_BIN",
    "HLJ_ZCODE_NODE_BIN",
    "HLJ_ZCODE_DATA_DIR",
    "HLJ_HERMES_BIN",
)

# A line of the template that is replaced by config/private/<name>.yaml, indented to the marker.
INCLUDE = re.compile(r"^([ \t]*)@HLJ_INCLUDE ([A-Za-z0-9_-]+)@[ \t]*$")


def load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def env_key(raw: str) -> str:
    line = raw.strip()
    if not line or line.startswith("#"):
        return ""
    if line.startswith("export "):
        line = line[len("export "):]
    return line.partition("=")[0].strip()


def add_missing_env(example: Path, env_file: Path, dry_run: bool) -> list[str]:
    """Append every key of .env.example that .env does not define yet. Existing lines are never touched.

    On a machine where Hermes installed itself first, its installer has already
    written a .env of its own (542 lines, none of them this project's), so "the
    file exists" must not mean "nothing left to seed".
    """
    known = load_dotenv(env_file)
    lines = example.read_text(encoding="utf-8", errors="replace").splitlines()
    missing = {key for key in map(env_key, lines) if key and key not in known}
    if not missing:
        return []
    # Each missing key travels with the comment block right above it.
    block: list[str] = []
    pending: list[str] = []
    for raw in lines:
        key = env_key(raw)
        if not key:
            pending.append(raw)
            continue
        if key in missing:
            block.extend(pending + [raw])
        pending = []
    while block and not block[0].strip():
        block.pop(0)
    added = sorted(missing)
    if dry_run:
        print(f"[dry-run] add to {env_file}: {', '.join(added)}")
    else:
        with env_file.open("a", encoding="utf-8") as handle:
            handle.write("\n# ---- hermes-hlj (from .env.example; fill in the empty values) ----\n")
            handle.write("\n".join(block).rstrip() + "\n")
        os.chmod(env_file, 0o600)
        print(f"[update] {env_file}: added {', '.join(added)}")
    return added


PROBE_TIMEOUT_SECONDS = 45


def probe(command: str, args: list[str], env_extra: dict[str, str] | None = None) -> tuple[int | None, str, str]:
    """(return code, first output line, first error line) of a short command.

    The code is None when the command could not run or timed out.
    """
    try:
        result = subprocess.run(
            [command, *args], capture_output=True, text=True, timeout=PROBE_TIMEOUT_SECONDS,
            env={**os.environ, **(env_extra or {})}, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None, "", ""
    output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip().splitlines()
    error = next((line for line in output if "Error" in line), "")
    return result.returncode, (output[0][:160] if output else ""), error[:160]


def existing_files(candidates: list[str]) -> list[str]:
    result: list[str] = []
    for candidate in candidates:
        if candidate and Path(candidate).expanduser().is_file():
            result.append(str(candidate))
    return list(dict.fromkeys(result))


def zcode_starts(node: str, zcode: str) -> tuple[bool, str]:
    """Whether this Node can start the ZCode CLI, plus a one-line description.

    `zcode.cjs` uses Node built-ins of its own era (node:sqlite), so "node runs"
    says nothing about the pair. The probe gets HOME and the ZCode data dir in a
    throwaway directory, so it leaves nothing behind in the user's own state.
    """
    with tempfile.TemporaryDirectory(prefix="hlj-zcode-probe-") as scratch:
        isolated = {"HOME": scratch, "TMPDIR": scratch, "ZCODE_DATA_BASE_DIR": str(Path(scratch) / "zcode")}
        code, output, error = probe(node, [zcode, "--version"], isolated)
    _, node_version, _ = probe(node, ["--version"])
    if code == 0 and output:
        return True, f"ZCode CLI {output} on Node {node_version or '?'}"
    detail = f": {error}" if error else ""
    return False, f"Node {node_version or '?'} cannot start the ZCode CLI{detail}. It needs Node 22.13 or newer; re-run ./install.sh"


def zcode_pair(zcode_candidates: list[str], node_candidates: list[str]) -> tuple[str, str, str]:
    """The ZCode CLI, the first Node that can start it, and the reason when none can.

    When no pair works, the first existing ones are returned together with the
    reason, so that the installer and doctor can explain instead of saying
    "not installed".
    """
    zcodes, nodes = existing_files(zcode_candidates), existing_files(node_candidates)
    problem = ""
    for zcode in zcodes:
        for node in nodes:
            ok, detail = zcode_starts(node, zcode)
            if ok:
                return zcode, node, ""
            problem = problem or detail
    return (zcodes[0] if zcodes else ""), (nodes[0] if nodes else ""), problem


def works(command: str, args: list[str], home: Path | None = None) -> bool:
    if not command:
        return False
    env = dict(os.environ)
    if home is not None:
        env["HERMES_HOME"] = str(home)
    try:
        # Its own process group: a probe that runs out of time may have started
        # children (Hermes provisioning a profile runs package managers), and
        # they must not keep writing after this function returns.
        process = subprocess.Popen(
            [command, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, start_new_session=True
        )
    except OSError:
        return False
    try:
        process.wait(timeout=PROBE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.kill()
        process.wait()
        return False
    return process.returncode == 0


def first_file(candidates: list[str]) -> str:
    for candidate in candidates:
        if candidate and Path(candidate).expanduser().is_file():
            return candidate
    return ""


def first_working(candidates: list[str], args: list[str], home: Path | None = None) -> str:
    existing = []
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if path.is_file():
            existing.append(str(path))
    for candidate in existing:
        if works(candidate, args, home):
            return candidate
    return existing[0] if existing else ""


def pm_hermes_candidates() -> list[str]:
    roots = [Path.home() / ".hermes" / "installs"]
    result = []
    for root in roots:
        if root.is_dir():
            result.extend(str(p) for p in root.glob("*/environments/*/venv/bin/hermes"))
    return sorted(result, reverse=True)


def glob_node() -> list[str]:
    roots = [Path.home() / ".hermes" / "tools", Path("/usr/local"), Path("/opt/homebrew")]
    result = []
    for root in roots:
        if root.is_dir():
            result.extend(str(p) for p in sorted(root.glob("node-*/bin/node"), reverse=True))
    return result


def first_dir(*candidates: str) -> str:
    for value in candidates:
        if not value:
            continue
        path = Path(value).expanduser()
        if path.is_dir():
            return str(path)
    return ""


def detect(repo: Path, home: Path, env: dict[str, str], dry_run: bool = False) -> dict[str, str]:
    zcode, node, zcode_problem = zcode_pair(
        [
            env.get("HLJ_ZCODE_BIN", ""),
            "/Applications/ZCode.app/Contents/Resources/glm/zcode.cjs",
        ],
        [env.get("HLJ_ZCODE_NODE_BIN", ""), shutil.which("node") or "", *glob_node()],
    )
    codex = first_working(
        [
            env.get("HLJ_CODEX_BIN", ""),
            shutil.which("codex") or "",
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
        ],
        ["--version"],
    )
    # `--version` can succeed while the launcher's dependencies are broken
    # (seen with a stale ~/.local/bin/hermes). `plugins list` exercises the
    # real import path, so an install uses it as the health probe, and it has
    # to run in the profile being installed: the pm launcher refuses a profile
    # it has not provisioned, while the venv binary works in any of them.
    #
    # That same command is what makes Hermes provision a profile it has not
    # run in yet (hundreds of MB of writes). A dry run must not start that, so
    # it does not execute any candidate and only reports the first that exists.
    hermes_candidates = [
        env.get("HLJ_HERMES_BIN", ""),
        shutil.which("hermes") or "",
        str(Path.home() / ".local" / "bin" / "hermes"),
        *pm_hermes_candidates(),
    ]
    if dry_run:
        hermes = first_file(hermes_candidates)
    else:
        hermes = first_working(hermes_candidates, ["plugins", "list"], home)
    repo_root = first_dir(
        env.get("HLJ_REPO_ROOT", ""),
        str(Path.home() / "Documents" / "Codex" / "repos" / "git.hunliji.com"),
        str(Path.home() / "hlj-repos"),
        str(home / "repos"),
        str(repo / "repos"),
    ) or str(home / "repos")
    return {
        "HLJ_REPO_ROOT": repo_root,
        "HLJ_CODEX_BIN": codex,
        "HLJ_ZCODE_BIN": zcode,
        "HLJ_ZCODE_NODE_BIN": node,
        "HLJ_ZCODE_DATA_DIR": str(home / "hlj-team" / "zcode-data"),
        "HLJ_HERMES_BIN": hermes,
        "HLJ_ZCODE_PROBLEM": zcode_problem,
    }


def sync_plan(repo: Path, home: Path) -> list[tuple[Path, Path]]:
    """Every (source, destination) directory pair the installer replaces wholesale."""
    plan = [(repo / "plugins" / "hlj-team", home / "plugins" / "hlj-team")]
    if (repo / "skills").is_dir():
        plan.extend((skill, home / "skills" / skill.name) for skill in sorted((repo / "skills").iterdir()) if skill.is_dir())
    plan.append(
        (
            repo / "plugins" / "hlj-team" / "skills" / "sls-log-query",
            home / "hlj-team" / "codex-home" / "skills" / "sls-log-query",
        )
    )
    return plan


def blocked_links(plan: list[tuple[Path, Path]], home: Path) -> list[Path]:
    """Symlinks that would stop the plan.

    rmtree() refuses a symlink with a bare OSError, which used to abort the
    install halfway through. Deleting through a symlinked parent would edit a
    directory this installer does not own. A link that already resolves to the
    repository copy is left alone.
    """
    blocked: list[Path] = []
    for source, destination in plan:
        if destination.resolve() == source.resolve():
            continue
        current = home
        for part in destination.relative_to(home).parts:
            current = current / part
            if current.is_symlink():
                blocked.append(current)
                break
    return blocked


def sync_tree(source: Path, destination: Path, dry_run: bool) -> None:
    if not source.is_dir():
        return
    if destination.resolve() == source.resolve():
        print(f"[skip] {destination} already points at this repository")
        return
    if dry_run:
        print(f"[dry-run] sync {source} -> {destination}")
        return
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
    )


def include_names(template: Path) -> list[str]:
    return [match.group(2) for match in map(INCLUDE.match, template.read_text(encoding="utf-8").splitlines()) if match]


def private_part(repo: Path, name: str) -> Path:
    return repo / "config" / "private" / f"{name}.yaml"


def part_source(repo: Path, name: str) -> Path:
    """The private part if there is one, else the committed example."""
    private = private_part(repo, name)
    return private if private.is_file() else private.with_name(f"{name}.example.yaml")


def ensure_private_parts(repo: Path, names: list[str]) -> None:
    """Start every missing private part from its example.

    The roster and the WeCom IDs differ per deployment and are never committed,
    so a fresh clone only has the examples.
    """
    for name in names:
        private = private_part(repo, name)
        example = private.with_name(f"{name}.example.yaml")
        if not private.exists() and example.is_file():
            shutil.copy2(example, private)
            print(f"[write] {private} (example values; fill in the real ones)")


def placeholder_parts(repo: Path, names: list[str]) -> list[str]:
    """Private parts that still hold the example values."""
    result = []
    for name in names:
        private = private_part(repo, name)
        example = private.with_name(f"{name}.example.yaml")
        if private.is_file() and example.is_file() and private.read_bytes() == example.read_bytes():
            result.append(name)
    return result


def render_template(template: Path, repo: Path, values: dict[str, str]) -> tuple[str, list[str]]:
    """Fill in the @KEY@ values and splice in every `@HLJ_INCLUDE name@` line.

    A part is written at column 0 and indented to its marker, so it lands under
    the key the marker sits in. Returns the text and the lines still holding a placeholder.
    """
    output: list[str] = []
    for line in template.read_text(encoding="utf-8").splitlines():
        match = INCLUDE.match(line)
        if match:
            source = part_source(repo, match.group(2))
            if source.is_file():
                part = source.read_text(encoding="utf-8").rstrip("\n")
                output.extend((match.group(1) + text) if text else "" for text in part.splitlines())
                continue
        output.append(line)
    text = "\n".join(output) + "\n"
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    return text, [line for line in text.splitlines() if "@HLJ_" in line]


def config_fingerprint(repo: Path, template: Path, names: list[str]) -> str:
    """The template plus every part: editing the roster must re-render config.yaml too."""
    digest = hashlib.sha256()
    digest.update(template.read_bytes())
    for name in names:
        source = part_source(repo, name)
        digest.update(f"\n# {source.name}\n".encode("utf-8"))
        digest.update(source.read_bytes() if source.is_file() else b"")
    return digest.hexdigest()


def render_config(template: Path, repo: Path, destination: Path, values: dict[str, str], force: bool, dry_run: bool) -> None:
    if destination.exists() and not force:
        print(f"[skip] {destination} exists (use --force to regenerate; a .bak is kept)")
    else:
        text, leftovers = render_template(template, repo, values)
        if leftovers:
            print("[warn] unreplaced placeholders:")
            for line in leftovers:
                print("   ", line.strip())
        if dry_run:
            print(f"[dry-run] render {template} -> {destination}")
        else:
            if destination.exists():
                backup = destination.with_name(f"{destination.name}.bak.{time.strftime('%Y%m%d-%H%M%S')}")
                shutil.copy2(destination, backup)
                print(f"[backup] {backup}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(text, encoding="utf-8")
            os.chmod(destination, 0o600)
            print(f"[write] {destination}")


def placeholder_relay(base_url: str, key: str) -> bool:
    host = (urlparse(base_url).hostname or "").lower()
    return not key or host in {"127.0.0.1", "localhost", "::1", ""}


def write_codex_config(home: Path, env: dict[str, str], force: bool, dry_run: bool) -> None:
    base_url = env.get("HLJ_RELAY_BASE_URL", "").strip()
    key = env.get("GLM_API_KEY", "").strip()
    model = env.get("HLJ_WORKER_MODEL", "glm-5.3").strip() or "glm-5.3"
    wire_api = env.get("HLJ_RELAY_WIRE_API", "chat").strip().lower()
    effort = env.get("HLJ_WORKER_REASONING_EFFORT", "").strip()
    destination = home / "hlj-team" / "codex-home" / "config.toml"
    if not base_url:
        print("[skip] codex config: HLJ_RELAY_BASE_URL is empty in .env")
        return
    if placeholder_relay(base_url, key):
        print("[skip] codex config: .env still has the placeholder relay; edit it and re-run install")
        return
    if destination.exists() and not force:
        existing = destination.read_text(encoding="utf-8", errors="replace")
        if "[model_providers.deepseek]" in existing:
            print(f"[skip] {destination} exists (use --force to regenerate)")
            return
        if dry_run:
            print(f"[dry-run] append deepseek provider to {destination}")
            return
        with destination.open("a", encoding="utf-8") as handle:
            handle.write(
                "\n[model_providers.deepseek]\n"
                'name = "DeepSeek"\n'
                'base_url = "https://api.deepseek.com/v1"\n'
                'env_key = "DEEPSEEK_API_KEY"\n'
                'wire_api = "chat"\n'
            )
        print(f"[update] added deepseek provider to {destination}")
        return
    content = (
        "# Generated by install.sh; re-run ./install.sh --force to refresh.\n\n"
        f'model = "{model}"\n'
        'model_provider = "hlj-relay"\n'
        + (f'model_reasoning_effort = "{effort}"\n' if effort else "")
        + "\n[model_providers.hlj-relay]\n"
        'name = "HLJ Relay"\n'
        f'base_url = "{base_url.rstrip("/")}"\n'
        'env_key = "GLM_API_KEY"\n'
        f'wire_api = "{wire_api if wire_api in {"chat", "responses"} else "chat"}"\n'
        "\n[model_providers.deepseek]\n"
        'name = "DeepSeek"\n'
        'base_url = "https://api.deepseek.com/v1"\n'
        'env_key = "DEEPSEEK_API_KEY"\n'
        'wire_api = "chat"\n'
    )
    if dry_run:
        print(f"[dry-run] write {destination}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(content, encoding="utf-8")
    os.chmod(destination, 0o600)
    print(f"[write] {destination}")


def _write_provider_file(
    path: Path,
    *,
    provider_id: str,
    provider_name: str,
    api_key: str,
    base_url: str,
    models: list[str],
    default_model: str,
    force: bool,
    dry_run: bool,
    label: str,
) -> None:
    if path.exists() and not force:
        print(f"[skip] {path} exists (use --force to regenerate)")
        return
    payload = {
        "schemaVersion": 1,
        "config": {
            "providerConfigRules": {
                "providerRules": [
                    {
                        "providerId": provider_id,
                        "providerName": provider_name,
                        "config": {
                            "group": "standard-personal",
                            "access": {"type": "api-key", "apiKey": api_key},
                            "api": {"type": "openai-chat-completions", "baseUrl": base_url},
                            "personalModelIds": models,
                        },
                    }
                ]
            },
            "modelConfigRules": {"providerModelRules": [], "manualProviderModelRules": []},
            "defaultModelSelection": {"providerId": provider_id, "modelId": default_model},
        },
    }
    if dry_run:
        print(f"[dry-run] write {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)
    print(f"[write] {path} (contains the {label} key, mode 600)")


def write_zcode_config(home: Path, values: dict[str, str], env: dict[str, str], force: bool, dry_run: bool) -> None:
    zcode = values.get("HLJ_ZCODE_BIN", "")
    base_url = env.get("HLJ_RELAY_BASE_URL", "").strip()
    key = env.get("GLM_API_KEY", "").strip()
    model = env.get("HLJ_WORKER_MODEL", "glm-5.3").strip() or "glm-5.3"
    if not zcode:
        print("[skip] zcode config: ZCode not detected")
        return
    data_dir = Path(values["HLJ_ZCODE_DATA_DIR"])
    if not base_url or placeholder_relay(base_url, key):
        print("[skip] zcode config: fill HLJ_RELAY_BASE_URL and GLM_API_KEY in .env, then re-run install")
    else:
        _write_provider_file(
            data_dir / "provider_config.json",
            provider_id="hermes-relay",
            provider_name="Hermes GLM Relay",
            api_key=key,
            base_url=base_url,
            models=[model, f"{model}-flash"],
            default_model=model,
            force=force,
            dry_run=dry_run,
            label="relay",
        )

    deepseek_key = env.get("DEEPSEEK_API_KEY", "").strip()
    if not deepseek_key:
        print("[skip] zcode fallback config: DEEPSEEK_API_KEY is empty in .env")
        return
    _write_provider_file(
        data_dir / "provider_config.deepseek.json",
        provider_id="deepseek",
        provider_name="DeepSeek",
        api_key=deepseek_key,
        base_url="https://api.deepseek.com/v1",
        models=["deepseek-chat", "deepseek-reasoner"],
        default_model="deepseek-chat",
        force=force,
        dry_run=dry_run,
        label="DeepSeek",
    )


def engine_line(engine: str, codex_bin: str, zcode_problem: str = "") -> str:
    if engine == "zcode" and not zcode_problem:
        return "[engine] zcode"
    if engine == "zcode":
        backup = "falling back to Codex" if codex_bin else "Codex was not detected either, so the Worker cannot run"
        return f"[engine] zcode is not usable ({zcode_problem}); {backup}"
    if codex_bin:
        return "[engine] codex"
    return "[engine] none: neither ZCode nor Codex was detected, so the Worker cannot run"


ENGINE_KEYS = ("HLJ_ZCODE_BIN", "HLJ_ZCODE_NODE_BIN", "HLJ_HERMES_BIN", "HLJ_CODEX_BIN")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--home", default=os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
    parser.add_argument("--force", action="store_true", help="overwrite generated config.yaml / codex / zcode config")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    repo = Path(args.repo).expanduser().resolve()
    home = Path(args.home).expanduser().resolve()

    plan = sync_plan(repo, home)
    blocked = blocked_links(plan, home)
    if blocked:
        for link in blocked:
            print(f"[refuse] {link} is a symlink -> {os.readlink(link)}")
        print("install.sh replaces that directory wholesale, so it will not touch a link it did not create.")
        print("Remove the link yourself, or install into a separate profile: ./install.sh --home <dir>")
        return 1

    for name in ("plugins", "skills", "hlj-team"):
        if not args.dry_run:
            (home / name).mkdir(parents=True, exist_ok=True)

    # .env first: worker engine config is generated from it.
    env_file = home / ".env"
    if not env_file.exists():
        example = repo / ".env.example"
        if example.is_file():
            if args.dry_run:
                print(f"[dry-run] create {env_file} from .env.example")
            else:
                shutil.copy2(example, env_file)
                os.chmod(env_file, 0o600)
                print(f"[write] {env_file} (fill in the secrets)")
    else:
        example = repo / ".env.example"
        added = add_missing_env(example, env_file, args.dry_run) if example.is_file() else []
        if not added:
            print(f"[skip] {env_file} exists")

    settings = {**load_dotenv(env_file), **{k: v for k, v in os.environ.items() if k.startswith("HLJ_") or k in {"GLM_API_KEY", "DEEPSEEK_API_KEY"}}}
    values = detect(repo, home, settings, args.dry_run)

    print(f"HERMES_HOME: {home}")
    for key in PLACEHOLDERS:
        print(f"  {key}={values[key] or '(not found)'}")
    if args.dry_run and values["HLJ_HERMES_BIN"]:
        print("[dry-run] hermes is not probed; the install picks the first binary that passes `plugins list` in the target profile")

    for source, destination in plan:
        sync_tree(source, destination, args.dry_run)

    template = repo / "config" / "config.yaml.tpl"
    names = include_names(template)
    if not args.dry_run:
        ensure_private_parts(repo, names)
    template_hash = config_fingerprint(repo, template, names)
    manifest_path = home / "hlj-team" / "install-manifest.json"
    previous_hash = ""
    previous_detected: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
            previous_hash = str(previous.get("config_template_sha256") or "")
            previous_detected = dict(previous.get("detected") or {})
        except (OSError, json.JSONDecodeError, AttributeError, TypeError):
            previous_hash, previous_detected = "", {}
    # A binary that moved (Hermes upgraded, a Node that can start the ZCode CLI
    # was found) has to reach config.yaml as well. A plain re-run used to keep
    # the stale path.
    engines_changed = bool(previous_detected) and any(
        str(previous_detected.get(key) or "") != values[key] for key in ENGINE_KEYS
    )
    template_changed = (previous_hash != template_hash or engines_changed) and (home / "config.yaml").exists()
    if template_changed:
        print("[update] config template, private parts or detected binaries changed; regenerating config.yaml (previous copy kept as .bak)")
    render_config(template, repo, home / "config.yaml", values, args.force or template_changed, args.dry_run)
    write_codex_config(home, settings, args.force, args.dry_run)
    write_zcode_config(home, values, settings, args.force, args.dry_run)

    if not values["HLJ_HERMES_BIN"]:
        print("[warn] no working hermes binary found; run ./install.sh without --skip-hermes")

    if not args.dry_run:
        Path(values["HLJ_REPO_ROOT"]).mkdir(parents=True, exist_ok=True)
        os.chmod(home, 0o700)
        manifest = {
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "repo": str(repo),
            "hermes_home": str(home),
            "detected": values,
            "worker_engine": "zcode" if values["HLJ_ZCODE_BIN"] and values["HLJ_ZCODE_NODE_BIN"] else "codex",
            "config_template_sha256": template_hash,
            "placeholder_parts": placeholder_parts(repo, names),
        }
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(manifest_path, 0o600)
        print(f"[write] {manifest_path}")
        if manifest["placeholder_parts"]:
            print("[warn] example values still in use in " + ", ".join(f"config/private/{name}.yaml" for name in manifest["placeholder_parts"]))
        print(engine_line(manifest["worker_engine"], values["HLJ_CODEX_BIN"], values.get("HLJ_ZCODE_PROBLEM", "")))

    print("\nNext: edit $HERMES_HOME/.env, re-run ./install.sh (to generate worker config), then ./start.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
