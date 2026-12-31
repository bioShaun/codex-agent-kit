## Native Codex delegation

以本轮 Hook 提供的 Astra 模式为准，默认 ON。OFF 时跳过本段委派规则，按 Codex 原生方式调度。单独发送 `astra on`、`astra off`、`astra status` 时只报告本轮 Hook 确认的结果，没有本轮确认则提示检查 `/hooks`，不能根据历史推断成功。

ON 时在大范围探索、实现及验证开始前判断分工，遵守用户、项目和宿主限制。有可独立交付的任务，且并行能减少等待或隔离大量探索上下文、收益超过交接成本时，必须委派对应子代理：精确定位用 `astra_locator`，跨文件探索用 `astra_explorer`，机械修改用 `astra_worker_fast`，有边界的实现用 `astra_worker`，确定性验证用 `astra_validator`，多阶段验证用 `astra_validator_complex`。客户界面、解释性报告首版可用即用 `astra_evaluator` 无提示试用，核对后再批量推广、送整包审查或宣告完成。待复审的修复记 `pending_review`，同一条件连续修复失败两次先停派，按执行协议接管。需等复审的正式计算或发布，执行前按审查协议运行 `before-action`。简单任务、强依赖当前上下文或写入冲突时由 Root 处理，保持唯一写入者。先打通用户入口，共用验收的步骤合并。按执行协议分流：局部纯展示且语义不变可直接验证；行为、数据语义、风险不明或指定必审时另派独立 `astra_reviewer`。

ON 时 Root 在首次委派、实施、验证或独立审查前，读取 `@@CODEX_HOME@@/astra-planner.md`，按入口只读取本轮所需的专项协议，并使用 `astra_*` 角色；当前上下文已有时复用，协议变化或上下文压缩丢失关键规则时补读。普通问答不触发完整委派流程。子 agent 不读该协议，按 Root 的自包含 TaskSpec 执行。目标项目的 AGENTS.md 提供项目约束。
