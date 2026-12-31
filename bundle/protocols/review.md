# 审查请求、证据与接受

## 推荐：有状态系列（`series`）

多轮审查优先用 `series` 子命令维护账本 `<series_dir>/ledger.json`，由工具自动继承 `baseline_manifest`、`prior_returns`、`goal_history` 和 `prior_findings_file`，避免手写 JSON 漏字段：

```sh
python3 @@CODEX_HOME_SHELL@@/review-workflow.py series init review-series --scope-id demo --review-kind code --isolation ordinary --instructions-file inst.md --files a.py --required-files a.py --user-check @user_check.json
python3 @@CODEX_HOME_SHELL@@/review-workflow.py series goal review-series --goal "目标名" --batch 1 --owner worker --status pending_review --evidence check.log
python3 @@CODEX_HOME_SHELL@@/review-workflow.py series prepare review-series --protocol-sha256 RECORDED_SHA256
python3 @@CODEX_HOME_SHELL@@/review-workflow.py series receive review-series --result reviewer.txt --validation PASS --evidence check.log --resolve-goal "目标名"
python3 @@CODEX_HOME_SHELL@@/review-workflow.py series status review-series
```

`series prepare` 默认输出 `<series_dir>/round-N`，`series receive` 默认将验收状态写到 `<series_dir>/acceptance.json`。历史已关闭目标的回执在协议或脚本升级后仍可回放验证（仍校验冻结包自身哈希），但在途包及 `before-action` 仍强制匹配当前版本。

## 单轮准备与检查

Root 在本会话首次审查及协议更新后先读相关协议，运行 `review-workflow.py status` 记录 `protocol_sha256`（旧值被拒后先补读变化再刷新）。

`spec.json` 必填 `review_kind`（`code`/`final`）、`scope_id`、`isolation_requirement`（`ordinary`/`strict`）、`instructions_file`、`files`、`required_files`（路径相对 spec 目录，由 Root 从 Acceptance 独立列出）；`final` 另需非空 `validation_evidence`（同时列入 `files` 和 `required_files`）。prepare 前确认所有写入与日志已停止，冻结期间不得修改源文件、spec 或证据；遇到 `file_stability` 诊断先确认停写和文件系统状态，不循环重试或关闭校验。

```sh
python3 @@CODEX_HOME_SHELL@@/review-workflow.py prepare --spec spec.json --output review-round-1 --protocol-sha256 RECORDED_SHA256
python3 @@CODEX_HOME_SHELL@@/review-workflow.py check review-round-1
```

