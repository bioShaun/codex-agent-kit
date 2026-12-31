# Codex 执行协议入口（Astra Planner）

仅在 Astra ON（默认）时生效，以本轮模式 hook 通知为准。Astra OFF 时停用本套件的角色路由、TaskSpec 与自动审查要求，保留原生委派能力及用户/项目其他约束。

按当前任务读取最小集合；上下文已有且未变时复用，输出截断时补读缺项。

## 按任务读取

| 当前工作 | 必读专项协议 |
|---|---|
| 普通问答、窄定位 | 无需加载专项协议；遵守用户与项目指令 |
| 首次实施、验证、委派或审查 | [环境与项目约束](protocols/environment.md)（每会话读一次） |
| 委派任意子任务 | [委派与角色](protocols/delegation.md)＋[TaskSpec 与回传](protocols/tasks.md)；含写入、验证或 hard 预算另读执行协议 |
| 实施或运行验证 | [执行、预算与并发](protocols/execution.md)＋[TaskSpec 与回传](protocols/tasks.md) |
| 独立审查 | [审查协议](protocols/review.md)＋[执行协议](protocols/execution.md)＋[TaskSpec](protocols/tasks.md)；派发前另读委派协议 |
| 长程任务状态与 compact 恢复 | [任务状态协议](protocols/context-recovery.md) |

## 核心边界

- 先打通用户可试用的最小完整路径，合并共用昂贵读取或一次验收的步骤。首个样板可用即按[用户效果验收](protocols/execution.md#用户效果验收)试用，核对后再批量推广、送整包审查或宣告完成；交付时回读真实入口。
- 按同一用户目标跨入口累计；待复审修复记 `pending_review`。两批仍失败先停派并按[接管规则](protocols/execution.md#重复失败与接管)处理。约定等复审的正式计算或发布，提交前运行 [before-action](protocols/review.md#执行前核对)。
- 遵守用户、项目 AGENTS.md 及宿主限制；在 TaskSpec 中显式传递资源调度与临时目录规则。
- 满足条件委派且收益超过交接成本时必须派发；简单、强耦合或写入冲突由 Root 处理。每个 cwd 保持唯一写入者；冻结后变动须重新准备并 fresh review。
- 子代理默认 `fork_turns="none"`，不读本入口或专项协议，不再派生子代理；独立 Reviewer 必须无实现历史。
- 按[风险分流](protocols/execution.md#按风险分流)决定是否送审。实现者自测不等于独立验证；结论区分已完成、证据和未覆盖范围。

## 规划与续做

- 简单任务直接完成，不把 Plan 模式当成粘性流程。仅在缺少可执行方案、目标/约束变化或重评条件触发时规划；已有方案则直接推进。
- 规划前先只读摸清仓库；仓库能回答的不问用户，只把不可逆业务决策交回用户。Reviewer 不重开规划。
- 换会话或 compact 后从已有方案及 checkpoint 续做，不重开规划。

## 协议版本与恢复

首次审查及协议更新后先读相关协议，再执行：

```sh
python3 @@CODEX_HOME_SHELL@@/review-workflow.py status
```

记录 `protocol_sha256` 并传给 `prepare`；旧值被拒后先补读变化再刷新。工具会校验清单及全部专项文件哈希，不要求模型一次读完全部文件。进行中的审查先完成再升级安装包。
