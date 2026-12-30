#!/usr/bin/env python3
"""Install the versioned agent kit; preview by default, no third-party dependencies."""
from __future__ import annotations

import argparse
import copy
from datetime import date, datetime, time, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import shlex
import stat
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parent
BUNDLE = ROOT / "bundle"
STATE = ".codex-agent-kit.json"
BEGIN = "<!-- codex-agent-kit:begin -->"
END = "<!-- codex-agent-kit:end -->"
SCOPE_BEGIN = "<!-- codex-delivery-scope:begin -->"
SCOPE_END = "<!-- codex-delivery-scope:end -->"
HELPERS = ("review-workflow.py", "review-contract.py", "review-readonly.sh",
           "run-bounded.py", "work-package-metrics.py", "context-state.py")

# Codex 0.160.1 multi_agent_v2 reports tool_name collaborationspawn_agent.
# Matchers ^Agent$ and ^spawn_agent$ were tested and did not fire (issue #4),
# so they are not installed and are not treated as aliases. Re-test after
# upgrading the host before expanding matchers (baseline docs: 0.166.0).
HOOK_SCRIPT = "hooks/force_fork_turns_none.py"
HOOKS_JSON = "hooks.json"
HOOK_GROUP_STATE = "fork_turns_none"
SPAWN_MATCHER = "^collaborationspawn_agent$"
HOOK_TIMEOUT_SECONDS = 10

# SubagentStart matcher filters agent_type (developers.openai.com/codex/hooks).
REVIEWER_HOOK_SCRIPT = "hooks/reviewer_start_contract.py"
REVIEWER_HOOK_GROUP_STATE = "reviewer_start_contract"
REVIEWER_MATCHER = "^astra_reviewer$"
MODE_SCRIPT = "hooks/astra_mode.py"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_file(path: Path) -> bytes | None:
    # Never follow a destination symlink, including dangling links or parent links.
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError(f"Symlink destination refused: {part}")
    if path.exists():
        if not path.is_file():
            raise ValueError(f"Not a regular file: {path}")
        return path.read_bytes()
    return None


def merge(base: dict, updates: dict) -> None:
    for key, value in updates.items():
        if isinstance(value, dict):
            if key not in base:
                base[key] = {}
            if not isinstance(base[key], dict):
                raise ValueError(f"Expected a TOML table for managed key: {key}")
            merge(base[key], value)
        else:
            base[key] = value


def toml_value(value) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(x) for x in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{toml_value(k)} = {toml_value(v)}"
                                  for k, v in sorted(value.items())) + " }"
    raise ValueError(f"Unsupported TOML value type: {type(value).__name__}")


def dump_toml(data: dict) -> str:
    lines = []

    def table(values, parts):
        if parts:
            lines.append("[" + ".".join(toml_value(p) for p in parts) + "]")
        for key, value in values.items():
            if not isinstance(value, dict):
                lines.append(f"{toml_value(key)} = {toml_value(value)}")
        lines.append("")
        for key, value in values.items():
            if isinstance(value, dict):
                table(value, parts + [key])

    table(data, [])
    text = "\n".join(lines)
    # Compare canonical serialized values, including NaN, which is unequal to itself.
    if toml_value(tomllib.loads(text)) != toml_value(data):
        raise ValueError("TOML round-trip mismatch; no configuration written")
    return text


def hook_command(target: Path, script_rel: str = HOOK_SCRIPT) -> str:
    # `python3` is resolved on the Codex host when the hook runs, as in the
    # documented command examples. Do not freeze the installer interpreter.
    script = (target / script_rel).absolute()
    return "python3 " + shlex.quote(str(script))


def desired_hook_group(target: Path) -> dict:
    # Leave async unset. Background hooks are not allowed to rewrite tool input.
    return {
        "matcher": SPAWN_MATCHER,
        "hooks": [
            {
                "type": "command",
                "command": hook_command(target, HOOK_SCRIPT),
                "timeout": HOOK_TIMEOUT_SECONDS,
                "statusMessage": "Forcing fork_turns=none",
            }
        ],
    }


