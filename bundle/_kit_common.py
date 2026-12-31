#!/usr/bin/env python3
"""Zero-dependency shared helpers for codex-agent-kit scripts and hooks."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
from typing import Any

SESSION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}")


def validate_session_id(
    value: object,
    message: str = "invalid session_id",
    error_cls: type[Exception] = ValueError,
) -> str:
    """Validate a Codex session/thread ID without allowing path traversal."""
    if (
        not isinstance(value, str)
        or not value
        or ".." in value
        or SESSION_ID_RE.fullmatch(value) is None
    ):
        raise error_cls(message)
    return value


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_strict_json(
    data: bytes | str,
    label: str,
    error_cls: type[Exception] = ValueError,
) -> Any:
    """Parse strict UTF-8 JSON, rejecting duplicate keys and NaN/Infinity."""
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise error_cls(f"{label} is not UTF-8: {exc}") from exc
    else:
        text = data

    def reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in pairs:
            if key in out:
                raise error_cls(f"duplicate JSON key in {label}: {key}")
            out[key] = value
        return out

    def reject_constant(value: str) -> None:
        raise error_cls(f"invalid JSON constant in {label}: {value}")

    try:
        return json.loads(
            text,
            object_pairs_hook=reject_duplicates,
            parse_constant=reject_constant,
        )
    except error_cls:
        raise
    except json.JSONDecodeError as exc:
        raise error_cls(f"invalid {label} JSON: {exc.msg}") from exc


def load_sibling_module(
    anchor_file: str | Path,
    module_name: str,
    relative_path: str,
) -> Any:
    """Load a sibling Python module without depending on sys.path[0]."""
    path = (Path(anchor_file).resolve().parent / relative_path).resolve()
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load module {module_name} from {path}")
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module
