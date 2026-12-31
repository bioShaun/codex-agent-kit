# Agent Note: 引入有状态审查系列，并区分历史回执回放与在途校验

Status: implemented

## Problem

多轮审查原本要求 Root 每轮手工对齐 `prior_returns`、`baseline_manifest`、`prior_findings_file` 和 `goal_history`，并手动把 `pending_review` 改写为 `passed`、粘贴 `receipt` 绝对路径。这些机械状态最容易在上下文压缩或反复修正时漏填或写歪。此外，还暴露出两个状态机缺陷：

- `goal_route` 未记录持久化的接管状态，`worker, worker -> root_takeover -> root` 失败一次后若再派 `worker`，失败计数会再次归零，可循环绕过 `replan`。
- `goal_history` 回放历史 `passed` 回执时直接复用了 `trusted_request` 的当前版本强校验，导致套件只要更新一行协议或脚本，多目标长任务里早已关闭的历史回执就会全部失效。

## Decision

在 [review-workflow.py](../../../../bundle/review-workflow.py) 中新增 `series` 子命令（`init` / `goal` / `prepare` / `receive` / `status`），用 `<series_dir>/ledger.json` 自动继承上轮快照、退回计数和修正历史，并用 `--resolve-goal` 回写待审批次；原有无状态单轮命令保留为底层和兼容入口。

拆分两类校验：在途包检查（`check` / `receive`）和执行前核对（`before-action`）继续强制匹配当前协议与工具哈希；`goal_history` 中历史 `passed` 回执回放改用 `require_current_revisions=False`，只校验自身冻结的控制文件哈希、版本字段格式与结果/状态契约。

在 `goal_route` 中为每个目标持久化 `taken_over` 标记：进入 Root 接管后，在 `replanned` 或 `passed` 之前不得再切回 Worker，防止交替派发重置失败计数。

## Alternatives considered

**继续只靠协议叮嘱模型手维护 JSON 草稿。** 已有复盘反复出现过早标 `passed`、漏记失败次数和忘记带 `baseline_manifest`，增加散文约束收益递减。

**协议升级时让全部历史回执一并失效。** 会迫使已完成且未变更的目标在长任务中途重跑无意义的复审，反而诱导跳过回执校验。

**完全移除无状态单轮命令。** 会破坏既有脚本、单测与在途审查包的兼容路径。

## Consequences

多轮任务优先使用 `series`，仍须保留审查包和回执目录供审计与 `verify-delivery` / `before-action` 使用。若未来 `workflow.json` 或状态 schema 发生破坏性变更，应按 `schema_version` 分版本校验历史回执，而不是退回“升级即作废历史回执”。