def desired_reviewer_hook_group(target: Path) -> dict:
    return {
        "matcher": REVIEWER_MATCHER,
        "hooks": [
            {
                "type": "command",
                "command": hook_command(target, REVIEWER_HOOK_SCRIPT),
                "timeout": HOOK_TIMEOUT_SECONDS,
                "statusMessage": "Injecting reviewer first-line contract",
                "additionalContextLimit": 2500,
            }
        ],
    }


def managed_hook_groups(target: Path) -> dict[str, tuple[str, dict]]:
    mode = {"hooks": [{"type": "command", "command": hook_command(target, MODE_SCRIPT),
                       "timeout": HOOK_TIMEOUT_SECONDS,
                       "statusMessage": "Reading Astra scheduling mode"}]}
    return {
        "PreToolUse": (HOOK_GROUP_STATE, desired_hook_group(target)),
        "SubagentStart": (REVIEWER_HOOK_GROUP_STATE, desired_reviewer_hook_group(target)),
        "UserPromptSubmit": ("astra_prompt", mode),
        "SessionStart": ("astra_restore", {**mode, "matcher": "^(resume|compact)$"}),
    }


def canonical_json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def event_hook_entries(hooks_table: object, event_name: str) -> list:
    if not isinstance(hooks_table, dict):
        raise ValueError("Cannot safely merge hooks: hooks value is not a table")
    if event_name not in hooks_table:
        return []
    entries = hooks_table[event_name]
    if not isinstance(entries, list):
        raise ValueError(f"Cannot safely merge hooks: {event_name} is not a list")
    return entries


def same_hook_path(argument: str, script: str) -> bool:
    if not os.path.isabs(argument):
        return False
    if os.path.realpath(argument) == os.path.realpath(script):
        return True
    try:
        return os.path.samefile(argument, script)
    except OSError:
        return False


def matches_hook_handler(item: object, desired: dict, prior_hash: str | None,
                         event_label: str) -> bool:
    if not isinstance(item, dict):
        return False
    handler = desired["hooks"][0]
    command = item.get("command")
    if command == handler["command"]:
        return True
    if not isinstance(command, str):
        command = ""
    try:
        words = shlex.split(command)
    except ValueError:
        words = []
    script = shlex.split(handler["command"])[1]
    # Only claim shell text that round-trips to a quoted, single argv invocation.
    if (len(words) >= 2 and command == shlex.join(words) and same_hook_path(words[-1], script)
            and words[0] == "python3"
            and all(word == "--" or re.fullmatch(r"-[bBdEIOPqRsSuvx]+", word) for word in words[1:-1])):
        return True
    # User wrappers can execute extra commands. Never replace these automatically.
    script_name = re.escape(Path(script).name)
    if ((prior_hash and item.get("statusMessage") == handler["statusMessage"])
            or any(same_hook_path(word, script) for word in words)
            or re.search(rf"(?<![\w.-]){script_name}(?![\w.-])", command)):
        raise ValueError(f"Cannot identify previous {event_label} command; reconcile manually")
    return False


def managed_indexes(groups: list, desired: dict, prior_hash: str | None,
                    event_label: str) -> list[int]:
    indexes = []
    for index, group in enumerate(groups):
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            continue
        if prior_hash and digest(canonical_json(group)) == prior_hash:
            indexes.append(index)
        elif any(matches_hook_handler(item, desired, prior_hash, event_label)
                 for item in group["hooks"]):
            indexes.append(index)
    return indexes


def default_hook_source(inline: dict, document: dict | None) -> str:
    # Event handlers are arrays. Trust settings and descriptive metadata are not.
    if document and document.get("hooks"):
        return HOOKS_JSON
    return "config.toml" if any(isinstance(value, list) for value in inline.values()) else HOOKS_JSON


def pre_tool_use_entries(hooks_table: object) -> list:
    return event_hook_entries(hooks_table, "PreToolUse")


