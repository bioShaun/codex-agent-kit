# 委派与角色

## 角色与默认参数

用户级配置见 [`config.toml`](@@CODEX_HOME@@/config.toml) 和 [`agents/`](@@CODEX_HOME@@/agents/)。目标项目 AGENTS.md 和每轮 TaskSpec 提供项目约束与验收要求。

| Codex agent_type | 模型 | effort | 职责 |
|---|---|---|---|
| Root（主会话） | 当前会话模型 | 当前会话推理强度 | 需求、边界、复杂实现、调度、最终判断 |
| astra_locator | gpt-6-luna | low | 符号、配置、测试定位 |
| astra_explorer | gpt-6-luna | high | 跨文件调用链、状态流和约束 |
| astra_worker | gpt-6.2-sol | medium | 有边界、需要推理的实现 |
| astra_worker_fast | gpt-6-luna | medium | 文件明确的机械性修改 |
| astra_validator | gpt-6-luna | low | 确定性命令、断言与结果证据 |
| astra_validator_complex | gpt-6.2-sol | medium | 多阶段 host 行为与证据解释 |
| astra_evaluator | gpt-6.3-astra | high | 用普通用户权限无提示试用首版交付物 |
| astra_reviewer | gpt-6.2-sol | high | 独立正确性审查 |

默认子模型为 `gpt-6-luna/low`，审查模型为 `gpt-6.2-sol`。角色文件固定模型与 effort，不可假定 spawn 参数能覆盖；变更后新开主会话核对实际 turn 元数据（取不到记 unknown）。

`[agents] max_concurrent_threads_per_session = 3` 仅统计已派生子代理，不含 Root；实际并发仍以宿主限制为准。接近上限先查状态，出现容量错误后在条件变化前不重复派发，也不提高上限。

## 委派与上下文规则

- 宿主返回 `unknown agent_type` 时记入当前会话约束，角色列表刷新前不重复派发。`astra_evaluator` 缺失时，若有未参与实现且无提示的替代试用者可安排一次并注明限制；否则 Root 自测并标注非独立结论。
- 优先选最窄的足够角色：已知路径定位用 Locator，确定性检查用 Validator，规则完整的机械修改用 Worker-fast；改用重角色时在 TaskSpec 用一句话说明原因。轻角色遇缺口回传 Root，不自行扩权。
- 所有委派显式传 `fork_turns="none"`（PreToolUse hook `hooks/force_fork_turns_none.py` 会在 `collaborationspawn_agent` 上强制改写为 `"none"`，须在 `/hooks` 信任）。整数 `fork_turns` 不可再当作有限历史。`fork_turns="none"` 不隔离父会话 skills/plugins。
- SubagentStart hook `hooks/reviewer_start_contract.py`（matcher `^astra_reviewer$`）注入首行契约提醒，非强门禁；须在 `/hooks` 信任。
- TaskSpec 必须自包含并显式传递资源调度与临时目录规则；派发前按[派发前核对](tasks.md#派发前核对)补齐缺项。
- 复用判断：沿同一证据链补查可复用 Explorer；转向独立方向且摘要足以交接则新建。Worker/Validator 经 `followup_task` 复用后，写入前先确认写权限，若已降级则新建代理。严禁复用受污染或参与实现的代理作独立 Reviewer。
- 权限边界：子代理不得再派生子代理。角色 TOML 中的 `sandbox_mode` / `[agents] enabled = false` 在当前核对基线中不强制生效；四个只读 Astra 角色（`astra_explorer`、`astra_locator`、`astra_evaluator`、`astra_reviewer`）通过 `[features]` 关闭了 `apps`/`plugins`/`memories`/`request_permissions_tool`（保留 `shell_tool`）。strict 只读隔离仍须依赖 `review-readonly.sh` 和运行时权限探针。
- 等待策略：派发后先做无依赖工作，仅在依赖阻塞时等待。普通等待 30–60 秒；hard 截止不超过 `min(60 秒, 剩余时间)` 且不低于工具下限（当前 `wait_agent` 为 10000 ms）。剩余时间低于下限时不再阻塞等待，直接走截止处理。
- 通信：只回传最终结论、证据、限制或可解除阻塞的阶段性发现，不发进度心跳。审查期间通信遵守[审查通信规则](review.md#审查期间的通信)。
- 采纳充分可信的常规证据，不默认重读全部文件或重跑已通过检查；重点复核冲突、高风险项与修改后的最终行为。
