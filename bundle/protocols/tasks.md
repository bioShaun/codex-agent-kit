# TaskSpec 与常规回传

按任务层级提供必要字段，不为窄任务套用无关模板：

- **只读任务**：Goal、Scope、Context（路径、已知事实、约束）、Acceptance、Return。
- **修改任务**：另加文件 ownership、Out of scope、Verification、预算；Worker-fast 须含转换规则、排除项、命中范围与验收方法。
- **验证任务**：完整命令/流程、环境与前提、通过条件、允许生成物、独占窗口及 ordinary/strict 要求。
- **审查任务**：必填 `review_kind`（`code`/`final`）、`scope_id`、`snapshot_id`、`isolation_requirement`（`ordinary`/`strict`）及当前范围所需中性证据；不得用 `code` 免除必需的 strict 证据。
- **严格验收 / hard 预算**：明确冻结范围、前后哈希、完整日志、权限要求；advisory 记录 UTC `startedAt`/`nextAssessmentAt`，hard 记录 UTC `startedAt`/`deadline` 及取消能力。
- **实施工作包重评条件**：在方案或 TaskSpec 叙述中写明重评触发条件（不向工具 JSON 增加新字段）。

实现路由：简单任务、范围决策及强耦合实现归 Root；机械转换用 Worker-fast；边界清晰的行为实现用 Worker。原生 TaskSpec 是文本协议，不自动做 schema 校验。

## 派发前核对

派发 `spawn_agent` 或 `followup_task` 前对照实际消息补齐缺项：

- **Locator / Explorer**：工作目录、可读范围、具体问题、返回证据；区分 Git 仓库与普通目录（历史/差异必须明确仓库与版本）。
- **Worker / Worker-fast**：写入边界、预期行为、验收命令；机械修改另有转换规则、命中范围和排除项。
- **Validator / Validator-complex**：工作目录、可原样执行的完整命令、断言和预期结果；重定向日志时附日志统计命令（核对总数、失败、跳过、退出码，不能凭退出 0 推断无跳过）。独占或资源审计写明已确认窗口和停止条件。Validator-complex 另附分阶段环境、依赖、证据位置和失败停止条件。
- **Reviewer**：已 `check` 通过的冻结请求、阶段、范围、快照、隔离及中性证据。
- **Evaluator（`astra_evaluator`）**：全新无历史线程；仅给用户问题、普通访问入口、允许范围、权限限制与停止条件，不给答案、路径或实现说明。首行 `COMPLETE` / `PARTIAL` / `BLOCKED`；禁止复用实现者、Reviewer 或知情线程。

## 常规结果与验证证据

Locator、Explorer 首行使用 `complete` / `partial` / `blocked`，附结论、证据位置及未覆盖范围；`partial` 明确缺口由 Root 决策，不自行派发子代理。

实现报告含 `status`、`changes`、`files_changed`、`checks`、`risks`、`blockers`。Worker 状态为 `COMPLETED` / `ESCALATE` / `BLOCKED`（`COMPLETED` 仅表示实现者报告完成）。Root 直接实现时提供同等事实摘要。

普通任务不为内部通信另建报告文件，但保留工具输出及项目/审查要求的证据日志。ordinary 验证保留命令、退出码、输出、失败尝试与文件变化；strict 另保留时间、证据路径和前后哈希。

Validator 仅运行确定性检查，Validator-complex 处理多阶段 host 流程与证据解释；缺失或歧义步骤返回 `BLOCKED`，不自行补程序或自动修复。两者区分请求调用、实际结果与文件变化，保留失败尝试与重跑；全部要求有当前通过证据才返回 `PASS`（退出 0 不等于 `PASS`），缺依赖或跳过必需检查返回 `BLOCKED`。

## 工作包复盘最小记录

需要复盘的非平凡工作包，在既有任务记录中保留：工作包标识、`scope_id`/`snapshot_id`、关联线程/turn 及实际 model/effort（取不到记 unknown）、每次派发用途（`initial`/`correction`/`scope_change`/`format_only`）、实际结果/耗时/阻塞与返工原因，以及可取得的 usage（缺失记 unknown，不填零）。以上为叙述约定，不向工具 JSON 增加未支持字段。