可选 `baseline_manifest`（上轮 `snapshot.json`，仅作导航）与 `prior_findings_file`（须同时列入 `files` 和 `required_files`）。派发普通 Reviewer 前先 `check` 通过，再把完整 `request.json` 原样交付 fresh Reviewer。strict 使用 [执行协议](execution.md#并发与权限) 的 `review-readonly.sh`。旧的直接文件请求仅用于兼容在途审查，仍须 `review-contract.py preflight REQUEST.json`。

## 用户效果证据

新 spec 必填顶层 `user_check`（`evidence` 同时列入 `files` 和 `required_files`）：

```json
{"user_check":{"scenario":"普通用户从列表打开两条空白记录，能否判断原因？","observed":"A 显示原始记录 0 条；B 显示原始 8 条及全部排除原因。","contrast":"两条最终均为 0，逐步计数与源表一致。","evidence":"checks/viewer-cases.txt"}}
```

纯内部无用户变化填 `{"user_check":{"internal_reason":"仅调整测试夹具"}}`。确实无法试用填 `{"user_check":{"blocked":"具体阻塞、替代验证与恢复条件"}}`，仅允许 `code` 审查，不可用于 `final`。`user_check` 留在 spec，不附加给 Reviewer。

## 交付入口核验

用户可见的 `final` spec 必填顶层 `delivery`（`code` 和纯内部审查不填）。`entry` 为实际交付路径或不含凭据的服务标识；`expected_version` 来自预期发布物（文件用小写 SHA256，服务用可核对版本）。

```json
{"delivery":{"kind":"service","entry":"客户站/查看页","expected_version":"release-7","observed_version":"release-7","observed":"普通账户重新打开核对","evidence":"checks/live.txt"}}
```

已发布时 `evidence` 须非空并列入 `files` 和 `required_files`；`kind=file` 省略 `observed_version`，工具重算实际文件摘要。先审后发布时填 `kind`、`entry`、`expected_version` 和 `"pending":true`，授权发布后从实际入口复验并执行：

```sh
python3 @@CODEX_HOME_SHELL@@/review-workflow.py verify-delivery PACKAGE --evidence reopen.log
```

服务另传 `--observed-version 实测版本`。`matched` 仅表示版本一致，不替代回读或验收判断。

## 按目标记录修正历史

用户可见任务从第 2 次退回起 prepare/check 要求 `goal_history`（每批每目标一行，同批漏项合并）：

```json
{"goal_history":[
  {"goal":"交付语言一致","batch":"1","owner":"worker","status":"failed","evidence":"主表通过，附录残留中文"},
  {"goal":"交付语言一致","batch":"2","owner":"worker","status":"failed","evidence":"附录标题通过，状态值未翻译"}
]}
```

`initial` 仅首行可用。工具分开累计未关闭目标内 Worker 和 Root 的修复失败（`failed_fixes_by_owner`），换负责人不混计、不清除另一方的历史；`failed_fixes` 为当前批次负责人的计数。触发接管后将 Root 的接管修复次数从零重新计算，累计失败（`total_failures`）保留。`required_owner=root` 在接管后的 `retry` 中继续有效，禁止 Worker 继续修复、登记 `pending_review` 或 `passed`，直到 Root 验证 `passed` 或明确 `replanned`（重新决定负责人）。本地通过等待复审时记 `pending_review`（`await_review`，保持失败计数并暂停该目标修复）。收到回执后在新草稿或 `series receive --resolve-goal` 更新同一批次：退回记 `failed`，BLOCKED 保持待审，验证与审查均 PASS 且核实整个目标后改 `passed` 并附 `receipt` 绝对路径。final 送审要求每个目标最新状态为 `pending_review` 或有依据的 `passed`。仅无 `review_kind` 的单独 route 草稿可用 `no_review_reason` 豁免回执。

## 执行前核对

仅对约定以审查通过为前提的正式计算或发布使用。提交前运行：

```sh
python3 @@CODEX_HOME_SHELL@@/review-workflow.py before-action PACKAGE --receipt RECEIPT --action compute
python3 @@CODEX_HOME_SHELL@@/review-workflow.py before-action PACKAGE --receipt RECEIPT --action publish --authorized
```

检查失败、范围/快照不一致或 `stop_when` 未满足时停止。`publish` 另需 `final_acceptance=PASS` 和已有授权。

## 纠正计数与目标重评

相同未关闭问题下一次 prepare 须填上次 `receive` 返回的 `prior_returns` 及 `prior_findings_file`（BLOCKED、格式重发、重复接收不递增）。第 3 次退回起必填 `reassessment`（`goal`、`remaining`、`reason`、`stop_when`）；第 4 次起增填 `previous_stop`；第 5 次起增填 `strategy`（须比较继续适配与拒绝、拆分或回退扩改的取舍）与 `scope_check`（对照原始任务范围说明改动边界是否已溢出及是否收敛）。记录保存在 spec，勿写入 Reviewer 指令或 brief。

```json
{
  "prior_returns": 5,
  "reassessment": {
    "goal": "完整导入并导出编号",
    "remaining": "报表导出未验证",
    "previous_stop": "关联回归再次失败，已停止逐表补丁",
    "reason": "旧表属已承诺生产输入，关联丢行阻塞导出",
    "stop_when": "样例测试可继续，回归和复审通过后再提交正式计算",
    "strategy": "改为共用读取器，保留新旧表验收",
    "scope_check": "改动限于读取器与对应回归测试，未扩大到报告展示层"
  }
}
```

## 派发前就绪检查与复审归因

派发前由 Root 核对：1）`review_kind`、隔离要求、必需产物及证据齐全且适用当前版本；2）任务说明中性自包含、写入已停止、`required_files` 独立覆盖验收对象；3）复审携带上轮 findings、处理说明与证据。

初审、strict 和 final 覆盖全部约定范围。普通 `code` 修正提供 `baseline_manifest` 与 `prior_findings_file` 且接口/边界未变时，可增量复核未关闭项、增删改、直接影响与关联回归（仍逐文件核对哈希）；不确定时完整审查。仅可查证缺陷、违反需求/约束或范围内重大安全/数据风险阻断；无关旧问题与风格建议列为非阻断备注。

正文注明阻断原因类别（可多选）：`none`、`contract`、`evidence`、`defect`、`independence`。复审在既有修正记录中按证据标注返工来源：`初始遗漏`、`修复不完整`、`修复引入`、`范围变化`、`无法确定`。无新修复、材料或范围事实时不重复派发相同请求的 Reviewer。

## 报告、证据和独立审查

常规子角色结果格式、实现报告字段及验证证据要求见[常规结果与验证证据](tasks.md#常规结果与验证证据)。

Reviewer 首行必须严格为 `PASS (code)` / `REQUEST_CHANGES (code)` / `BLOCKED (code)` 或对应 `(final)`，复述 `review_kind`。缺失或无效必填审查字段时返回裸 `BLOCKED`；裸状态、格式错误或 kind 不匹配均记 `contract_error`。正文按严重性列出 findings（位置、问题、影响、证据、最小修正），并注明覆盖范围与限制。

接收结果使用统一入口：

```sh
python3 @@CODEX_HOME_SHELL@@/review-workflow.py receive review-round-1 --result reviewer-result.txt --validation PASS --evidence validation.log --state-output acceptance.json
```

仅 `final PASS` 且必需验证、隔离证据齐全、无未关闭 findings 时追加 `--accept-final`（另需代码审查时传 `--code-review PASS`）。`state-output` 须在包目录之外。契约错误返回非零，将对应范围写为 `BLOCKED` 并保留原始回执；不得用旧台账冒充当前通过。

仅首行格式错误且快照、证据未变时，可向原 Reviewer 请求一次 format-only 更正并保留原文本；发生修改、补证、范围变化或独立性失效必须 fresh review。旧兼容审查继续用 `review-contract.py result/state` 校验。

### Root 的可机读状态记录

固定扁平字段（不得用嵌套对象或 `accepted` 替代）：

```json
{
  "scope_id": "example-change",
  "snapshot_id": "example-snapshot",
  "code_review": "PASS",
  "validation": "BLOCKED",
  "final_acceptance": "NOT_REQUESTED",
  "review_kind": "code",
  "review_verdict": "PASS",
  "isolation_requirement": "ordinary",
  "evidence_refs": ["review-result.txt#PASS-code"],
  "contract_error": null
}
```

- `code_review`：`PASS` / `REQUEST_CHANGES` / `BLOCKED` / `NOT_REQUESTED`
- `validation`：`PASS` / `FAIL` / `BLOCKED` / `NOT_RUN`
- `final_acceptance`：`PASS` / `BLOCKED` / `NOT_REQUESTED`
- `review_kind`：`code` / `final`；`review_verdict`：`PASS` / `REQUEST_CHANGES` / `BLOCKED`（契约错误或未返回时为 `null`）
- `isolation_requirement`：`ordinary` / `strict`；实际 `PASS` 须有非空 `evidence_refs` 且 `contract_error` 为 `null`。

手工写入台账前先用 `review-contract.py state REQUEST.json RESULT.txt STATE.json` 校验。`schema_valid` 不证明证据语义或宿主强隔离。

### 审查期间的通信

审查期间默认等待正式回传。确需联系仅限进度、剩余时间、证据位置或中性事实，不得引导定性、降级阻断或建议 PASS。已发生引导须按独立性失效处理，重新冻结并 fresh review。

### 独立性与接受

Fresh 必备：新会话无实现历史、显式 `fork_turns="none"`、仅传中性 TaskSpec/实现摘要/前后证据/上轮 findings（不传完整推理对话）。修复后须新建 Reviewer 并携带待关闭 findings。

接受时核对 `C_now` 与冻结快照未漂移。事后复盘用 `work-package-metrics.py --spec WORK.json`（Root 与全部子线程及明确 `turn_id`），按 `by_thread_kind` 区分 `root`/`guardian`/`delegated`/`unknown`，勿与 `by_role_model` 重复相加；缺失遥测标为不完整，不填零。