def reconcile_managed_event(entries: list, group: dict, prior_hash: str | None,
                            overwrite_local: bool, event_label: str) -> list | None:
    """Return a new event list, or None when the on-disk group already matches."""
    indexes = managed_indexes(entries, group, prior_hash, event_label)
    if len(indexes) > 1:
        raise ValueError(
            f"Cannot safely merge hooks: multiple managed {event_label} entries; "
            "reconcile manually")
    if not indexes:
        if prior_hash and not overwrite_local:
            raise ValueError(
                f"Local edit detected: managed {event_label} hook removed; "
                "commit it to the repository first, or use --overwrite-local with --apply "
                "(backup retained)")
        return [*entries, group]
    current = entries[indexes[0]]
    if len(current["hooks"]) != 1:
        # Replacing the group would drop the user's other handlers, including with --overwrite-local.
        raise ValueError(
            "Cannot safely merge hooks: managed command shares a matcher group with other "
            "handlers; reconcile manually")
    if canonical_json(current) == canonical_json(group):
        return None
    if prior_hash == digest(canonical_json(current)) or overwrite_local:
        updated = list(entries)
        updated[indexes[0]] = group
        return updated
    raise ValueError(
        f"Local edit detected: managed {event_label} hook; "
        "commit it to the repository first, or use --overwrite-local with --apply "
        "(backup retained)")


def load_hooks_document(raw: bytes | None) -> dict | None:
    if raw is None:
        return None
    try:
        document = json.loads(raw)
    except (json.JSONDecodeError, UnicodeError):
        raise ValueError("Invalid hooks.json; no installation performed")
    if not isinstance(document, dict):
        raise ValueError("Cannot safely merge hooks: hooks.json must be a JSON object")
    if "hooks" in document and not isinstance(document["hooks"], dict):
        raise ValueError("Cannot safely merge hooks: hooks.json hooks value is not an object")
    if isinstance(document.get("hooks"), dict):
        pre_tool_use_entries(document["hooks"])
        event_hook_entries(document["hooks"], "SubagentStart")
    return document


def prior_hook_hash(previous: dict, state_key: str = HOOK_GROUP_STATE) -> str | None:
    stored = previous.get("hook_groups", {})
    if not isinstance(stored, dict):
        raise ValueError("Invalid installer state; no installation performed")
    if state_key not in stored:
        return None
    value = stored[state_key]
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("Invalid installer state; no installation performed")
    return value


def plan_hook_installation(target: Path, merged_config: dict, capture,
                           previous: dict, overwrite_local: bool) -> tuple[bytes | None, dict | None]:
    """Choose one hook file and merge this kit's managed hook groups into it.

    Merges the delegation guards and per-session scheduling hooks. Codex
    loads hooks.json and inline [hooks] together and warns when a single layer
    has both. Prefer hooks.json for a layer that does not already have hook
    config. If inline [hooks] is already the only source, merge there so this
    install does not create the second source. If a managed command already
    lives in one of the two files, keep editing that file. Never delete or
    relocate user hooks. A mixed matcher group is refused even with
    --overwrite-local, because replacing it would drop the other handlers.
    """
    groups = {event: (group, prior_hook_hash(previous, key))
              for event, (key, group) in managed_hook_groups(target).items()}
    raw = capture(HOOKS_JSON)
    document = load_hooks_document(raw)
    toml_hooks = merged_config.get("hooks", {})
    if not isinstance(toml_hooks, dict):
        raise ValueError("Cannot safely merge hooks: config.toml hooks value is not a table")
    json_hooks = document.get("hooks", {}) if document is not None else {}

    def any_managed_hits(hooks_table: dict) -> bool:
        return any(managed_indexes(event_hook_entries(hooks_table, event), group, prior, event)
                   for event, (group, prior) in groups.items())

    json_has = any_managed_hits(json_hooks)
    toml_has = any_managed_hits(toml_hooks)
    if json_has and toml_has:
        raise ValueError(
            "Cannot safely merge hooks: managed entry exists in both hooks.json and config.toml; "
            "reconcile manually")
    if json_has:
        destination = HOOKS_JSON
    elif toml_has:
        destination = "config.toml"
    else:
        destination = default_hook_source(toml_hooks, document)

    def apply_managed(hooks: dict) -> bool:
        changed = False
        for event, (group, prior) in groups.items():
            updated = reconcile_managed_event(
                event_hook_entries(hooks, event), group, prior, overwrite_local, event)
            if updated is not None:
                hooks[event] = updated
                changed = True
        return changed

    hooks_json_bytes = raw
    hooked_config = None
    if destination == HOOKS_JSON:
        base = copy.deepcopy(document) if document is not None else {}
        hooks = base.get("hooks")
        if not isinstance(hooks, dict):
            hooks = {}
            base["hooks"] = hooks
        if apply_managed(hooks):
            hooks_json_bytes = (json.dumps(base, indent=2, ensure_ascii=False) + "\n").encode()
    else:
        hooked_config = copy.deepcopy(merged_config)
        hooks = hooked_config.get("hooks")
        if not isinstance(hooks, dict):
            hooks = {}
            hooked_config["hooks"] = hooks
        if not apply_managed(hooks):
            hooked_config = None
    return hooks_json_bytes, hooked_config


