#!/usr/bin/env python3
"""Prepare a home directory for the pipeline: .env, engine configuration, install manifest.

Idempotent and safe to re-run:

* .env is created from .env.example, or completed with the keys it lacks. Existing
  lines are never touched;
* machine-specific binary paths are detected and verified here, never committed;
* Worker engine files (ZCode provider configuration, Codex config) are generated;
* no secret is printed.

The code always runs from this repository, so nothing is copied out of it. What
lives under the home is data: settings, the engines' own state, tasks and logs.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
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
)
ENGINE_KEYS = ("HLJ_ZCODE_BIN", "HLJ_ZCODE_NODE_BIN", "HLJ_CODEX_BIN")
# The desktop ZCode keeps its model settings here; the Worker runs its own isolated copy.
DESKTOP_PROVIDER_FILE = Path.home() / ".zcode" / "v2" / "provider_config.json"
DEFAULT_PROVIDER_ID = "bigmodel-api"


def load_dotenv(path: Path) -> dict[str, str]:
    """Every key of a .env file; the first definition of a key wins, as the Worker and the launcher read it."""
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
        values.setdefault(key.strip(), value)
    return values


def env_key(raw: str) -> str:
    line = raw.strip()
    if not line or line.startswith("#"):
        return ""
    if line.startswith("export "):
        line = line[len("export "):]
    return line.partition("=")[0].strip()


def add_missing_env(example: Path, env_file: Path, dry_run: bool) -> list[str]:
    """Append every key of .env.example that .env does not define yet. Existing lines are never touched."""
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
            handle.write("\n# ---- HLJ Worker (from .env.example; fill in the empty values) ----\n")
            handle.write("\n".join(block).rstrip() + "\n")
        os.chmod(env_file, 0o600)
        print(f"[update] {env_file}: added {', '.join(added)}")
    return added


def adopt_env(example: Path, old_home: Path, home: Path, dry_run: bool) -> list[str]:
    """Bring over what an older home set for the keys this repository reads.

    Only keys named in .env.example travel. A value set here by hand stays; what still
    reads as the template's default, or is empty, gives way to the older home's value.
    The old home is only read. Key names are reported, never values.

    A value is written into the line that already names its key. The Worker and the
    launcher read the first definition of a key, so a value appended after the
    template's empty line would never be seen.
    """
    old_values = load_dotenv(old_home / ".env")
    env_file = home / ".env"
    template_lines = example.read_text(encoding="utf-8", errors="replace").splitlines()
    lines = env_file.read_text(encoding="utf-8", errors="replace").splitlines() if env_file.is_file() else []

    def first_definitions(source: list[str]) -> dict[str, str]:
        values: dict[str, str] = {}
        for line in source:
            key = env_key(line)
            if key:
                values.setdefault(key, line.partition("=")[2].strip())
        return values

    template = first_definitions(template_lines)
    first = first_definitions(lines)
    # A quoted default and its bare form are the same value to every reader.
    def same(left: str, right: str) -> bool:
        return left.strip().strip("'\"") == right.strip().strip("'\"")

    adopted = {
        key: old_values[key]
        for key in template
        if old_values.get(key, "") and not same(old_values[key], first.get(key, ""))
        and (not first.get(key, "") or same(first[key], template[key]))
    }
    names = list(adopted)
    if dry_run:
        print(f"[dry-run] adopt from {old_home}: {', '.join(names) or '(nothing to adopt)'}")
        return names
    if adopted:
        filled: set[str] = set()
        for index, line in enumerate(lines):
            key = env_key(line)
            if key in adopted and key not in filled:
                filled.add(key)
                lines[index] = f"{key}={adopted[key]}"
        # A key the file does not name yet goes at the end, where it is the first definition.
        lines += [f"{key}={value}" for key, value in adopted.items() if key not in filled]
        env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.chmod(env_file, 0o600)
        print(f"[update] {env_file}: adopted {', '.join(names)} from {old_home}")
    return names


def adopt_history(old_home: Path, home: Path, dry_run: bool) -> int:
    """Copy the task database and the task directories of an older home. Nothing there is changed."""
    old_data, data = old_home / "hlj-team", home / "hlj-team"
    copied = 0
    for name in ("tasks.sqlite3", "tasks.sqlite3-wal", "tasks.sqlite3-shm"):
        source, destination = old_data / name, data / name
        if source.is_file() and not destination.exists():
            copied += 1
            if dry_run:
                print(f"[dry-run] copy {source} -> {destination}")
            else:
                shutil.copy2(source, destination)
                print(f"[copy] {destination.name}")
    old_work = old_data / "work"
    if old_work.is_dir():
        for task_dir in sorted(old_work.iterdir()):
            if task_dir.is_dir() and not (data / "work" / task_dir.name).exists():
                copied += 1
                if dry_run:
                    print(f"[dry-run] copy {task_dir} -> {data / 'work' / task_dir.name}")
                else:
                    shutil.copytree(task_dir, data / "work" / task_dir.name)
                    print(f"[copy] work/{task_dir.name}")
    if not copied:
        print(f"{'[dry-run] ' if dry_run else '[skip] '}task history: {old_home} has none to bring over")
    return copied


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
    result = []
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


def works(command: str, args: list[str]) -> bool:
    if not command:
        return False
    try:
        # Its own process group: a probe that runs out of time may have started
        # children, and they must not keep writing after this function returns.
        process = subprocess.Popen(
            [command, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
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


def first_working(candidates: list[str], args: list[str]) -> str:
    existing = []
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if path.is_file():
            existing.append(str(path))
    for candidate in existing:
        if works(candidate, args):
            return candidate
    return existing[0] if existing else ""


def glob_node() -> list[str]:
    roots = [Path.home() / ".local" / "share" / "zcode-node", Path("/usr/local"), Path("/opt/homebrew")]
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
    # Snapshots a machine already had are used; otherwise they live under the home. Never inside a
    # checkout of this repository: it may be a worktree that goes away, and the manifest would point at nothing.
    repo_root = first_dir(
        env.get("HLJ_REPO_ROOT", ""),
        str(Path.home() / "Documents" / "Codex" / "repos" / "git.hunliji.com"),
        str(Path.home() / "hlj-repos"),
        str(home / "repos"),
    ) or str(home / "repos")
    return {
        "HLJ_REPO_ROOT": repo_root,
        "HLJ_CODEX_BIN": codex,
        "HLJ_ZCODE_BIN": zcode,
        "HLJ_ZCODE_NODE_BIN": node,
        "HLJ_ZCODE_DATA_DIR": str(home / "hlj-team" / "zcode-data"),
        "HLJ_ZCODE_PROBLEM": zcode_problem,
    }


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


def slim_provider(source: dict[str, Any], provider_id: str, model: str, effort: str) -> dict[str, Any] | None:
    """One provider's entry of a desktop ZCode configuration, with the default selection written out.

    The headless CLI has no model flag: it honours the default selection in this file.
    Returns None when the configuration has no such provider.
    """
    config = source.get("config") if isinstance(source, dict) else None
    if not isinstance(config, dict):
        return None
    keep = [
        rule for rule in ((config.get("providerConfigRules") or {}).get("providerRules") or [])
        if isinstance(rule, dict) and rule.get("providerId") == provider_id
    ]
    if not keep:
        return None
    model_rules = config.get("modelConfigRules") or {}
    default = config.get("defaultModelSelection") if isinstance(config.get("defaultModelSelection"), dict) else {}
    models = [str(name) for name in ((keep[0].get("config") or {}).get("personalModelIds") or [])]
    desktop_model = str(default.get("modelId") or "") if default.get("providerId") in (None, provider_id) else ""
    # An explicitly wanted model is used when the provider offers it; otherwise the
    # desktop's own choice for this provider, or its first model.
    chosen = model or desktop_model
    if models and chosen not in models:
        chosen = desktop_model if desktop_model in models else models[0]
    selection: dict[str, Any] = {"providerId": provider_id, "modelId": chosen}
    level = effort or str(((default.get("options") or {}).get("reasoningLevel")) if default.get("providerId") == provider_id else "")
    if level:
        selection["options"] = {"reasoningLevel": level}
    return {
        "schemaVersion": source.get("schemaVersion"),
        "config": {
            "providerOrder": [provider_id],
            "providerConfigRules": {"providerRules": keep},
            "modelConfigRules": {
                "providerModelRules": [rule for rule in (model_rules.get("providerModelRules") or []) if isinstance(rule, dict) and rule.get("providerId") == provider_id],
                "manualProviderModelRules": [rule for rule in (model_rules.get("manualProviderModelRules") or []) if isinstance(rule, dict) and rule.get("providerId") == provider_id],
            },
            "defaultModelSelection": selection,
        },
    }


def adopt_zcode_provider(source: Path, destination: Path, provider_id: str, model: str, effort: str, force: bool, dry_run: bool) -> str:
    """Give the Worker the desktop ZCode's model settings: one provider, one default model.

    The file holds that provider's key, so it is written for this user only.
    Returns a one-line description, or "" when there was nothing to adopt.
    """
    if not source.is_file():
        return ""
    if destination.exists() and not force:
        print(f"[skip] {destination} exists (use --force to regenerate)")
        return "kept"
    try:
        slim = slim_provider(json.loads(source.read_text(encoding="utf-8")), provider_id, model, effort)
    except (OSError, json.JSONDecodeError):
        return ""
    if slim is None:
        return ""
    selection = slim["config"]["defaultModelSelection"]
    detail = f"provider {provider_id}, model {selection['modelId']}" + (f", reasoning {selection['options']['reasoningLevel']}" if selection.get("options") else "")
    if dry_run:
        print(f"[dry-run] write {destination} from the desktop ZCode settings ({detail})")
        return detail
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination.write_text(json.dumps(slim, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(destination, 0o600)
    print(f"[write] {destination} from the desktop ZCode settings ({detail}; holds the provider key, mode 600)")
    return detail


def write_zcode_config(home: Path, values: dict[str, str], env: dict[str, str], force: bool, dry_run: bool) -> None:
    zcode = values.get("HLJ_ZCODE_BIN", "")
    base_url = env.get("HLJ_RELAY_BASE_URL", "").strip()
    key = env.get("GLM_API_KEY", "").strip()
    model = env.get("HLJ_WORKER_MODEL", "glm-5.3").strip() or "glm-5.3"
    if not zcode:
        print("[skip] zcode config: ZCode not detected")
        return
    data_dir = Path(values["HLJ_ZCODE_DATA_DIR"])
    if base_url and not placeholder_relay(base_url, key):
        _write_provider_file(
            data_dir / "provider_config.json",
            provider_id="hlj-relay",
            provider_name="HLJ GLM Relay",
            api_key=key,
            base_url=base_url,
            models=[model, f"{model}-flash"],
            default_model=model,
            force=force,
            dry_run=dry_run,
            label="relay",
        )
    else:
        # No relay of our own: the Worker answers with the same account the desktop ZCode uses.
        adopt_zcode_provider(
            Path(os.environ.get("ZCODE_PROVIDER_SOURCE") or DESKTOP_PROVIDER_FILE).expanduser(),
            data_dir / "provider_config.json",
            env.get("HLJ_ZCODE_PROVIDER_ID", "").strip() or DEFAULT_PROVIDER_ID,
            env.get("HLJ_WORKER_MODEL", "").strip(),
            env.get("HLJ_WORKER_REASONING_EFFORT", "").strip(),
            force,
            dry_run,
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--home", default=os.environ.get("HLJ_HOME", str(Path.home() / ".hlj")))
    parser.add_argument("--force", action="store_true", help="overwrite the generated engine configuration")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--adopt-from", dest="adopt_from", default="", help="an older home: bring its .env values and task history over")
    args = parser.parse_args()

    repo = Path(args.repo).expanduser().resolve()
    home = Path(args.home).expanduser().resolve()
    example = repo / ".env.example"
    env_file = home / ".env"
    old_home = Path(args.adopt_from).expanduser().resolve() if args.adopt_from else None
    if old_home and (old_home == home or not old_home.is_dir()):
        print(f"[refuse] --adopt-from needs a different, existing directory: {old_home}")
        return 1

    def current_settings() -> dict[str, str]:
        return {**load_dotenv(env_file), **{k: v for k, v in os.environ.items() if k.startswith("HLJ_") or k in {"GLM_API_KEY", "DEEPSEEK_API_KEY"}}}

    # A dry run computes everything and writes nothing, not even the home. It follows the real
    # run step by step, on the .env a real run would have at each step.
    settings = current_settings()
    if args.dry_run:
        if env_file.exists():
            if not (example.is_file() and add_missing_env(example, env_file, True)):
                print(f"[dry-run] {env_file} complete")
        else:
            print(f"[dry-run] create {env_file} from .env.example")
            if example.is_file():
                settings = {**load_dotenv(example), **settings}
        if old_home:
            names: list[str] = []
            if example.is_file():
                if env_file.exists():
                    names = adopt_env(example, old_home, home, True)
                else:
                    # The real run creates .env from the template first and adopts into that copy.
                    with tempfile.TemporaryDirectory(prefix="hlj-adopt-preview-") as tmp:
                        shutil.copy2(example, Path(tmp) / ".env")
                        names = adopt_env(example, old_home, Path(tmp).resolve(), True)
            # What would be adopted takes part in the rest of this run, as it does in a real one.
            settings.update({name: value for name, value in load_dotenv(old_home / ".env").items() if name in names})
            adopt_history(old_home, home, True)
        values = detect(repo, home, settings, True)
        write_codex_config(home, settings, args.force, True)
        write_zcode_config(home, values, settings, args.force, True)
        return 0

    home.mkdir(parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    (home / "hlj-team").mkdir(parents=True, exist_ok=True)
    if not env_file.exists():
        if example.is_file():
            shutil.copy2(example, env_file)
            os.chmod(env_file, 0o600)
            print(f"[write] {env_file} (fill in the secrets)")
    elif example.is_file():
        if not add_missing_env(example, env_file, False):
            print(f"[skip] {env_file} exists")
    if old_home:
        if example.is_file():
            adopt_env(example, old_home, home, False)
        adopt_history(old_home, home, False)
    # Values adopted just now take part in this run.
    settings = current_settings()
    values = detect(repo, home, settings, False)

    print(f"HLJ_HOME: {home}")
    for key in PLACEHOLDERS:
        print(f"  {key}={values[key] or '(not found)'}")

    write_codex_config(home, settings, args.force, False)
    write_zcode_config(home, values, settings, args.force, False)

    Path(values["HLJ_REPO_ROOT"]).mkdir(parents=True, exist_ok=True)
    manifest = {
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "repo": str(repo),
        "home": str(home),
        "detected": values,
        "worker_engine": "zcode" if values["HLJ_ZCODE_BIN"] and values["HLJ_ZCODE_NODE_BIN"] else "codex",
    }
    manifest_path = home / "hlj-team" / "install-manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(manifest_path, 0o600)
    print(f"[write] {manifest_path}")
    print(engine_line(manifest["worker_engine"], values["HLJ_CODEX_BIN"], values.get("HLJ_ZCODE_PROBLEM", "")))

    print("\nNext: edit $HLJ_HOME/.env, re-run ./install.sh (to generate the engine configuration), then ./doctor.sh and ./start.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
