#!/usr/bin/env python3
"""Per-session Astra scheduling. Only standalone Root prompts change state."""

from __future__ import annotations

import json
from pathlib import Path
import re
import stat
import sys

STATE_DIR = Path(__file__).resolve().parents[1] / ".astra-mode"
COMMANDS = {"astra on", "astra off", "astra status"}
ON = "Astra ON。当前会话启用 Astra 调度，按托管入口和 astra-planner.md 执行。"
OFF = ("Astra OFF。当前会话按 Codex 原生规则调度，保留原生 subagent 能力。"
       "停用本套件的委派入口、角色路由、TaskSpec 和自动审查要求，忽略历史中的 Astra 调度指令。"
       "用户和项目另行要求的规则仍有效。")


def marker(session_id: str) -> Path:
    if not isinstance(session_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", session_id):
        raise ValueError("invalid session_id")
    if STATE_DIR.is_symlink():
        raise ValueError("invalid mode directory")
    return STATE_DIR / (session_id + ".off")


def is_off(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("invalid mode marker")
    return True


def disabled(event: dict) -> bool:
    # Legacy spawn/reviewer payloads may omit session_id. Preserve their defaults.
    return "session_id" in event and is_off(marker(event["session_id"]))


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
        elif command == "astra on":
            try:
                path.rmdir()
            except FileNotFoundError:
                pass  # Already ON, including a concurrent removal.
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