def instruction_block(text: str, begin: str, end: str) -> str | None:
    if begin not in text and end not in text:
        return None
    if text.count(begin) != 1 or text.count(end) != 1 or text.index(begin) > text.index(end):
        raise ValueError("Malformed managed instruction block; reconcile manually")
    return text[text.index(begin):text.index(end) + len(end)]


def delivery_scope_text() -> str:
    body = (BUNDLE / "delivery-scope.md").read_text(encoding="utf-8").strip()
    if not body or any(marker in body for marker in (BEGIN, END, SCOPE_BEGIN, SCOPE_END)):
        raise ValueError("Invalid delivery scope template")
    return f"{SCOPE_BEGIN}\n{body}\n{SCOPE_END}"


def instruction_text(old: str, target: Path, *, scope: str | None = None,
                     prior_scope_hash: str | None = None, overwrite_local: bool = False) -> str:
    block = (f"{BEGIN}\n## Native Codex delegation\n\n"
             "以本轮 Hook 提供的 Astra 模式为准，默认 ON。OFF 时跳过本段委派规则，按 Codex 原生方式调度。"
             "单独发送 astra on、astra off、astra status 时只报告本轮 Hook 确认的结果，"
             "没有本轮确认则提示检查 /hooks，不能根据历史推断成功。\n\n"
             "ON 时明确要求 Codex Root 在大范围探索前、实现及验证开始前判断分工。遵守用户、项目和宿主限制。"
             "有可独立交付的任务，且并行能减少等待或隔离大量探索上下文、收益超过交接成本时，必须委派对应子代理："
             "精确定位用 `astra_locator`，跨文件探索用 `astra_explorer`，机械修改用 `astra_worker_fast`，"
             "有边界的实现用 `astra_worker`，确定性验证用 `astra_validator`，多阶段验证用 `astra_validator_complex`。"
             "客户界面、解释性报告首次可用时，在整包审查前用 `astra_evaluator` 无提示试用。相同条件修复连续失败两次先停派，按执行协议接管。"
             "简单任务、强依赖当前上下文或写入冲突时由 Root 处理，保持唯一写入者。先打通用户入口，共用验收的步骤合并。按执行协议分流：局部纯展示且语义不变可直接验证；行为、数据语义、风险不明或指定必审时另派独立 `astra_reviewer`。\n\n"
             f"ON 时 Root 在首次委派、实施、验证或独立审查前，读取 `{target}/astra-planner.md`，"
             "按入口只读取本轮所需的专项协议，并使用 `astra_*` 角色；当前上下文已有时复用。协议变化或上下文压缩丢失关键规则时补读。"
             "普通问答不触发完整委派流程。子 agent 不读该协议，按 Root 的自包含 TaskSpec 执行。"
             "目标项目的 AGENTS.md 提供项目约束。\n"
             f"{END}")
    # Scope applies even when delegation is off. Keep these as independent siblings.
    delegation = instruction_block(old, BEGIN, END)
    current = instruction_block(old, SCOPE_BEGIN, SCOPE_END)
    if current and delegation and (BEGIN in current or SCOPE_BEGIN in delegation):
        raise ValueError("Overlapping managed instruction blocks; reconcile manually")
    scope = scope if scope is not None else delivery_scope_text()
    if current is None:
        if prior_scope_hash is not None and old.strip():
            raise ValueError("Managed delivery scope markers missing; reconcile manually")
        block = scope + "\n\n" + block
    elif current != scope:
        if not overwrite_local and digest(current.encode()) != prior_scope_hash:
            raise ValueError("Local edit detected in delivery scope; reconcile manually "
                             "or use --overwrite-local with --apply (backup retained)")
        old = old.replace(current, scope, 1)
    if delegation:
        return old.replace(delegation, block, 1)
    return old + ("\n\n" if old else "") + block + "\n"


