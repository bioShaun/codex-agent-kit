# 委派与角色

## 配置入口与角色

用户级配置见[`config.toml`](@@CODEX_HOME@@/config.toml) 和 [`agents/`](@@CODEX_HOME@@/agents/)。目标项目的 AGENTS.md 和每轮 TaskSpec 提供项目约束、测试命令和验收要求。角色使用 `astra_` 前缀。宿主要求显式委派时，以实际加载的用户、AGENTS.md 或技能指令为准；本协议细化托管入口中的条件，不能单独授权派发。

| Codex agent_type | 模型 | effort | 职责 |
|---|---|---|---|
| Root（主会话） | 当前会话模型 | 当前会话推理强度 | 需求、架构边界、复杂实现、TaskSpec、调度、最终整合 |
| astra_locator | gpt-6-luna | low | 符号、配置、测试定位 |
| astra_explorer | gpt-6-luna | high | 跨文件调用链、状态流和约束 |
| astra_worker | gpt-6.2-sol | medium | 有边界、需要推理的实现 |
| astra_worker_fast | gpt-6-luna | medium | 文件明确的机械性修改 |
| astra_validator | gpt-6-luna | low | 精确确定性命令、断言及结果证据 |
| astra_validator_complex | gpt-6.2-sol | medium | 多阶段 host 行为与关联证据解释 |
| astra_evaluator | gpt-6.3-astra | high | 用普通用户权限独立试用首版交付物 |
| astra_reviewer | gpt-6.2-sol | high | 独立正确性审查 |

Root 的模型和推理强度由本机默认设置、项目覆盖及会话选择决定。记录实际运行值时核对当前 turn 的元数据，无法取得时记为 unknown。切换主模型不要求改写角色或重装本套件。

默认子模型为 `gpt-6-luna/low`，顶层 `review_model` 为 `gpt-6.2-sol`。Explorer 使用 high 追踪跨文件调用链、共享契约和影响范围。按同类任务的遗漏、返工轮数、总耗时和总成本评估效果。

角色文件固定模型和 effort。调整前按目标环境的模型目录核实完整标识和支持的推理强度，不假定同代模型共享上下文或配额，也不假定 spawn 参数一定覆盖角色文件。角色配置变更后新开主会话，核对子会话实际加载的 model/effort。

