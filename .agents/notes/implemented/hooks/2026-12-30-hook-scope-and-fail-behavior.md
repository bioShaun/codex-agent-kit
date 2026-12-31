# Agent Note: 明确 Hook 作用域过滤、fail-active 模式查询与安全模块加载

Status: implemented

## Problem

三个容易被离线快乐路径掩盖的边界问题：

- `context-state.py hook` 缺少子代理过滤。向 `astra_evaluator` 或 `astra_reviewer` 派发 `SessionStart` 事件时，会注入恢复提示甚至父会话 checkpoint，破坏无提示试用与独立审查边界。
- `astra_mode.py` 的 `disabled()` 在 `session_id` 为 `null` 或格式不符时抛出 `ValueError`，导致调用方外层 `except Exception: return 0` 静默放行，`fork_turns="none"` 改写和 Reviewer 首行契约同时失效。
- `force_fork_turns_none.py` 与 `reviewer_start_contract.py` 在顶层使用 `from astra_mode import disabled`，在 `PYTHONSAFEPATH=1`（或 `python3 -P`）下会在进入 `try/except` 前直接 `ModuleNotFoundError` 崩溃。

## Decision

面向 Root 的全局 Hook（[context-state.py](../../../../bundle/context-state.py) 与 [astra_mode.py](../../../../bundle/hooks/astra_mode.py)）必须显式检查并跳过带 `agent_type` 或 `agent_id` 的子代理事件，不依赖宿主只对 Root 触发。

区分两类容错语义：Hook 对正常派发的可用性仍保持 fail-open（解析异常时退出 0 且不阻断调用），但模式查询 `disabled()` 在 `session_id` 缺失、`null`、空、非法或读取失败时返回 `False`（默认 Astra ON，即护栏 **fail-active**）；`decision()` 对模式切换命令仍严格校验并显式报告失败。

抽取零依赖共享模块 [_kit_common.py](../../../../bundle/_kit_common.py) 统一 `validate_session_id`（与 `context-state.py` 对齐，允许 `.` 和 `:`，拒绝 `..`）与严格 JSON 解析；Hook 与辅助脚本一律通过 `importlib.util.spec_from_file_location` 定位相邻模块，不依赖 `sys.path[0]`。

## Alternatives considered

**只靠 `astra_mode.py` 处理子代理，其他 Hook 默认宿主不会在子代理触发。** 宿主升级或新事件接线很容易打破这种隐式假设，一旦泄漏会直接污染盲测或审查独立性。

**模式查询失败时静默视为 OFF。** 会把一次序列化差异（如 Rust `Option::None` 输出 `null`）放大为护栏全面失灵。

**把 `session_id` 正则继续各自维护。** 已实际导致 `astra_mode.py` 与 `context-state.py` 规则分叉。

## Consequences

新增 Hook 必须同时在 `PYTHONSAFEPATH=1`、缺失/`null` `session_id` 与子代理事件下验证。`astra_mode.py` 另在切换命令时尽力清理超过 30 天的废弃 `.off` 空目录。若未来 Codex 原生支持按角色/层级声明 Hook 作用范围（如 `rootOnly`），再评估简化显式过滤。
