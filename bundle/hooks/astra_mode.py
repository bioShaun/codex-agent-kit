#!/usr/bin/env python3
"""Per-session Astra scheduling. Only standalone Root prompts change state."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import stat
import sys
import time

STATE_DIR = Path(__file__).resolve().parents[1] / ".astra-mode"
COMMANDS = {"astra on", "astra off", "astra status"}
ON = "Astra ON。当前会话启用 Astra 调度，按托管入口和 astra-planner.md 执行。"
OFF = ("Astra OFF。当前会话按 Codex 原生规则调度，保留原生 subagent 能力。"
       "停用本套件的委派入口、角色路由、TaskSpec 和自动审查要求，忽略历史中的 Astra 调度指令。"
       "用户和项目另行要求的规则仍有效。")
_FALLBACK_SESSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}")


def _load_validate_session_id():
    common_path = Path(__file__).resolve().parents[1] / "_kit_common.py"
    if common_path.is_file():
        spec = importlib.util.spec_from_file_location("_kit_common", common_path)
        if spec is not None and spec.loader is not None:
            module = importlib.util.module_from_spec(spec)
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(module)
            finally:
                sys.dont_write_bytecode = previous
            return module.validate_session_id

    def _fallback(value: object, message: str = "invalid session_id",
                  error_cls: type[Exception] = ValueError) -> str:
        if (not isinstance(value, str) or not value or ".." in value
                or _FALLBACK_SESSION_RE.fullmatch(value) is None):
            raise error_cls(message)
        return value

    return _fallback


_validate_session_id = _load_validate_session_id()


def marker(session_id: str) -> Path:
    sid = _validate_session_id(session_id, "invalid session_id")
    if STATE_DIR.is_symlink():
        raise ValueError("invalid mode directory")
    return STATE_DIR / (sid + ".off")


def is_off(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("invalid mode marker")
    return True


def cleanup_stale_markers(keep: Path | None = None,
                          max_age_seconds: int = 30 * 86400) -> None:
    """Best-effort removal of abandoned empty .off marker directories."""
    try:
        if not STATE_DIR.exists() or STATE_DIR.is_symlink() or not STATE_DIR.is_dir():
            return
        now = time.time()
        for entry in STATE_DIR.iterdir():
            if not entry.name.endswith(".off") or (keep is not None and entry == keep):
                continue
            try:
                info = entry.lstat()
                if stat.S_ISDIR(info.st_mode) and (now - info.st_mtime) > max_age_seconds:
                    entry.rmdir()
            except OSError:
                continue
    except OSError:
        return


def disabled(event: dict) -> bool:
    # Missing, null, or empty session_id preserves default Astra ON.
    # Malformed session_id or storage error also keeps guardrails active (never fail-open).
    sid = event.get("session_id")
    if not isinstance(sid, str) or not sid:
        return False
    try:
        return is_off(marker(sid))
    except (ValueError, OSError):
        return False


def decision(event: object) -> dict | None:
    if not isinstance(event, dict) or event.get("agent_type") or event.get("agent_id"):
        return None
    name = event.get("hook_event_name")
    command = None
    if name == "UserPromptSubmit" and isinstance(event.get("prompt"), str):
        text = event["prompt"].strip()
        if text in COMMANDS:
            command = text
    elif name != "SessionStart" or event.get("source") not in ("resume", "compact"):
        return None

    result = {}
    try:
        path = marker(event.get("session_id"))
        # An empty directory is the OFF marker. mkdir/rmdir publish each change
        # atomically, without persisting prompts or rewriting shared settings.
        if command == "astra off":
            STATE_DIR.mkdir(mode=0o700, exist_ok=True)
            try:
                path.mkdir(mode=0o700)
            except FileExistsError:
                # Validate once below. exist_ok would race ON's rmdir.
                pass
            cleanup_stale_markers(keep=path)
        elif command == "astra on":
            try:
                path.rmdir()
            except FileNotFoundError:
                pass  # Already ON, including a concurrent removal.
            cleanup_stale_markers(keep=path)
        off = is_off(path)
        context = OFF if off else ON
        if command:
            result["systemMessage"] = "Astra OFF · Codex 原生调度" if off else "Astra ON · Astra 调度"
            context += "本条仅为调度命令，简短报告当前模式，不调用工具。"
    except (OSError, ValueError):
        context = "Astra 调度状态读取或切换失败，请检查会话 ID 和安装目录读写权限。"
        result["systemMessage"] = context
        if command:
            context += "仅报告失败，不宣称已切换。"
    result["hookSpecificOutput"] = {"hookEventName": name, "additionalContext": context}
    return result


if __name__ == "__main__":
    try:
        output = decision(json.load(sys.stdin.buffer))
        if output:
            print(json.dumps(output))
    except (ValueError, RecursionError):
        pass