以下角色覆盖、权限继承与并发计数说明，以 Codex `rust-v0.166.0` 的源码为当前核对基线（见[源码参考](environment.md#参考)）。本仓库 PreToolUse spawn matcher 仍以 [issue #4](https://github.com/bioShaun/codex-agent-kit/issues/4) 在 0.160.1 `multi_agent_v2` 实测的 `collaborationspawn_agent` 为准，升基线后应按该 issue 方法复测；未复测前不扩展为官方文档中的 `Agent` / `spawn_agent` 别名。其他版本和宿主以实际工具元数据及权限证据为准；升级后应重新核对，不能将该版本的实现推定为所有宿主的行为。

用户配置的 `[agents] max_concurrent_threads_per_session = 3` 不计 Root。Codex 的线程登记只统计已派生子代理，因此该配置值表示最多 3 个并发子代理；它仍不保证运行时容量，以当前宿主工具元数据及实际限制为准。同名的 `features.multi_agent_v2.max_concurrent_threads_per_session` 按包含 Root 的总会话线程计数，不能与本键混用；本仓库未设置该键。需要委派时通常同时使用 1–3 个子代理，不为了用满额度而派发。接近容量上限或状态不明时查询实际状态；宿主支持释放时才释放已结束线程，否则延后派发。同一容量错误后，在容量或调度条件改变前不重复 spawn 或 followup，也不提高上限；复用已结束线程同样可能占活跃任务容量。相关探索或实现可复用合适的代理，但不得用旧 Reviewer 复用替代修复后的 fresh review。已有会话可能持有旧角色列表，配置变更后从目标项目启动新的主会话。

## 委派与上下文

- 宿主首次返回 `unknown agent_type` 时，把不可用角色记在当前会话的约束或恢复记录。角色列表未刷新前不要重复派发，包括压缩后和换任务时。安装检查通过不说明旧会话能加载。Evaluator 缺失时，若允许且存在未参与实现、能遵守无提示边界的独立试用者，可安排一次替代试用并说明实际身份与限制；否则由 Root 做可做的自测，不能当作独立结论。项目强制指定的角色或隔离条件不可替代。确需迁移时保留待验项和试用证据，按交接权限切换，不能自动新开主会话、提权或换模型。
- 同一成果共用昂贵读取、状态一致性约束或一次验收时合并实施和相关测试。能独立验收且互不依赖才拆开并行；独立试用和必需审查保持独立。主路径跑通前暂缓无关加固。
- 对需要独立试用的交付物，优先把已有的一次体验检查交给 `astra_evaluator`，先核对真实回答，需审时再启动整包审查。复派实现者之前先查[重复失败与接管](execution.md#重复失败与接管)，触发停派的同一问题不适用下文的常规委派和复用要求。

- 大范围读取前先确定能独立回答的问题和交付物。按托管入口，有独立交付且减少等待或隔离大量探索上下文的收益超过交接成本时必须委派。例如 Root 处理本地修改时，由 Explorer 只读核对另一分支的依赖并回传定位和结论。简单、强依赖主会话或写入冲突的任务由 Root 处理，不为凑角色串行交接。独立审查另按审查协议执行。
- Root 只在还没有可执行方案、目标或约束已经改变、或当前方案已证明行不通时写方案或做规划。已有可执行方案时按方案派 Worker，不要重新规划。Reviewer 只审查指定范围的结果，不重开规划；是否重规划由 Root 根据审查结论和重评条件决定。规划或 Root 写方案前先只读摸清仓库，仓库能回答的不问用户，只把仓库无法回答的不可逆主人决策交回。换会话或 compact 后从已有方案与（若已启用）checkpoint 续做，不当新目标重开规划。重评条件写在方案或 TaskSpec 中，见 [TaskSpec 与回传](tasks.md)。
- 确认值得委派后，先按任务契约选择最窄的足够角色：已知名称/路径的事实定位用 Locator；命令、断言和环境均明确的确定性检查用 Validator；转换规则、文件范围和排除项完整的机械修改用 Worker-fast。仅当需要跨文件关系推理、行为实现或多阶段 host/证据归因时，分别用 Explorer、Worker、Validator-complex。不要因为已有 Sol 线程可复用，就把新的简单任务默认派给它；也不要为使用 Luna 把一个完整复杂任务拆成更多串行调用。
- 对本来值得委派且契约完整的定位、确定性检查、机械修改，优先选上述对应轻角色；若改用重角色，在 TaskSpec 用一句话说明需要的跨文件推理或不确定性。先积累一小批同类任务的实际结果再扩大使用，不设调用比例或凑样本配额；简单检查仍由 Root 直接完成，不增加串行交接。
- 轻角色遇到歧义或缺少前提，回传具体缺口，由 Root 补全或升级，不让它自行扩大范围。首次采用轻角色的同类任务，保留实际 model/effort、结果和返工事实；完成较小的一批工作包后再决定扩大范围。轻模型不可用时按既有规则报告阻碍；不为凑比例降级审查或更改角色模型。无需为路由另建报告，TaskSpec 一句话说明选择理由即可。
- 使用当前宿主实际暴露的子代理工具和 `astra_*` 角色，不要求特定工具名（如 `create_thread`）。所有委派显式使用 `fork_turns="none"`；其他宿主使用对应的无历史机制。hook 已安装并在 `/hooks` 按当前定义信任后，已验证的 `collaborationspawn_agent` 一律以 `fork_turns="none"` 运行，本套件不提供有限历史或全部历史。任务确需对话连续性时，Root 把必要事实写入 TaskSpec，或按既有复用规则复用已有代理。独立审查始终无实现历史。
- 用户级 PreToolUse hook `hooks/force_fork_turns_none.py` 会在已验证的 `collaborationspawn_agent` 调用上把 `fork_turns` 改写为 `"none"`（已经是 `"none"` 则不改）。这是护栏，不是隔离：安装后必须在 `/hooks` 按当前定义信任一次。本仓库 matcher 仍以 issue #4 在 Codex 0.160.1 `multi_agent_v2` 实测为准：`^collaborationspawn_agent$`；`^Agent$` 和 `^spawn_agent$` 实测不触发，不能当成别名（官方 hooks 文档虽写 `spawn_agent` 可匹配 `Agent`，升到 0.166.0 后须按 issue #4 复测再考虑扩展）。协议仍要求 Root 显式传入 `fork_turns="none"`。`fork_turns="none"` 也不隔离父会话已启用的 skills/plugins。
- Codex 0.160.1 上整数 `fork_turns` 表示最近 N 轮；自 rust-v0.162.0 起整数按全部历史处理，文档只接受 `none`/`all`（[openai/codex#51329](https://github.com/openai/codex/pull/51329)、[spawn.rs](https://github.com/openai/codex/blob/rust-v0.162.0/codex-rs/core/src/tools/handlers/multi_agents_v2/spawn.rs)）。数字不得再当作有限历史。此为源码与[发布说明](https://github.com/openai/codex/releases/tag/rust-v0.162.0)核对，不是 0.162.0 运行时验证。
- 用户级 SubagentStart hook `hooks/reviewer_start_contract.py` 在 matcher `^astra_reviewer$` 命中时，用 `additionalContext` 注入审查首行契约（`PASS/REQUEST_CHANGES/BLOCKED (code|final)`）。这是提醒，不是门禁：官方文档写明 `continue: false` 拦不住子代理启动。安装或变更后须在 `/hooks` 按当前定义信任一次。
- 每份 TaskSpec 必须自包含，提供路径、已知事实、项目限制与完成条件；不要让子代理重复检索已经充分确认的问题。无历史启动时也必须显式传入当前环境适用的资源调度和临时目录规则。提交 `spawn_agent` 或 `followup_task` 前，按[角色所需前提](tasks.md#派发前核对)检查实际发出的消息，先补齐缺项。
- 复用 Explorer 前先判断新问题是否依赖原始材料。沿同一证据链补查时优先复用；转向独立方向且简短摘要足以交接时，优先新建并只传必要事实、证据位置和限制。已有窗口接近满载或发生压缩时重新判断，仍需原材料可继续复用；不设固定轮次或占用率阈值，不为估计窗口增加调用。
- 其他同类后续问题优先复用已有代理，但不复用已参与实现或受结论污染的代理作独立 Reviewer。审查修复轮次遵守 [审查协议](review.md) 的 fresh 规则。用 `followup_task` 复用 Worker 或 Validator 后，任何写入前先确认其写权限；若已被降级，则改为新建代理（[openai/codex#40278](https://github.com/openai/codex/issues/40278) 仍开放：曾把全权限子代理重置为 read-only/on-request，报告于 codex-cli 0.149.0-alpha.4.1，尚未在当前核对基线 0.166.0 验证）。
- 子代理不得派生、调用或请求新的子代理；需要额外工作时只向 Root 返回范围或证据缺口。禁止再派生是行为规则。角色文件中的 `[agents] enabled = false` 与 `sandbox_mode` / `approval_policy` 只是声明，Codex `rust-v0.166.0` 仍不会把这些键应用到子代理；子代理继承父会话权限。自 0.164 起，角色层 `[features]` 可将 `apps` / `plugins` / `memories` / `request_permissions_tool`（以及可选 `shell_tool`）设为 `false` 以收窄能力；只读 Astra 角色（explorer / locator / evaluator / reviewer）已硬关前四项，不关 `shell_tool`。严格只读审查隔离仍来自 `review-readonly.sh`。Evaluator 仅用授权的普通用户入口或脱敏副本，不能依赖角色名或 sandbox 声明隔离敏感数据。
- 派发后 Root 先做不依赖该结果的工作；只有下一步确实依赖未完成结果时才等待。结果到达即处理；超时后评估进展、缩小范围或接手，不机械循环等待。独立工作仍须遵守唯一写入者规则。
- 普通等待默认 30–60 秒，结果可提前返回；hard 截止时不超过 `min(60 秒, 剩余时间)`。窄任务即将完成、停止确认或排错可短等，但不能低于当前工具声明的最小等待时间；当前 wait_agent 最小为 10000 ms，不发送 1000 ms 等会被抬高的请求。若 hard 剩余时间小于工具下限，不再调用阻塞等待，按执行协议处理截止与取消，不把发出中断当作已停止。其他宿主以下限元数据为准。优化以同类任务的等待调用次数和结果处理延迟衡量，不以 timeout 参数比例或请求时长之和宣称收益。Root 对用户的必要更新频率不因等待策略降低。
- 通常只回传最终结论、证据和限制。阻塞、重大反证或可解除 Root 依赖的阶段性结论及时发送，不发送固定进度心跳。Root 对用户的必要进度沟通不受此限制。
- 独立审查期间，Root 收到阶段性发现后先记录，等正式结果再讨论处置。发给 Reviewer 的消息仅限调度及中性事实澄清，不引导问题定性、降级或通过；详见[审查通信](review.md#审查期间的通信)。
- Root 采纳充分、可信的常规证据，不默认重读全部文件或重跑全部检查；重点复核冲突、关键高风险结论和修改后的最终行为。独立审查对指定范围的核实、必要状态采集及项目要求的检查仍须执行。

当前会话宿主示例：`collaboration.spawn_agent` 新建子代理（显式 `fork_turns="none"`），`followup_task` 复用已有代理（Worker/Validator 写入前先确认写权限，降级则改为新建代理），`send_message` 发送阶段性信息，`wait_agent` 等待依赖，`interrupt_agent` 发出中断；中断后仍须确认实际停止。`[agents] max_concurrent_threads_per_session = 3` 不计 Root，配置上最多同时运行三个子代理。此示例不固定其他宿主的名称和容量，每个新会话均以实际工具元数据为准。