CONTEXT_HOOK_MARKER = "codex-agent-kit: context recovery"


def context_hooks(document: dict, registration: dict | None, previous: dict,
                  overwrite: bool) -> bool:
    if not isinstance(document, dict) or not isinstance(document.get("hooks", {}), dict):
        raise ValueError("Invalid hooks document")
    before = copy.deepcopy(document)
    hooks = document.setdefault("hooks", {})
    groups = hooks.get("SessionStart", [])
    if not isinstance(groups, list):
        raise ValueError("Invalid SessionStart hooks")
    found = []
    preserved = []
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
            raise ValueError("Invalid hook group")
        remaining = []
        for handler in group["hooks"]:
            if not isinstance(handler, dict):
                raise ValueError("Invalid hook handler")
            if handler.get("statusMessage") == CONTEXT_HOOK_MARKER:
                found.append({**group, "hooks": [handler]})
            else:
                remaining.append(handler)
        if remaining or not group["hooks"]:
            preserved.append({**group, "hooks": remaining})
    if len(found) > 1:
        raise ValueError("Duplicate context recovery handlers; reconcile manually")
    expected = previous.get("registration") if previous.get("enabled") else None
    actual = found[0] if found else None
    if expected is not None and actual != expected and actual != registration and not overwrite:
        raise ValueError("Local edit detected: context recovery hook; use --overwrite-local to replace after backup")
    if expected is None and actual is not None and actual != registration and not overwrite:
        raise ValueError("Local edit detected: conflicting context recovery hook")
    if registration is not None:
        # Keep the original position and group bytes for a true no-op update.
        if actual == registration:
            return False
        preserved.append(registration)
    if "SessionStart" in hooks or registration is not None:
        hooks["SessionStart"] = preserved
    return document != before


def context_hook_command(target: Path) -> str:
    # `python3` is resolved on the Codex host when the hook runs, matching
    # hook_command(). Do not freeze the installer interpreter: --check compares
    # this string by value, and Codex trusts the hook by the hash of its definition.
    script = (target / "context-state.py").absolute()
    return shlex.join(["python3", str(script), "hook"])


def context_registration(target: Path, prior: dict) -> dict:
    # An enabled install keeps the recorded registration, including a legacy
    # absolute interpreter, when context_hooks still finds that handler on disk.
    # Rewriting it would change the hook hash. A fresh enable has no record and
    # gets the portable python3 command above.
    recorded = prior.get("registration") if prior.get("enabled") else None
    if isinstance(recorded, dict):
        return recorded
    return {"matcher": "^(startup|resume|compact)$", "hooks": [{
        "type": "command", "command": context_hook_command(target), "timeout": 10,
        "statusMessage": CONTEXT_HOOK_MARKER, "additionalContextLimit": 5000}]}


