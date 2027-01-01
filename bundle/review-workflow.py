#!/usr/bin/env python3
"""Prepare, verify, and receive bounded independent-review packages."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import secrets
import shutil
import stat
import sys
import re
from pathlib import Path
from typing import Any

EXIT_ERROR = 2
REVISION = "3"
LIMITATION = (
    "This helper detects bound-file drift and contract errors; it cannot intercept callers "
    "that bypass it and does not prove host enforcement, reviewer independence, or acceptance."
)
CONTROL_NAMES = ("request.json", "snapshot.json", "brief.md", "spec.json")


class WorkflowError(ValueError):
    def __init__(self, message: str, *, receipt: str | None = None,
                 diagnostics: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.receipt = receipt
        self.diagnostics = diagnostics


STAT_FIELDS = ("dev", "ino", "size", "mtime_ns", "ctime_ns")


def stat_observation(value: os.stat_result) -> dict[str, int]:
    return {name: getattr(value, "st_" + name) for name in STAT_FIELDS}


def stability_diagnostics(operation: str, path: Path,
                          snapshots: dict[str, dict[str, int]]) -> dict[str, Any]:
    names = [name for name in ("pre_open", "path_before", "fd_before", "fd_after", "path_after")
             if name in snapshots]
    differences = {f"{left}_to_{right}": [field for field in STAT_FIELDS
                   if snapshots[left][field] != snapshots[right][field]]
                   for left, right in zip(names, names[1:])}
    return {"kind": "file_stability", "operation": operation, "path": str(path),
            "observations": snapshots,
            "changed_fields": {pair: fields for pair, fields in differences.items() if fields}}


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()


def _load_common():
    path = Path(__file__).resolve().with_name("_kit_common.py")
    if not path.is_file():
        raise WorkflowError(f"missing shared helper: {path}")
    spec = importlib.util.spec_from_file_location("_kit_common", path)
    if spec is None or spec.loader is None:
        raise WorkflowError("cannot load shared helper")
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


_COMMON = _load_common()


def load_json_bytes(data: bytes, label: str) -> Any:
    return _COMMON.load_strict_json(data, label, WorkflowError)


def sibling(name: str) -> Path:
    return Path(__file__).resolve().with_name(name)


def canonical_path(value: str | os.PathLike[str]) -> Path:
    """Resolve an identity path, including existing symlinked parent components."""
    return Path(value).resolve(strict=False)


def regular_bytes(path: Path, label: str) -> bytes:
    try:
        before = path.stat()
    except OSError as exc:
        raise WorkflowError(f"cannot stat {label} {path}: {exc}") from exc
    if not stat.S_ISREG(before.st_mode):
        raise WorkflowError(f"{label} is not a regular file: {path}")
    snapshots = {"pre_open": stat_observation(before)}
    try:
        with path.open("rb") as handle:
            snapshots["fd_before"] = stat_observation(os.fstat(handle.fileno()))
            snapshots["path_before"] = stat_observation(path.stat())
            chunks: list[bytes] = []
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
            snapshots["fd_after"] = stat_observation(os.fstat(handle.fileno()))
        snapshots["path_after"] = stat_observation(path.stat())
    except OSError as exc:
        diagnostics = stability_diagnostics("read", path, snapshots)
        raise WorkflowError(f"cannot read {label} {path}: {exc}", diagnostics=diagnostics) from exc
    diagnostics = stability_diagnostics("read", path, snapshots)
    if diagnostics["changed_fields"]:
        raise WorkflowError(f"{label} changed while being read: {path}", diagnostics=diagnostics)
    return b"".join(chunks)


def file_hash(path: Path, label: str) -> str:
    try:
        before = path.stat()
    except OSError as exc:
        raise WorkflowError(f"cannot stat {label} {path}: {exc}") from exc
    if not stat.S_ISREG(before.st_mode):
        raise WorkflowError(f"{label} is not a regular file: {path}")
    snapshots = {"pre_open": stat_observation(before)}
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            snapshots["fd_before"] = stat_observation(os.fstat(handle.fileno()))
            snapshots["path_before"] = stat_observation(path.stat())
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
            snapshots["fd_after"] = stat_observation(os.fstat(handle.fileno()))
        snapshots["path_after"] = stat_observation(path.stat())
    except OSError as exc:
        diagnostics = stability_diagnostics("hash", path, snapshots)
        raise WorkflowError(f"cannot hash {label} {path}: {exc}", diagnostics=diagnostics) from exc
    diagnostics = stability_diagnostics("hash", path, snapshots)
    if diagnostics["changed_fields"]:
        raise WorkflowError(f"{label} changed while being hashed: {path}", diagnostics=diagnostics)
    return digest.hexdigest()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_contract():
    path = sibling("review-contract.py")
    if not path.is_file():
        raise WorkflowError(f"missing sibling validator: {path}")
    spec = importlib.util.spec_from_file_location("review_contract", path)
    if spec is None or spec.loader is None:
        raise WorkflowError("cannot load sibling validator")
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def protocol_hash() -> str:
    """Bind all policy modules, including the declaration of their membership."""
    manifest_name = "protocols/manifest.json"
    protocol_root = sibling("astra-planner.md").parent
    raw = regular_bytes(protocol_root / manifest_name, "protocol manifest")
    manifest = load_json_bytes(raw, "protocol manifest")
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if (not isinstance(manifest, dict) or manifest.get("version") != 1
            or not isinstance(files, list) or not files
            or any(not isinstance(name, str) for name in files)
            or len(files) != len(set(files)) or "astra-planner.md" not in files):
        raise WorkflowError("invalid protocol manifest")
    hashes = {manifest_name: sha_bytes(raw)}
    for name in files:
        parts = name.split("/")
        if name != "astra-planner.md" and not (
                len(parts) == 2 and parts[0] == "protocols"
                and parts[1] not in (".", "..") and parts[1].endswith(".md")
                and "\\" not in name):
            raise WorkflowError(f"invalid protocol path: {name}")
        hashes[name] = file_hash(protocol_root / name, f"protocol module {name}")
    return sha_bytes(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode())


def current_revisions() -> dict[str, str]:
    dependencies = {
        name: file_hash(sibling(name), "validator dependency")
        for name in ("review-contract.py", "_kit_common.py")
    }
    return {
        "protocol_sha256": protocol_hash(),
        "helper_sha256": file_hash(Path(__file__).resolve(), "workflow helper"),
        "helper_revision": REVISION,
        "dependency_sha256": sha_bytes(json_bytes(dependencies)),
    }


def resolve_input(value: Any, base: Path, label: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise WorkflowError(f"{label} must be a nonempty path string")
    path = Path(value)
    if not path.is_absolute():
        path = base / path
    return Path(os.path.abspath(path))


def path_list(value: Any, base: Path, label: str, nonempty: bool = True) -> list[Path]:
    if not isinstance(value, list) or (nonempty and not value):
        raise WorkflowError(f"{label} must be {'a nonempty ' if nonempty else ''}list")
    paths = [resolve_input(item, base, f"{label}[{i}]") for i, item in enumerate(value)]
    seen: dict[str, Path] = {}
    for path in paths:
        canonical = os.path.realpath(path)
        if canonical in seen:
            raise WorkflowError(f"ambiguous {label} aliases: {seen[canonical]} and {path}")
        seen[canonical] = path
    return paths


def require_regular(paths: list[Path], label: str) -> None:
    for path in paths:
        try:
            mode = path.stat().st_mode
        except OSError as exc:
            raise WorkflowError(f"cannot stat {label} {path}: {exc}") from exc
        if not stat.S_ISREG(mode):
            raise WorkflowError(f"{label} is not a regular file: {path}")


def member(path: Path, paths: list[Path]) -> bool:
    target = os.path.realpath(path)
    return any(os.path.realpath(item) == target for item in paths)


def validate_budget(value: Any, strict: bool) -> dict[str, Any] | None:
    if not strict:
        if value is not None:
            raise WorkflowError("budget is only valid for strict isolation")
        return None
    if not isinstance(value, dict) or set(value) != {"timeout_seconds", "review_seconds", "reason"}:
        raise WorkflowError("strict isolation requires budget with exactly timeout_seconds, review_seconds, reason")
    timeout, review, reason = value["timeout_seconds"], value["review_seconds"], value["reason"]
    if type(timeout) is not int or not 0 < timeout <= 86400:
        raise WorkflowError("budget.timeout_seconds must be an integer from 1 through 86400")
    if type(review) is not int or review <= 0 or review >= timeout or timeout - review < 60:
        raise WorkflowError("budget.review_seconds must be positive and leave at least 60 seconds parent reserve")
    if not isinstance(reason, str) or not reason.strip():
        raise WorkflowError("budget.reason must be a nonempty string")
    return dict(value)


def repair_route(owner: str, failed_fixes: int, stop_triggered: bool,
                 unresolved_previews: int, stalled_reviews: int) -> dict[str, Any]:
    if min(failed_fixes, unresolved_previews, stalled_reviews) < 0:
        raise WorkflowError('repair, preview and review counts must be nonnegative')
    if stop_triggered or unresolved_previews >= 2 or (owner == 'root' and failed_fixes >= 2):
        action = 'replan'
    elif failed_fixes >= 2:
        action = 'root_takeover'
    elif stalled_reviews >= 2:
        action = 'check_outcome'
    else:
        action = 'retry'
    return {'action': action, 'retry_allowed': action == 'retry', 'host_enforcement': False}


def required_text(record, key, label):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise WorkflowError(f'{label}.{key} must be nonempty text')
    return value.strip()


def passed_review(receipt: Path, *, current_package: Path | None = None):
    """Replay a preserved verdict. Only a new action needs live source checks."""
    receipt = canonical_path(receipt)
    package = receipt.parent.parent
    if receipt.parent.name != 'receipts' or not receipt.name.startswith('receipt-'):
        raise WorkflowError('expected a receive receipt directory')
    if current_package is not None and package != canonical_path(current_package):
        raise WorkflowError('receipt belongs to another package')
    meta = load_json_bytes(regular_bytes(receipt / 'receipt.json', 'receipt'), 'receipt')
    if (meta.get('contract_error') is not None or meta.get('receipt') != str(receipt)
            or meta.get('package') != str(package)):
        raise WorkflowError('invalid receipt binding')
    request = trusted_request(package, require_current_revisions=(current_package is not None))
    result = receipt / 'result.original'
    candidate = receipt / 'state.candidate.json'
    if (file_hash(result, 'result') != meta.get('result_sha256') or
            file_hash(candidate, 'state') != meta.get('state_sha256')):
        raise WorkflowError('receipt result or state drift')
    contract = load_contract()
    parsed = contract.parse_result(request, str(result))
    contract.validate_state(request, parsed, str(candidate))
    state = load_json_bytes(regular_bytes(candidate, 'state'), 'state')
    if parsed['review_verdict'] != 'PASS' or state['validation'] != 'PASS':
        raise WorkflowError('review and validation must both PASS')
    if current_package is not None:
        check_package(package)
        if file_hash(Path(meta['state_output']), 'current state') != meta['state_sha256']:
            raise WorkflowError('current state no longer matches receipt')
    return state, load_json_bytes(regular_bytes(package / 'spec.json', 'saved spec'), 'saved spec')


def before_action(args):
    state, spec = passed_review(Path(args.receipt), current_package=Path(args.package))
    if args.action == 'publish' and (state['final_acceptance'] != 'PASS' or not args.authorized):
        raise WorkflowError('publish requires final acceptance PASS and explicit --authorized')
    if state['review_kind'] == 'final' and state['code_review'] not in {'PASS', 'NOT_REQUESTED'}:
        raise WorkflowError('unresolved code review')
    return {'ready': True, 'action': args.action, 'scope_id': state['scope_id'],
            'snapshot_id': state['snapshot_id'], 'stop_when': spec.get('reassessment', {}).get('stop_when'),
            'host_enforcement': False, 'limitations': [LIMITATION]}


def goal_route(spec, *, stop=False, previews=0, stalled=0):
    """Replay one result per goal and repair batch, irrespective of file or thread."""
    rows = spec.get('goal_history') if isinstance(spec, dict) else None
    if not isinstance(rows, list) or not rows:
        raise WorkflowError('goal_history must be a nonempty array of repair outcomes')
    seen, goals = set(), {}
    for row in rows:
        if not isinstance(row, dict):
            raise WorkflowError('invalid goal_history row')
        goal, batch, owner, status, _ = (required_text(row, k, 'goal_history')
                                        for k in ('goal', 'batch', 'owner', 'status', 'evidence'))
        if (goal, batch) in seen:
            raise WorkflowError('duplicate goal_history batch for the same goal')
        seen.add((goal, batch))
        if owner not in ('root', 'worker') or status not in ('initial', 'failed', 'passed', 'pending_review', 'replanned'):
            raise WorkflowError('invalid goal_history owner or status')
        if status == 'initial' and goal in goals:
            raise WorkflowError('initial cannot reset goal_history')
        state = goals.setdefault(goal, dict(failed_fixes=0, total_failures=0, action='retry',
                                            failed_fixes_by_owner={'worker': 0, 'root': 0},
                                            required_owner=None))
        if status == 'replanned' and owner != 'root':
            raise WorkflowError('only root may replan')
        if state['action'] == 'replan' and status != 'replanned':
            raise WorkflowError('replan required before another repair')
        # A retry after Root's first failure is still a Root-only retry.
        if state['required_owner'] == 'root' and owner != 'root':
            raise WorkflowError('root_takeover required before another repair')
        if state['action'] == 'await_review':
            raise WorkflowError('resolve pending_review in the same batch before another repair')
        if status == 'pending_review':
            state.update(status=status, action='await_review')
            continue
        if status == 'passed':
            if 'no_review_reason' in row and 'review_kind' not in spec and 'receipt' not in row:
                required_text(row, 'no_review_reason', 'goal_history')
            else:
                receipt = Path(required_text(row, 'receipt', 'goal_history'))
                if not receipt.is_absolute():
                    raise WorkflowError('goal_history.receipt must be an absolute receipt directory')
                _, reviewed = passed_review(receipt)
                if not any(r['goal'] == goal and r['batch'] == batch and r['owner'] == owner
                           and r['status'] == 'pending_review' for r in reviewed.get('goal_history', [])):
                    raise WorkflowError('receipt does not cover this pending goal, batch and owner')
        counts = state['failed_fixes_by_owner']
        if status == 'failed':
            counts[owner] += 1
            state['total_failures'] += 1
        else:
            counts.update(worker=0, root=0)
            state['required_owner'] = None
        state['failed_fixes'] = counts[owner]
        state['status'] = status
        state['action'] = repair_route(owner, state['failed_fixes'], False, 0, 0)['action']
        if state['action'] == 'root_takeover':
            state['required_owner'] = 'root'
            # Start the Root's takeover budget separately from any earlier repair.
            counts['root'] = 0
    result = repair_route('root', 0, stop, previews, stalled)
    priority = ['retry', 'await_review', 'check_outcome', 'root_takeover', 'replan']
    action = max([result['action']] + [s['action'] for s in goals.values()], key=priority.index)
    return dict(result, action=action, retry_allowed=action == 'retry', goals=goals)


def match_delivery(record, base, version=None):
    expected = required_text(record, 'expected_version', 'delivery')
    if record['kind'] == 'file':
        if version is not None:
            raise WorkflowError('file delivery uses actual bytes, not a supplied version')
        version = file_hash(resolve_input(record['entry'], base, 'delivery.entry'), 'delivery entry')
    if version != expected:
        raise WorkflowError('delivery version mismatch: reopen the actual user entry')


def delivery_status(spec, base, files, required):
    if spec['review_kind'] != 'final' or 'internal_reason' in spec['user_check']:
        if 'delivery' in spec:
            raise WorkflowError('delivery only applies to user-facing final reviews')
        return 'not_applicable'
    record = spec.get('delivery')
    if not isinstance(record, dict) or record.get('kind') not in ('file', 'service'):
        raise WorkflowError('delivery required: kind (file/service), entry, expected_version; see review.md')
    required_text(record, 'entry', 'delivery')
    expected = required_text(record, 'expected_version', 'delivery')
    if record['kind'] == 'file' and (len(expected) != 64 or any(ch not in '0123456789abcdef' for ch in expected)):
        raise WorkflowError('file delivery.expected_version must be a lowercase SHA256')
    if record.get('pending') is True:
        if set(record) != {'kind', 'entry', 'expected_version', 'pending'}:
            raise WorkflowError('pending delivery cannot claim observations')
        return 'pending'
    required_text(record, 'observed', 'delivery')
    proof = resolve_input(record.get('evidence'), base, 'delivery.evidence')
    if not member(proof, files) or not member(proof, required) or not proof.is_file() or not proof.stat().st_size:
        raise WorkflowError('delivery.evidence must be nonempty and frozen in files and required_files')
    match_delivery(record, base, record.get('observed_version'))
    return 'matched'


def verify_delivery(args):
    package = canonical_path(args.package)
    # A release may move staged inputs. Recheck the frozen controls, not the old staging tree.
    request = trusted_request(package)
    spec = load_json_bytes(regular_bytes(package / 'spec.json', 'saved spec'), 'saved spec')
    workflow = load_json_bytes(regular_bytes(package / 'workflow.json', 'workflow'), 'workflow')
    if request['review_kind'] != 'final' or 'delivery' not in spec:
        raise WorkflowError('expected a user-facing final package')
    proof = Path(args.evidence)
    if not proof.is_file() or not proof.stat().st_size:
        raise WorkflowError('reopen the entry and supply nonempty evidence')
    match_delivery(spec['delivery'], Path(workflow['source_spec_path']).parent, args.observed_version)
    return dict(delivery_status='matched', snapshot_id=request['snapshot_id'], acceptance_proof=False,
                evidence_sha256=file_hash(proof, 'delivery evidence'), kind=spec['delivery']['kind'])


def check_user_evidence(spec: dict[str, Any], base: Path, files: list[Path],
                        required: list[Path]) -> None:
    check = spec.get('user_check')
    if not isinstance(check, dict):
        raise WorkflowError('user_check required: scenario, observed, contrast, evidence; see review.md')
    for exception in ('internal_reason', 'blocked'):
        if exception not in check:
            continue
        if len(check) != 1 or not isinstance(check[exception], str) or not check[exception].strip():
            raise WorkflowError(f'user_check.{exception} requires a standalone nonempty reason')
        if exception == 'blocked' and spec['review_kind'] != 'code':
            raise WorkflowError('blocked user check permits code review only')
        return
    for key in ('scenario', 'observed', 'contrast'):
        if not isinstance(check.get(key), str) or not check[key].strip():
            raise WorkflowError(f'user_check.{key} must be nonempty text')
    path = resolve_input(check.get('evidence'), base, 'user_check.evidence')
    if not member(path, files) or not member(path, required):
        raise WorkflowError('user_check.evidence must be in files and required_files')
    if not path.is_file() or not path.stat().st_size:
        raise WorkflowError('user_check.evidence must be a nonempty file')


def prior_returns(spec: dict[str, Any]) -> int:
    # Root supplies the history: package names and scope IDs are not stable across repairs.
    count = spec.get('prior_returns', None if 'prior_findings_file' in spec else 0)
    if type(count) is not int or count < 0:
        raise WorkflowError('prior_returns must be a nonnegative integer; use the last receive count')
    if count and 'prior_findings_file' not in spec:
        raise WorkflowError('corrections require prior_findings_file')
    user_check = spec.get('user_check')
    if 'goal_history' in spec or (count >= 2 and isinstance(user_check, dict) and 'internal_reason' not in user_check):
        route = goal_route(spec)
        if route['action'] not in ('retry', 'await_review'):
            raise WorkflowError(f"goal_history: {route['action']} required before review")
        if spec['review_kind'] == 'final' and any(g['status'] not in ('passed', 'pending_review') for g in route['goals'].values()):
            raise WorkflowError('goal_history: unresolved goals require verified closure before final review')
    if count >= 3 or 'reassessment' in spec:
        decision = spec.get('reassessment')
        if not isinstance(decision, dict):
            raise WorkflowError('reassessment required before another correction: goal, remaining, reason, stop_when')
        fields = ['goal', 'remaining', 'reason', 'stop_when']
        if count >= 4:
            fields.append('previous_stop')
        if count >= 5:
            fields.extend(['strategy', 'scope_check'])
        for field in fields:
            if not isinstance(decision.get(field), str) or not decision[field].strip():
                raise WorkflowError(f'reassessment.{field} must be nonempty text')
    return count


def correction_action(count: int) -> str:
    if count == 1:
        return '修复前核对共用入口、相邻输入和回归场景。'
    if count == 2:
        return '按用户目标汇总跨字段修正。同一批只计一次，先运行 route --history 草稿.json 判断是否停派。'
    action = '先重评整体目标、剩余任务和继续收益，写明收敛或暂停条件（reassessment: goal, remaining, reason, stop_when）。'
    action += '先核对当前规范输入、承诺兼容范围和生产依赖，未承诺的旧格式先评估明确拒绝。按用户目标跨字段累计，运行 route --history 草稿.json，勿用总退回数。'
    if count >= 4:
        action += '先核对上轮停止条件，记录 previous_stop。'
    if count >= 5:
        action += '先核对改动范围是否超出初始任务边界（scope_check），再比较替代方案、明确拒绝、拆分或回退扩改的代价与弃选理由（strategy）。需等复审的正式计算或发布先运行 before-action。'
    return action


def prepare(args: argparse.Namespace) -> dict[str, Any]:
    revisions = current_revisions()
    if args.protocol_sha256 != revisions["protocol_sha256"]:
        raise WorkflowError("protocol SHA256 token is stale or incorrect; refresh status after reading the current protocol")
    spec_path = canonical_path(args.spec)
    raw_spec = regular_bytes(spec_path, "spec")
    value = load_json_bytes(raw_spec, "spec")
    if not isinstance(value, dict):
        raise WorkflowError("spec must be a JSON object")
    allowed = {"review_kind", "scope_id", "isolation_requirement", "instructions_file", "files",
               "required_files", "baseline_manifest", "prior_findings_file", "validation_evidence", "budget",
               "prior_returns", "reassessment", "user_check", "delivery", "goal_history"}
    unknown = set(value) - allowed
    if unknown:
        raise WorkflowError("unknown spec fields: " + ", ".join(sorted(unknown)))
    for name in ("review_kind", "scope_id", "isolation_requirement", "instructions_file", "files", "required_files"):
        if name not in value:
            raise WorkflowError(f"missing spec field: {name}")
    kind = value["review_kind"]
    isolation = value["isolation_requirement"]
    if kind not in {"code", "final"}:
        raise WorkflowError("review_kind must be code or final")
    if not isinstance(value["scope_id"], str) or not value["scope_id"].strip():
        raise WorkflowError("scope_id must be a nonempty string")
    if isolation not in {"ordinary", "strict"}:
        raise WorkflowError("isolation_requirement must be ordinary or strict")
    budget = validate_budget(value.get("budget"), isolation == "strict")
    returns = prior_returns(value)
    base = spec_path.parent
    files = path_list(value["files"], base, "files")
    required = path_list(value["required_files"], base, "required_files")
    check_user_evidence(value, base, files, required)
    delivery = delivery_status(value, base, files, required)
    instructions = resolve_input(value["instructions_file"], base, "instructions_file")
    file_paths = {os.path.realpath(path) for path in files}
    required_paths = {os.path.realpath(path) for path in required}
    instruction_path = os.path.realpath(instructions)
    if instruction_path not in file_paths:
        files.append(instructions)
        file_paths.add(instruction_path)
    if instruction_path not in required_paths:
        required.append(instructions)
        required_paths.add(instruction_path)
    evidence = path_list(value.get("validation_evidence", []), base, "validation_evidence", False)
    if kind == "final" and not evidence:
        raise WorkflowError("final review requires nonempty validation_evidence")
    prior = resolve_input(value["prior_findings_file"], base, "prior_findings_file") if "prior_findings_file" in value else None
    for label, path in [("validation_evidence", item) for item in evidence] + ([("prior_findings_file", prior)] if prior else []):
        resolved = os.path.realpath(path)
        if resolved not in file_paths or resolved not in required_paths:
            raise WorkflowError(f"{label} must be explicitly included in both files and required_files: {path}")
    omitted = required_paths - file_paths
    if omitted:
        raise WorkflowError(f"required file is omitted from files: {min(omitted)}")
    require_regular(files, "source file")
    require_regular(required, "required file")
    instruction_bytes = regular_bytes(instructions, "instructions_file")
    try:
        instruction_text = instruction_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WorkflowError(f"instructions_file is not UTF-8: {exc}") from exc

    if not instruction_text.strip():
        raise WorkflowError("instructions_file must contain nonempty review instructions")

    baseline_files: dict[str, str] = {}
    baseline_path = None
    baseline_hash = None
    if "baseline_manifest" in value:
        baseline_path = resolve_input(value["baseline_manifest"], base, "baseline_manifest")
        baseline_bytes = regular_bytes(baseline_path, "baseline_manifest")
        baseline_hash = sha_bytes(baseline_bytes)
        baseline = load_json_bytes(baseline_bytes, "baseline_manifest")
        if not isinstance(baseline, dict) or not isinstance(baseline.get("files"), dict):
            raise WorkflowError("baseline_manifest must contain a files object")
        for key, digest in baseline["files"].items():
            if (not isinstance(key, str) or not os.path.isabs(key) or not isinstance(digest, str)
                    or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
                raise WorkflowError("baseline_manifest contains an invalid path or SHA256")
            baseline_files[key] = digest

    raw_output = Path(args.output)
    if raw_output.is_symlink():
        raise WorkflowError(f"output must not be a symlink: {raw_output}")
    output = canonical_path(raw_output)
    if output.exists() or output.is_symlink():
        raise WorkflowError(f"output already exists: {output}")
    if not output.parent.is_dir():
        raise WorkflowError(f"output parent is not a directory: {output.parent}")
    staging = output.parent / f".{output.name}.staging-{os.getpid()}-{secrets.token_hex(4)}"
    try:
        staging.mkdir(mode=0o700)
        (staging / "frozen").mkdir()
        snapshot = {"files": {str(path): (sha_bytes(instruction_bytes) if os.path.realpath(path) == instruction_path
                                          else file_hash(path, "source file")) for path in files}}
        snapshot_data = json_bytes(snapshot)
        snapshot_id = "sha256:" + sha_bytes(snapshot_data)
        current = snapshot["files"]
        added = sorted(set(current) - set(baseline_files))
        removed = sorted(set(baseline_files) - set(current))
        changed = sorted(k for k in set(current) & set(baseline_files) if current[k] != baseline_files[k])
        unchanged = sorted(k for k in set(current) & set(baseline_files) if current[k] == baseline_files[k])
        brief_lines = [
            f"# Review brief: {value['scope_id']}", "",
            f"Review kind: {kind}", f"Isolation: {isolation}",
            f"Frozen files: {len(current)}; required files: {len(required)}.",
            f"Baseline delta: added {len(added)}, changed {len(changed)}, removed {len(removed)}, unchanged {len(unchanged)}.",
        ]
        for label, items in (("Added", added), ("Changed", changed), ("Removed", removed)):
            if items:
                brief_lines += [f"{label}: " + ", ".join(items[:50]) + (f" (+{len(items)-50} more)" if len(items) > 50 else "")]
        if prior:
            brief_lines.append(f"Prior findings: {prior}")
        if evidence:
            brief_lines.append("Validation evidence: " + ", ".join(map(str, evidence)))
        brief_lines += ["", "The delta is navigation only; acceptance still requires hashing every frozen file and reviewing scope semantics.", ""]
        brief_data = "\n".join(brief_lines).encode()
        final_brief = output / "brief.md"
        appendix = (
            "\n\nPrepared review workflow package:\n" + str(output) +
            "\nReview brief: " + str(final_brief) +
            "\nScope is limited to the explicit frozen manifest and required_files. Baseline diff is navigation only; hash every manifest file."
        )
        appendix += (
            "\nRequest changes for verified regressions, unmet requirements or violated invariants,"
            " including material safety or data risks in scope. Unrelated legacy issues and optional"
            " improvements are non-blocking. Missing required evidence is BLOCKED."
        )
        if kind == 'code' and isolation == 'ordinary' and returns and baseline_files:
            appendix += (
                f"\nIncremental focus (only after confirming the same scope, stable interfaces and data"
                f" boundaries, and applicable prior coverage): read {prior}. Check open findings, all"
                " changes including removals, affected paths, regressions and unfinished checks."
                " Verify unchanged evidence still applies. If uncertain, review the full assigned scope."
            )
        else:
            appendix += "\nReview the full assigned scope and all required checks for this review kind."
        if budget:
            appendix += f"\nBudget: total {budget['timeout_seconds']} seconds; reviewer advisory {budget['review_seconds']} seconds; reason: {budget['reason']}."
        appendix += "\nSend this unchanged request to the original neutral review instructions; do not add verdict proposals or current gate outcomes."
        request = {
            "review_kind": kind, "scope_id": value["scope_id"], "snapshot_id": snapshot_id,
            "isolation_requirement": isolation, "instructions": instruction_text + appendix,
            "snapshot_manifest": str(output / "snapshot.json"), "required_files": [str(p) for p in required],
        }
        request_data = json_bytes(request)
        (staging / "snapshot.json").write_bytes(snapshot_data)
        (staging / "brief.md").write_bytes(brief_data)
        (staging / "spec.json").write_bytes(raw_spec)
        (staging / "frozen" / "instructions.bin").write_bytes(instruction_bytes)
        (staging / "request.json").write_bytes(request_data)
        workflow = {
            "schema_version": 1,
            "package_path": str(output),
            "control_sha256": {name: sha_bytes((staging / name).read_bytes()) for name in CONTROL_NAMES},
            "source_spec_path": str(spec_path),
            "source_spec_sha256": sha_bytes(raw_spec),
            "frozen_instructions_sha256": sha_bytes(instruction_bytes),
            "source_instructions_path": str(instructions),
            "baseline_manifest": str(baseline_path) if baseline_path else None,
            "baseline_manifest_sha256": baseline_hash,
            "prior_findings_file": str(prior) if prior else None,
            "validation_evidence": [str(p) for p in evidence],
            "budget": budget,
            **revisions,
        }
        (staging / "workflow.json").write_bytes(json_bytes(workflow))
        # The request deliberately names final package paths; validate against a transient mirror at those names only after publish.
        os.rename(staging, output)
        try:
            load_contract().validate_request(str(output / "request.json"))
        except Exception:
            shutil.rmtree(output, ignore_errors=True)
            raise
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return {"prepared": True, "delivery_status": delivery, "package": str(output), "request_path": str(output / "request.json"),
            "snapshot_id": snapshot_id, "budget": budget, "limitations": [LIMITATION]}


def check_package(package: Path) -> dict[str, Any]:
    package = canonical_path(package)
    if not package.is_dir():
        raise WorkflowError(f"package is not a directory: {package}")
    workflow = load_json_bytes(regular_bytes(package / "workflow.json", "workflow"), "workflow")
    if not isinstance(workflow, dict) or workflow.get("schema_version") != 1:
        raise WorkflowError("unsupported workflow schema")
    revisions = current_revisions()
    for key, actual in revisions.items():
        if workflow.get(key) != actual:
            raise WorkflowError(f"current {key} does not match prepared package")
    if workflow.get("package_path") != str(package):
        raise WorkflowError("package path does not match its binding")
    controls = workflow.get("control_sha256")
    if not isinstance(controls, dict) or set(controls) != set(CONTROL_NAMES):
        raise WorkflowError("workflow control hash set is invalid")
    for name in CONTROL_NAMES:
        if file_hash(package / name, name) != controls[name]:
            raise WorkflowError(f"control file hash mismatch: {name}")
    frozen_spec_bytes = regular_bytes(package / "spec.json", "saved spec")
    source_spec = Path(workflow.get("source_spec_path", ""))
    if sha_bytes(frozen_spec_bytes) != workflow.get("source_spec_sha256"):
        raise WorkflowError("saved spec hash does not match workflow binding")
    if file_hash(source_spec, "source spec") != workflow["source_spec_sha256"]:
        raise WorkflowError("source spec drifted from saved bytes")
    frozen_spec = load_json_bytes(frozen_spec_bytes, "saved spec")
    if not isinstance(frozen_spec, dict):
        raise WorkflowError("saved spec must be an object")
    frozen = package / "frozen" / "instructions.bin"
    if file_hash(frozen, "frozen instructions") != workflow.get("frozen_instructions_sha256"):
        raise WorkflowError("frozen instructions hash mismatch")
    source_instruction = Path(workflow.get("source_instructions_path", ""))
    if file_hash(source_instruction, "source instructions") != workflow["frozen_instructions_sha256"]:
        raise WorkflowError("source instructions drifted from frozen bytes")
    request_path = package / "request.json"
    request = load_contract().validate_request(str(request_path))
    snapshot = load_json_bytes(regular_bytes(package / "snapshot.json", "snapshot"), "snapshot")
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("files"), dict):
        raise WorkflowError("snapshot must contain a files object")
    for name, digest in snapshot["files"].items():
        if not isinstance(name, str) or not os.path.isabs(name) or not isinstance(digest, str):
            raise WorkflowError("snapshot entry is invalid")
        if file_hash(Path(name), "snapshot source") != digest:
            raise WorkflowError(f"snapshot source drift: {name}")
    spec_base = source_spec.parent
    for name in ("review_kind", "scope_id", "isolation_requirement"):
        if request[name] != frozen_spec.get(name):
            raise WorkflowError(f"request {name} does not match saved spec")
    expected_budget = validate_budget(frozen_spec.get("budget"), request["isolation_requirement"] == "strict")
    budget = workflow.get("budget")
    if budget != expected_budget:
        raise WorkflowError("workflow budget does not match saved spec")
    instructions = resolve_input(frozen_spec.get("instructions_file"), spec_base, "instructions_file")
    expected_files = path_list(frozen_spec.get("files"), spec_base, "files")
    expected_required = path_list(frozen_spec.get("required_files"), spec_base, "required_files")
    check_user_evidence(frozen_spec, spec_base, expected_files, expected_required)
    delivery = delivery_status(frozen_spec, spec_base, expected_files, expected_required)
    if not member(instructions, expected_files):
        expected_files.append(instructions)
    if not member(instructions, expected_required):
        expected_required.append(instructions)
    if set(snapshot["files"]) != {str(path) for path in expected_files}:
        raise WorkflowError("snapshot files do not match saved spec files")
    if request["required_files"] != [str(path) for path in expected_required]:
        raise WorkflowError("request required_files do not match saved spec")
    expected_evidence = [str(path) for path in path_list(frozen_spec.get("validation_evidence", []), spec_base,
                                                         "validation_evidence", False)]
    if workflow.get("validation_evidence") != expected_evidence:
        raise WorkflowError("workflow validation_evidence does not match saved spec")
    expected_prior = (str(resolve_input(frozen_spec["prior_findings_file"], spec_base, "prior_findings_file"))
                      if "prior_findings_file" in frozen_spec else None)
    if workflow.get("prior_findings_file") != expected_prior:
        raise WorkflowError("workflow prior_findings_file does not match saved spec")
    expected_baseline = (str(resolve_input(frozen_spec["baseline_manifest"], spec_base, "baseline_manifest"))
                         if "baseline_manifest" in frozen_spec else None)
    if workflow.get("baseline_manifest") != expected_baseline:
        raise WorkflowError("workflow baseline_manifest does not match saved spec")
    if expected_baseline:
        if file_hash(Path(expected_baseline), "baseline_manifest") != workflow.get("baseline_manifest_sha256"):
            raise WorkflowError("baseline_manifest drifted from its workflow binding")
    elif workflow.get("baseline_manifest_sha256") is not None:
        raise WorkflowError("workflow has a baseline hash without a saved baseline")
    return {"ready": True, "schema_valid": True, "request_path": str(request_path), "budget": budget,
            "prior_returns": prior_returns(frozen_spec), "delivery_status": delivery,
            "scope_id": request["scope_id"], "snapshot_id": request["snapshot_id"],
            "review_kind": request["review_kind"], "acceptance_proof": False, "limitations": [LIMITATION]}


def trusted_request(package: Path, *, require_current_revisions: bool = True) -> dict[str, Any]:
    """Load a request after control bindings pass, without assuming source freshness."""
    workflow = load_json_bytes(regular_bytes(package / "workflow.json", "workflow"), "workflow")
    if not isinstance(workflow, dict) or workflow.get("schema_version") != 1:
        raise WorkflowError("unsupported workflow schema")
    if workflow.get("package_path") != str(package):
        raise WorkflowError("package path does not match its binding")
    for key in ("protocol_sha256", "helper_sha256", "dependency_sha256"):
        digest = workflow.get(key)
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise WorkflowError(f"workflow {key} is missing or invalid")
    if not isinstance(workflow.get("helper_revision"), str) or not workflow["helper_revision"].strip():
        raise WorkflowError("workflow helper_revision is missing or invalid")
    if require_current_revisions:
        for key, actual in current_revisions().items():
            if workflow.get(key) != actual:
                raise WorkflowError(f"current {key} does not match prepared package")
    controls = workflow.get("control_sha256")
    if not isinstance(controls, dict) or set(controls) != set(CONTROL_NAMES):
        raise WorkflowError("workflow control hash set is invalid")
    for name in CONTROL_NAMES:
        if file_hash(package / name, name) != controls[name]:
            raise WorkflowError(f"control file hash mismatch: {name}")
    return load_contract().validate_request(str(package / "request.json"))


def safe_state_path(path: Path, package: Path, result: Path) -> None:
    if path.is_symlink():
        raise WorkflowError("state-output must not be a symlink")
    if not path.parent.is_dir():
        raise WorkflowError("state-output parent must be an existing directory")
    target_real = os.path.realpath(path)
    package_real = os.path.realpath(package)
    try:
        common = os.path.commonpath((target_real, package_real))
    except ValueError:
        common = None
    if common == package_real:
        raise WorkflowError("state-output must be outside the review package")
    protected = [package / name for name in (*CONTROL_NAMES, "workflow.json")]
    protected += [package / "frozen" / "instructions.bin", result]
    try:
        snapshot = load_json_bytes((package / "snapshot.json").read_bytes(), "snapshot")
        protected += [Path(p) for p in snapshot.get("files", {})]
    except Exception:
        pass
    try:
        workflow = load_json_bytes((package / "workflow.json").read_bytes(), "workflow")
        for name in ("source_spec_path", "baseline_manifest"):
            value = workflow.get(name)
            if isinstance(value, str) and value:
                protected.append(Path(value))
    except Exception:
        pass
    for item in protected:
        if target_real == os.path.realpath(item):
            raise WorkflowError(f"state-output aliases protected input: {item}")
        if path.exists():
            try:
                if os.path.samefile(path, item):
                    raise WorkflowError(f"state-output hardlinks protected input: {item}")
            except FileNotFoundError:
                pass
    if path.exists() and not path.is_file():
        raise WorkflowError("existing state-output is not a regular file")
    if path.exists() and path.stat().st_nlink > 1:
        raise WorkflowError("existing state-output has multiple hard links")


def atomic_state(path: Path, state: dict[str, Any]) -> None:
    temp = path.parent / f".{path.name}.new-{os.getpid()}-{secrets.token_hex(4)}"
    try:
        temp.write_bytes(json_bytes(state))
        os.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def error_state(request: dict[str, Any], message: str, evidence: list[str], *,
                validation: str, code_review: str) -> dict[str, Any]:
    """Record a receive failure for the requested scope only.

    A code-review contract error sets code_review=BLOCKED and leaves final
    acceptance NOT_REQUESTED. A final-acceptance contract error sets
    final_acceptance=BLOCKED and keeps the caller's existing code review.
    Validation always stays the caller-supplied execution status. The broken
    result is not published as a verdict.
    """
    if validation not in {"PASS", "FAIL", "BLOCKED", "NOT_RUN"}:
        raise WorkflowError("validation has an invalid value")
    if code_review not in {"PASS", "REQUEST_CHANGES", "BLOCKED", "NOT_REQUESTED"}:
        raise WorkflowError("code_review has an invalid value")
    kind = request["review_kind"]
    if kind == "code":
        recorded_code_review = "BLOCKED"
        final_acceptance = "NOT_REQUESTED"
    elif kind == "final":
        recorded_code_review = code_review
        final_acceptance = "BLOCKED"
    else:
        raise WorkflowError("review_kind must be code or final")
    state = {
        "scope_id": request["scope_id"],
        "snapshot_id": request["snapshot_id"],
        "code_review": recorded_code_review,
        "validation": validation,
        "final_acceptance": final_acceptance,
        "review_kind": kind,
        "review_verdict": None,
        "isolation_requirement": request["isolation_requirement"],
        "evidence_refs": [item for item in evidence if item.strip()],
        "contract_error": message,
    }
    expected = {"scope_id", "snapshot_id", "code_review", "validation", "final_acceptance",
                "review_kind", "review_verdict", "isolation_requirement", "evidence_refs", "contract_error"}
    if set(state) != expected or not state["contract_error"] or state["review_verdict"] is not None:
        raise WorkflowError("internal error-state shape violation")
    if state["final_acceptance"] == "PASS" or (kind == "code" and state["code_review"] == "PASS"):
        raise WorkflowError("internal error state contains a PASS claim")
    if kind == "code" and (state["code_review"] != "BLOCKED" or state["final_acceptance"] != "NOT_REQUESTED"):
        raise WorkflowError("internal code-review error state is inconsistent")
    if kind == "final" and state["final_acceptance"] != "BLOCKED":
        raise WorkflowError("internal final-acceptance error state is inconsistent")
    return state


def receive(args: argparse.Namespace) -> dict[str, Any]:
    package = canonical_path(args.package)
    result = canonical_path(args.result)
    state_path = Path(os.path.abspath(args.state_output))
    request = trusted_request(package)
    receipts = package / "receipts"
    if receipts.is_symlink():
        raise WorkflowError("package receipts path must not be a symlink")
    receipts.mkdir(exist_ok=True)
    if not receipts.is_dir():
        raise WorkflowError("package receipts path is not a directory")
    receipt = receipts / f"receipt-{os.getpid()}-{secrets.token_hex(8)}"
    receipt.mkdir()
    metadata: dict[str, Any] = {"package": str(package), "receipt": str(receipt),
                                "input_result_path": str(result),
                                "validation": args.validation, "evidence_refs": args.evidence,
                                "accept_final_requested": args.accept_final, "limitations": [LIMITATION]}
    parsed = None
    try:
        raw = regular_bytes(result, "result")
        preserved = receipt / "result.original"
        preserved.write_bytes(raw)
        metadata.update({"preserved_result_path": str(preserved), "result_sha256": sha_bytes(raw)})
        checked = check_package(package)
        request_path = Path(checked["request_path"])
        safe_state_path(state_path, package, result)
        parsed = load_contract().parse_result(request, str(preserved))
        if request["review_kind"] == "code":
            if args.accept_final:
                raise WorkflowError("code review cannot use --accept-final")
            code_review = parsed["review_verdict"]
            final_acceptance = "NOT_REQUESTED"
        else:
            code_review = args.code_review
            admissible = code_review in {"PASS", "NOT_REQUESTED"}
            final_acceptance = ("PASS" if args.accept_final and parsed["review_verdict"] == "PASS"
                                and args.validation == "PASS" and admissible and args.evidence else
                                ("BLOCKED" if parsed["review_verdict"] != "PASS" or args.accept_final else "NOT_REQUESTED"))
        state = {**parsed, "code_review": code_review, "validation": args.validation,
                 "final_acceptance": final_acceptance, "evidence_refs": args.evidence}
        candidate = receipt / "state.candidate.json"
        candidate.write_bytes(json_bytes(state))
        load_contract().validate_state(request, parsed, str(candidate))
        atomic_state(state_path, state)
        progress = {"prior_returns": checked["prior_returns"], "delivery_status": checked['delivery_status'],
                    'review_verdict': parsed['review_verdict']}
        if checked['delivery_status'] == 'pending':
            progress['delivery_reminder'] = '仅发布前验收。授权发布后运行 verify-delivery 并回读实际入口。'
        if parsed["review_verdict"] == "REQUEST_CHANGES":
            progress["prior_returns"] += 1
            progress["next_action"] = correction_action(progress["prior_returns"])
        metadata.update(progress)
        metadata.update({"request_path": str(request_path), "state_output": str(state_path),
                         "state_sha256": sha_bytes(json_bytes(state)), "contract_error": None})
        (receipt / "receipt.json").write_bytes(json_bytes(metadata))
        return {**progress, "received": True, "state_output": str(state_path), "receipt": str(receipt),
                "final_acceptance": final_acceptance, "acceptance_proof": False, "limitations": [LIMITATION]}
    except Exception as exc:
        metadata["contract_error"] = str(exc)
        diagnostics = getattr(exc, "diagnostics", None)
        if diagnostics is not None:
            metadata["diagnostics"] = diagnostics
        if parsed is not None:
            metadata["parsed_result"] = parsed
        (receipt / "receipt.json").write_bytes(json_bytes(metadata))
        try:
            safe_state_path(state_path, package, result)
            blocked = error_state(request, str(exc), args.evidence,
                                  validation=args.validation, code_review=args.code_review)
            candidate = receipt / "state.error.json"
            candidate.write_bytes(json_bytes(blocked))
            atomic_state(state_path, blocked)
            metadata.update({"blocked_state_written": True, "state_output": str(state_path),
                             "state_sha256": sha_bytes(json_bytes(blocked))})
            (receipt / "receipt.json").write_bytes(json_bytes(metadata))
        except Exception as state_exc:
            metadata["blocked_state_error"] = str(state_exc)
            (receipt / "receipt.json").write_bytes(json_bytes(metadata))
        raise WorkflowError(str(exc), receipt=str(receipt), diagnostics=diagnostics) from exc


def _parse_json_arg(raw: str, label: str) -> Any:
    if raw.startswith("@"):
        path = canonical_path(raw[1:])
        return load_json_bytes(regular_bytes(path, label), label)
    return load_json_bytes(raw.encode("utf-8"), label)


def _series_paths(series_arg: str) -> tuple[Path, Path]:
    raw = Path(series_arg)
    if raw.is_symlink():
        raise WorkflowError(f"series directory must not be a symlink: {raw}")
    series_dir = canonical_path(raw)
    ledger_path = series_dir / "ledger.json"
    if ledger_path.is_symlink():
        raise WorkflowError(f"series ledger must not be a symlink: {ledger_path}")
    return series_dir, ledger_path


def _load_ledger(series_arg: str) -> tuple[Path, Path, dict[str, Any]]:
    series_dir, ledger_path = _series_paths(series_arg)
    ledger = load_json_bytes(regular_bytes(ledger_path, "series ledger"), "series ledger")
    if not isinstance(ledger, dict) or ledger.get("series_version") != 1:
        raise WorkflowError("unsupported series ledger version")
    return series_dir, ledger_path, ledger


def _abs_list(values: list[str], label: str) -> list[str]:
    base = Path.cwd()
    return [str(p) for p in path_list(values, base, label, nonempty=bool(values))]


def _append_unique_path(paths: list[str], extra: str) -> list[str]:
    seen = {os.path.realpath(p) for p in paths}
    if os.path.realpath(extra) not in seen:
        return [*paths, extra]
    return list(paths)


def _upsert_goal_row(history: list[dict[str, Any]], row: dict[str, Any]) -> list[dict[str, Any]]:
    updated = [dict(item) for item in history]
    for index in range(len(updated) - 1, -1, -1):
        item = updated[index]
        if (item.get("goal") == row["goal"] and item.get("batch") == row["batch"]
                and item.get("status") == "pending_review"):
            updated[index] = row
            return updated
    updated.append(row)
    return updated


def series_init(args: argparse.Namespace) -> dict[str, Any]:
    series_dir, ledger_path = _series_paths(args.series_dir)
    if ledger_path.exists():
        raise WorkflowError(f"series ledger already exists: {ledger_path}")
    if series_dir.exists() and not series_dir.is_dir():
        raise WorkflowError(f"series path is not a directory: {series_dir}")
    budget = _parse_json_arg(args.budget, "budget") if args.budget else None
    validate_budget(budget, args.isolation == "strict")
    user_check = _parse_json_arg(args.user_check, "user_check") if args.user_check else None
    delivery = _parse_json_arg(args.delivery, "delivery") if args.delivery else None
    instructions = str(resolve_input(args.instructions_file, Path.cwd(), "instructions_file"))
    ledger: dict[str, Any] = {
        "series_version": 1,
        "scope_id": args.scope_id,
        "review_kind": args.review_kind,
        "isolation_requirement": args.isolation,
        "instructions_file": instructions,
        "files": _abs_list(args.files, "files"),
        "required_files": _abs_list(args.required_files, "required_files"),
        "validation_evidence": _abs_list(args.validation_evidence or [], "validation_evidence"),
        "user_check": user_check,
        "delivery": delivery,
        "budget": budget,
        "prior_returns": 0,
        "goal_history": [],
        "rounds": [],
        "last_package": None,
        "last_receipt": None,
    }
    series_dir.mkdir(parents=True, exist_ok=True)
    atomic_state(ledger_path, ledger)
    return {"initialized": True, "series": str(series_dir), "ledger": str(ledger_path)}


def series_goal(args: argparse.Namespace) -> dict[str, Any]:
    series_dir, ledger_path, ledger = _load_ledger(args.series_dir)
    row: dict[str, Any] = {
        "goal": args.goal,
        "batch": args.batch,
        "owner": args.owner,
        "status": args.status,
        "evidence": args.evidence,
    }
    if args.receipt is not None:
        row["receipt"] = args.receipt
    if args.no_review_reason is not None:
        row["no_review_reason"] = args.no_review_reason
    candidate = _upsert_goal_row(ledger.get("goal_history", []), row)
    route = goal_route({"review_kind": ledger["review_kind"], "goal_history": candidate})
    ledger["goal_history"] = candidate
    atomic_state(ledger_path, ledger)
    return {**route, "series": str(series_dir)}


def series_prepare(args: argparse.Namespace) -> dict[str, Any]:
    series_dir, ledger_path, ledger = _load_ledger(args.series_dir)
    round_num = len(ledger.get("rounds", [])) + 1
    if args.review_kind is not None:
        ledger["review_kind"] = args.review_kind
    if args.isolation is not None:
        ledger["isolation_requirement"] = args.isolation
    if args.instructions_file is not None:
        ledger["instructions_file"] = str(resolve_input(args.instructions_file, Path.cwd(), "instructions_file"))
    if args.files is not None:
        ledger["files"] = _abs_list(args.files, "files")
    if args.required_files is not None:
        ledger["required_files"] = _abs_list(args.required_files, "required_files")
    if args.validation_evidence is not None:
        ledger["validation_evidence"] = _abs_list(args.validation_evidence, "validation_evidence")
    if args.user_check is not None:
        ledger["user_check"] = _parse_json_arg(args.user_check, "user_check")
    if args.delivery is not None:
        ledger["delivery"] = _parse_json_arg(args.delivery, "delivery")
    if args.budget is not None:
        ledger["budget"] = _parse_json_arg(args.budget, "budget")

    files = list(ledger["files"])
    required_files = list(ledger["required_files"])
    prior_findings = None
    if args.prior_findings is not None:
        prior_findings = str(resolve_input(args.prior_findings, Path.cwd(), "prior_findings_file"))
        files = _append_unique_path(files, prior_findings)
        required_files = _append_unique_path(required_files, prior_findings)

    spec: dict[str, Any] = {
        "review_kind": ledger["review_kind"],
        "scope_id": ledger["scope_id"],
        "isolation_requirement": ledger["isolation_requirement"],
        "instructions_file": ledger["instructions_file"],
        "files": files,
        "required_files": required_files,
    }
    if ledger.get("validation_evidence"):
        spec["validation_evidence"] = list(ledger["validation_evidence"])
    if ledger.get("user_check") is not None:
        spec["user_check"] = ledger["user_check"]
    if ledger.get("delivery") is not None:
        spec["delivery"] = ledger["delivery"]
    if ledger.get("budget") is not None:
        spec["budget"] = ledger["budget"]
    if prior_findings is not None:
        spec["prior_findings_file"] = prior_findings
    if ledger.get("prior_returns", 0) > 0 or prior_findings is not None:
        spec["prior_returns"] = ledger.get("prior_returns", 0)
    if args.reassessment is not None:
        spec["reassessment"] = _parse_json_arg(args.reassessment, "reassessment")
    if ledger.get("goal_history"):
        spec["goal_history"] = list(ledger["goal_history"])
    last_pkg = ledger.get("last_package")
    if last_pkg:
        baseline = Path(last_pkg) / "snapshot.json"
        if baseline.is_file():
            spec["baseline_manifest"] = str(baseline)

    spec_path = series_dir / f"round-{round_num}.spec.json"
    output_dir = args.output or str(series_dir / f"round-{round_num}")
    atomic_state(spec_path, spec)
    prepare_args = argparse.Namespace(
        spec=str(spec_path),
        output=output_dir,
        protocol_sha256=args.protocol_sha256,
    )
    prepared = prepare(prepare_args)
    ledger["files"] = files
    ledger["required_files"] = required_files
    ledger["last_package"] = prepared["package"]
    ledger.setdefault("rounds", []).append({
        "round": round_num,
        "package": prepared["package"],
        "spec": str(spec_path),
        "review_kind": spec["review_kind"],
        "snapshot_id": prepared["snapshot_id"],
        "verdict": None,
        "receipt": None,
    })
    atomic_state(ledger_path, ledger)
    return {**prepared, "series": str(series_dir), "round": round_num, "spec": str(spec_path)}


def series_receive(args: argparse.Namespace) -> dict[str, Any]:
    series_dir, ledger_path, ledger = _load_ledger(args.series_dir)
    package = args.package or ledger.get("last_package")
    if not package:
        raise WorkflowError("no prepared package in series; pass --package or run series prepare")
    state_output = args.state_output or str(series_dir / "acceptance.json")
    receive_args = argparse.Namespace(
        package=package,
        result=args.result,
        validation=args.validation,
        code_review=args.code_review,
        evidence=args.evidence,
        accept_final=args.accept_final,
        state_output=state_output,
    )
    received = receive(receive_args)
    ledger["prior_returns"] = received["prior_returns"]
    ledger["last_receipt"] = received["receipt"]
    canonical_pkg = str(canonical_path(package))
    for entry in reversed(ledger.get("rounds", [])):
        if entry.get("package") == canonical_pkg:
            entry["verdict"] = received["review_verdict"]
            entry["receipt"] = received["receipt"]
            break
    if args.resolve_goal is not None:
        target_row = None
        target_index = None
        history = ledger.get("goal_history", [])
        for index in range(len(history) - 1, -1, -1):
            item = history[index]
            if item.get("goal") == args.resolve_goal and item.get("status") == "pending_review":
                target_row = dict(item)
                target_index = index
                break
        if target_row is None or target_index is None:
            raise WorkflowError(f"no pending_review goal_history entry for goal: {args.resolve_goal}")
        verdict = received["review_verdict"]
        if verdict == "PASS" and args.validation == "PASS":
            target_row["status"] = "passed"
            target_row["receipt"] = received["receipt"]
        elif verdict == "REQUEST_CHANGES":
            target_row["status"] = "failed"
            target_row.pop("receipt", None)
        else:
            target_row = None
        if target_row is not None:
            candidate = [dict(item) for item in history]
            candidate[target_index] = target_row
            goal_route({"review_kind": ledger["review_kind"], "goal_history": candidate})
            ledger["goal_history"] = candidate
    atomic_state(ledger_path, ledger)
    return {**received, "series": str(series_dir)}


def series_status(args: argparse.Namespace) -> dict[str, Any]:
    series_dir, _, ledger = _load_ledger(args.series_dir)
    route = None
    if ledger.get("goal_history"):
        route = goal_route({"review_kind": ledger["review_kind"], "goal_history": ledger["goal_history"]})
    return {
        "series": str(series_dir),
        "scope_id": ledger["scope_id"],
        "review_kind": ledger["review_kind"],
        "prior_returns": ledger.get("prior_returns", 0),
        "rounds": ledger.get("rounds", []),
        "last_package": ledger.get("last_package"),
        "last_receipt": ledger.get("last_receipt"),
        "route": route,
    }


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(json.dumps({"ready": False, "contract_error": f"invalid command line: {message}", "limitations": [LIMITATION]}, sort_keys=True))
        raise SystemExit(EXIT_ERROR)


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    p = commands.add_parser('route', help='Check repair routing before retrying one failed acceptance condition')
    p.add_argument('--owner', choices=('worker', 'root'))
    p.add_argument('--failed-fixes', type=int)
    p.add_argument('--history', help='Draft spec containing goal_history')
    p.add_argument('--unresolved-previews', type=int, default=0, help='Consecutive usable versions missing the same user goal')
    p.add_argument('--stalled-reviews', type=int, default=0, help='Consecutive corrections without progress on an unmet user goal')
    p.add_argument('--stop-triggered', action='store_true')
    p = commands.add_parser('before-action', help='Recheck a review prerequisite immediately before compute or publish')
    p.add_argument('package')
    p.add_argument('--receipt', required=True)
    p.add_argument('--action', required=True, choices=('compute', 'publish'))
    p.add_argument('--authorized', action='store_true', help='Root confirms existing publication authorization')
    p = commands.add_parser('verify-delivery', help='Compare the user entry to a frozen release target')
    p.add_argument('package'); p.add_argument('--evidence', required=True); p.add_argument('--observed-version')
    p = commands.add_parser("prepare")
    p.add_argument("--spec", required=True); p.add_argument("--output", required=True); p.add_argument("--protocol-sha256", required=True)
    p = commands.add_parser("check"); p.add_argument("package")
    p = commands.add_parser("receive"); p.add_argument("package"); p.add_argument("--result", required=True)
    p.add_argument("--validation", required=True, choices=("PASS", "FAIL", "BLOCKED", "NOT_RUN"))
    p.add_argument("--code-review", choices=("PASS", "REQUEST_CHANGES", "BLOCKED", "NOT_REQUESTED"), default="NOT_REQUESTED")
    p.add_argument("--evidence", action="append", default=[]); p.add_argument("--accept-final", action="store_true"); p.add_argument("--state-output", required=True)
    series = commands.add_parser("series", help="Manage a stateful multi-round review series ledger")
    series_cmds = series.add_subparsers(dest="series_command", required=True)
    sp = series_cmds.add_parser("init")
    sp.add_argument("series_dir")
    sp.add_argument("--scope-id", required=True)
    sp.add_argument("--review-kind", required=True, choices=("code", "final"))
    sp.add_argument("--isolation", required=True, choices=("ordinary", "strict"))
    sp.add_argument("--instructions-file", required=True)
    sp.add_argument("--files", nargs="+", required=True)
    sp.add_argument("--required-files", nargs="+", required=True)
    sp.add_argument("--validation-evidence", nargs="*")
    sp.add_argument("--user-check")
    sp.add_argument("--delivery")
    sp.add_argument("--budget")
    sp = series_cmds.add_parser("goal")
    sp.add_argument("series_dir")
    sp.add_argument("--goal", required=True)
    sp.add_argument("--batch", required=True)
    sp.add_argument("--owner", required=True, choices=("root", "worker"))
    sp.add_argument("--status", required=True, choices=("initial", "failed", "pending_review", "replanned", "passed"))
    sp.add_argument("--evidence", required=True)
    sp.add_argument("--receipt")
    sp.add_argument("--no-review-reason")
    sp = series_cmds.add_parser("prepare")
    sp.add_argument("series_dir")
    sp.add_argument("--protocol-sha256", required=True)
    sp.add_argument("--output")
    sp.add_argument("--review-kind", choices=("code", "final"))
    sp.add_argument("--isolation", choices=("ordinary", "strict"))
    sp.add_argument("--instructions-file")
    sp.add_argument("--files", nargs="+")
    sp.add_argument("--required-files", nargs="+")
    sp.add_argument("--validation-evidence", nargs="*")
    sp.add_argument("--prior-findings")
    sp.add_argument("--reassessment")
    sp.add_argument("--user-check")
    sp.add_argument("--delivery")
    sp.add_argument("--budget")
    sp = series_cmds.add_parser("receive")
    sp.add_argument("series_dir")
    sp.add_argument("--package")
    sp.add_argument("--result", required=True)
    sp.add_argument("--validation", required=True, choices=("PASS", "FAIL", "BLOCKED", "NOT_RUN"))
    sp.add_argument("--code-review", choices=("PASS", "REQUEST_CHANGES", "BLOCKED", "NOT_REQUESTED"), default="NOT_REQUESTED")
    sp.add_argument("--evidence", action="append", default=[])
    sp.add_argument("--accept-final", action="store_true")
    sp.add_argument("--state-output")
    sp.add_argument("--resolve-goal")
    sp = series_cmds.add_parser("status")
    sp.add_argument("series_dir")
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            revisions = current_revisions()
            output = {**revisions, "refresh_requirement": "Read the planner entry and task-relevant protocol modules, then pass this protocol_sha256 to prepare; the token detects stale callers but does not prove it was read.", "host_enforcement": False, "limitations": [LIMITATION]}
        elif args.command == 'before-action': output = before_action(args)
        elif args.command == 'verify-delivery': output = verify_delivery(args)
        elif args.command == 'series':
            handlers = {"init": series_init, "goal": series_goal, "prepare": series_prepare,
                        "receive": series_receive, "status": series_status}
            output = handlers[args.series_command](args)
        elif args.command == 'route' and args.history is not None:
            if args.owner is not None or args.failed_fixes is not None:
                raise WorkflowError('do not override history with manual counts')
            spec = load_json_bytes(regular_bytes(Path(args.history), 'history'), 'history')
            output = goal_route(spec, stop=args.stop_triggered, previews=args.unresolved_previews,
                                stalled=args.stalled_reviews)
        elif args.command == 'route':
            if args.owner is None or args.failed_fixes is None:
                raise WorkflowError('route requires --history or both --owner and --failed-fixes')
            output = repair_route(args.owner, args.failed_fixes, args.stop_triggered,
                                  args.unresolved_previews, args.stalled_reviews)
        elif args.command == "prepare": output = prepare(args)
        elif args.command == "check": output = check_package(Path(args.package))
        else: output = receive(args)
    except Exception as exc:
        error = {"ready": False, "schema_valid": False, "contract_error": str(exc),
                 "acceptance_proof": False, "limitations": [LIMITATION]}
        receipt = getattr(exc, "receipt", None)
        if receipt:
            error["receipt"] = receipt
        diagnostics = getattr(exc, "diagnostics", None)
        if diagnostics is not None:
            error["diagnostics"] = diagnostics
        print(json.dumps(error, sort_keys=True))
        return EXIT_ERROR
    print(json.dumps(output, sort_keys=True, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