def plan(target: Path, overwrite_local: bool = False, skip_instructions: bool = False,
         context_recovery: bool | None = None) -> tuple[dict, dict]:
    desired = {}
    observed = {}

    def capture(rel: str) -> bytes | None:
        # The same bytes must drive both planning and apply's concurrent-edit check.
        if rel not in observed:
            observed[rel] = read_file(target / rel)
        return observed[rel]

    state_bytes = capture(STATE)
    previous = json.loads(state_bytes) if state_bytes is not None else {"version": 1, "files": {}}
    if (not isinstance(previous, dict) or type(previous.get("version")) is not int
            or previous["version"] != 1 or not isinstance(previous.get("files"), dict)
            or any(not isinstance(h, str) or re.fullmatch(r"[0-9a-f]{64}", h) is None
                   for h in previous["files"].values())):
        raise ValueError("Invalid installer state; no installation performed")
    prior_context = previous.get("context_recovery", {})
    if not isinstance(prior_context, dict) or type(prior_context.get("enabled", False)) is not bool:
        raise ValueError("Invalid context recovery installer state; no installation performed")
    context_enabled = prior_context.get("enabled", False) if context_recovery is None else context_recovery
    context_state = {"enabled": context_enabled}
    roles = sorted((BUNDLE / "agents").glob("*.toml"))
    if not roles:
        raise ValueError("Bundle has no roles")
    settings = tomllib.loads((BUNDLE / "config.toml").read_text())
    if "hooks" in settings:
        raise ValueError("Bundle config.toml must not contain hooks; install.py merges managed hooks")
    registrations = settings.setdefault("agents", {})
    for role in roles:
        data = role.read_bytes()
        parsed = tomllib.loads(data.decode())
        if parsed.get("name") != role.stem or not parsed.get("model"):
            raise ValueError(f"Role name/model missing or mismatched: {role.name}")
        rel = f"agents/{role.name}"
        desired[rel] = data
        registrations[role.stem] = {"config_file": f"./{rel}"}
    for name in HELPERS:
        data = (BUNDLE / name).read_bytes()
        if name.endswith(".py"):
            compile(data, name, "exec")
        desired[name] = data
    manifest_name = "protocols/manifest.json"
    manifest_data = (BUNDLE / manifest_name).read_bytes()
    manifest = json.loads(manifest_data)
    protocol_files = manifest.get("files") if isinstance(manifest, dict) else None
    if (not isinstance(manifest, dict) or manifest.get("version") != 1
            or not isinstance(protocol_files, list) or not protocol_files
            or any(not isinstance(name, str) for name in protocol_files)
            or len(protocol_files) != len(set(protocol_files))
            or "astra-planner.md" not in protocol_files):
        raise ValueError("Invalid protocol manifest")
    desired[manifest_name] = manifest_data
    for name in protocol_files:
        parts = name.split("/")
        if name != "astra-planner.md" and not (
                len(parts) == 2 and parts[0] == "protocols"
                and parts[1] not in (".", "..") and parts[1].endswith(".md")
                and "\\" not in name):
            raise ValueError(f"Invalid protocol path: {name}")
        desired[name] = (BUNDLE / name).read_text().replace(
            "@@CODEX_HOME_SHELL@@", shlex.quote(str(target))).replace(
            "@@CODEX_HOME@@", str(target)).encode()

    desired["templates/task-state.json"] = (BUNDLE / "templates/task-state.json").read_bytes()
    for script_rel in (MODE_SCRIPT, HOOK_SCRIPT, REVIEWER_HOOK_SCRIPT):
        hook_script = (BUNDLE / script_rel).read_bytes()
        compile(hook_script, script_rel, "exec")
        desired[script_rel] = hook_script
    for rel, data in desired.items():
        current = capture(rel)
        prior_hash = previous["files"].get(rel)
        if prior_hash and (current is None or digest(current) != prior_hash) and current != data:
            if not overwrite_local:
                raise ValueError(f"Local edit detected: {rel}; commit it to the repository first, "
                                 "or use --overwrite-local with --apply (backup retained)")

    old_config = capture("config.toml") or b""
    parsed_config = tomllib.loads(old_config.decode())
    merged_config = copy.deepcopy(parsed_config)
    merge(merged_config, settings)
    if context_enabled or prior_context.get("enabled", False):
        hook_bytes = capture("hooks.json")
        inline_hooks = merged_config.get("hooks", {})
        json_document = load_hooks_document(hook_bytes) or {}
        if not isinstance(inline_hooks, dict) or not isinstance(json_document, dict):
            raise ValueError("Invalid hooks configuration")
        json_hooks = json_document.get("hooks", {})
        if not isinstance(json_hooks, dict):
            raise ValueError("Invalid hooks document")

        def owns_handler(events):
            groups = events.get("SessionStart", [])
            if not isinstance(groups, list):
                raise ValueError("Invalid SessionStart hooks")
            return any(isinstance(group, dict) and isinstance(group.get("hooks"), list)
                       and any(isinstance(handler, dict) and handler.get("statusMessage") == CONTEXT_HOOK_MARKER
                               for handler in group["hooks"]) for group in groups)

        owners = [name for name, events in (("config.toml", inline_hooks), ("hooks.json", json_hooks))
                  if owns_handler(events)]
        if len(owners) > 1:
            raise ValueError("Duplicate context recovery handlers in both hook sources; reconcile manually")
        if prior_context.get("enabled"):
            source = prior_context.get("source")
            if source not in ("config.toml", "hooks.json") or (owners and owners[0] != source):
                raise ValueError("Context recovery hook source changed; reconcile the previous registration first")
        else:
            source = owners[0] if owners else default_hook_source(inline_hooks, json_document)
        inline = source == "config.toml"
        document = {"hooks": inline_hooks} if inline else json_document
        registration = context_registration(target, prior_context)
        changed = context_hooks(document, registration if context_enabled else None,
                                prior_context, overwrite_local)
        if inline:
            merged_config["hooks"] = document["hooks"]
        elif changed or hook_bytes is not None:
            desired["hooks.json"] = ((json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()
                                     if changed else hook_bytes)
        if context_enabled:
            merged_config.setdefault("features", {})["hooks"] = True
            context_state.update(source=source, registration=registration)
    # Merge into the context hook's planned document, retaining the original
    # capture for apply's concurrent-edit checks. Both modules share these files.
    def capture_planned(rel: str) -> bytes | None:
        return desired[rel] if rel in desired else capture(rel)

    hooks_json_bytes, hooked_config = plan_hook_installation(
        target, merged_config, capture_planned, previous, overwrite_local)
    if hooked_config is not None:
        merged_config = hooked_config
    if hooks_json_bytes is not None:
        desired[HOOKS_JSON] = hooks_json_bytes
    desired["config.toml"] = (old_config if toml_value(merged_config) == toml_value(parsed_config)
                              else dump_toml(merged_config).encode())

    instruction_name = None
    # The inactive instruction file can still hold an older, unedited template.
    scope_hashes = previous.get("delivery_scope_hashes", {})
    if (not isinstance(scope_hashes, dict)
            or any(key not in ("AGENTS.md", "AGENTS.override.md") or not isinstance(value, str)
                   or re.fullmatch(r"[0-9a-f]{64}", value) is None
                   for key, value in scope_hashes.items())):
        raise ValueError("Invalid delivery scope installer state; no installation performed")
    if not skip_instructions:
        override = capture("AGENTS.override.md")
        instruction_name = "AGENTS.override.md" if override and override.strip() else "AGENTS.md"
        old_instructions = (capture(instruction_name) or b"").decode()
        scope = delivery_scope_text()
        desired[instruction_name] = instruction_text(
            old_instructions, target, scope=scope, prior_scope_hash=scope_hashes.get(instruction_name),
            overwrite_local=overwrite_local).encode()
        scope_hashes[instruction_name] = digest(scope.encode())
    # Shared configuration is tracked by managed registration, not whole-file hashes.
    managed = {rel: digest(data) for rel, data in desired.items()
               if rel not in ("config.toml", "hooks.json", instruction_name)}
    state = {"version": 1, "files": managed, "context_recovery": context_state,
             "hook_groups": {key: digest(canonical_json(group))
                             for key, group in managed_hook_groups(target).values()}}
    if scope_hashes:
        state["delivery_scope_hashes"] = scope_hashes
    desired[STATE] = (json.dumps(state, indent=2) + "\n").encode()
    old = {rel: capture(rel) for rel in desired}
    return desired, old


def mkdir_checked(path: Path, mode: int = 0o700) -> None:
    if path.is_symlink():
        raise ValueError(f"Symlink directory refused: {path}")
    if path.exists():
        if not path.is_dir():
            raise ValueError(f"Not a directory: {path}")
        return
    # Create one level at a time, checking the parent before each mkdir.
    mkdir_checked(path.parent, mode)
    if not path.parent.is_dir():
        raise ValueError(f"Missing parent: {path.parent}")
    path.mkdir(mode=mode)


def atomic_write(path: Path, data: bytes, mode: int) -> None:
    read_file(path)
    mkdir_checked(path.parent)
    fd, name = tempfile.mkstemp(prefix=".agent-kit-", dir=path.parent)
    staged = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        staged.chmod(mode)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def apply(target: Path, desired: dict, old: dict) -> Path | None:
    changes = {rel: data for rel, data in desired.items() if data != old[rel]}
    if not changes:
        return None
    mkdir_checked(target)
    backup_parent = target / "backups"
    mkdir_checked(backup_parent)
    backup = backup_parent / datetime.now(timezone.utc).strftime("codex-agent-kit-%Y%m%dT%H%M%S%fZ")
    backup.mkdir(mode=0o700)
    modes = {rel: stat.S_IMODE((target / rel).stat().st_mode)
             if old[rel] is not None else 0o600 for rel in changes}
    # All backups complete before the first destination write. Backups may contain private config.
    for rel in changes:
        if old[rel] is not None:
            atomic_write(backup / rel, old[rel], 0o600)
    manifest = {rel: {"before": digest(old[rel]) if old[rel] is not None else None,
                      "after": digest(changes[rel]), "mode": modes[rel]} for rel in changes}
    atomic_write(backup / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode(), 0o600)
    written = []
    try:
        for rel, data in changes.items():
            destination = target / rel
            if read_file(destination) != old[rel]:
                raise ValueError(f"Concurrent edit detected: {rel}")
            atomic_write(destination, data, modes[rel])
            written.append(rel)
        if any(read_file(target / rel) != data for rel, data in desired.items()):
            raise ValueError("Post-install verification failed")
    except Exception:
        for rel in reversed(written):
            try:
                if read_file(target / rel) != changes[rel]:
                    print(f"Preserved concurrent edit: {rel}", file=sys.stderr)
                elif old[rel] is None:
                    (target / rel).unlink()
                else:
                    atomic_write(target / rel, old[rel], modes[rel])
            except (OSError, ValueError) as recovery_error:
                print(f"Could not restore {rel}: {recovery_error}", file=sys.stderr)
        print(f"Installation failed; recovery backup: {backup}", file=sys.stderr)
        raise
    return backup


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--apply", action="store_true", help="write changes after preflight and backup")
    group.add_argument("--check", action="store_true", help="exit 1 if installation needs updating")
    parser.add_argument("--target", type=Path, help="default: CODEX_HOME or ~/.codex")
    parser.add_argument("--overwrite-local", action="store_true", help="replace edited managed files after backup")
    parser.add_argument("--skip-instructions", action="store_true", help="leave global instructions untouched; maintain the planner entry yourself")
    context = parser.add_mutually_exclusive_group()
    context.add_argument("--with-context-recovery", dest="context_recovery", action="store_const", const=True,
                         help="enable task-state recovery hooks; future updates remember this choice")
    context.add_argument("--without-context-recovery", dest="context_recovery", action="store_const", const=False,
                         help="remove only the kit recovery hook, retaining scripts and task data")
    parser.set_defaults(context_recovery=None)
    args = parser.parse_args()
    target = (args.target or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")).expanduser().absolute()
    if "\n" in str(target) or "\r" in str(target):
        parser.error("Target path cannot contain newlines")
    try:
        desired, old = plan(target, args.overwrite_local, args.skip_instructions, args.context_recovery)
        changed = [rel for rel in desired if desired[rel] != old[rel]]
        print(f"Target: {target}")
        if args.skip_instructions:
            print("Global instruction entry excluded; maintain the astra-planner.md entry yourself.")
        for rel in changed:
            print(f"{'UPDATE' if old[rel] is not None else 'CREATE'} {rel}")
        if json.loads(desired[STATE])["context_recovery"]["enabled"]:
            print("Context recovery: ENABLED; runtime hook trust and event execution: NOT CHECKED (review /hooks in Codex)")
        if args.check:
            print(f"{'CHECK FAIL' if changed else 'CHECK PASS'}: {len(changed)} files need updating")
            return 1 if changed else 0
        if not args.apply:
            print(f"PREVIEW: {len(changed)} files would change. Run with --apply to install.")
            return 0
        backup = apply(target, desired, old)
        print(f"APPLY PASS: {len(changed)} files changed and read back")
        if backup:
            print(f"Backup: {backup}")
        print("Review and trust hooks/astra_mode.py for UserPromptSubmit and SessionStart in /hooks.")
        print("Start a new Codex session to verify role loading and model access on this machine.")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        # Do not print config contents or TOML parser context, which can contain secrets.
        message = "Invalid TOML; no installation performed" if isinstance(error, tomllib.TOMLDecodeError) else str(error)
        print(f"ERROR: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
