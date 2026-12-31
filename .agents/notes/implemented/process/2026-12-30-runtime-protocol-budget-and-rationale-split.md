# Agent Note: 拆分运行时协议与历史考据，并保持单一权威定义

Status: implemented

## Problem

每次复盘发现问题后，最顺手的修补方式是同时往全局入口和多个专项协议里各补一段解释性散文，并附上当时的 Codex 版本差异与实测耗时。结果 `bundle/astra-planner.md` 与 `bundle/protocols/*.md` 膨胀到约 85 KB，走一次审查链路就要读取大量重复背景，且多处副本逐渐漂移（例如新增 `astra_evaluator` 后 `execution.md` 仍写“只读 Astra 三角色”，`review.md` 与 `tasks.md` 出现 4 段逐字重复）。

## Decision

运行时协议只保留短、祈使式、可执行、无重复的决策规则。版本源码核对、历史实测耗时和待复测清单统一外置到 [Codex 宿主兼容性与历史实测记录](../../../../docs/codex-host-notes.md)，设计取舍留在本目录。

同一规则只设一个权威定义处，其余位置仅保留触发条件和相对锚点链接。托管委派入口从 `install.py` 内联字符串抽为独立模板 [delegation-entry.md](../../../../bundle/delegation-entry.md)，与 [delivery-scope.md](../../../../bundle/delivery-scope.md) 保持一致。瘦身后协议总体积从约 85 KB 压降至约 35 KB。

## Alternatives considered

**在每份专项协议里保留完整背景和版本考据。** 优点是单文件读起来自足；代价是每次 Root 会话都反复支付上下文成本，稀释硬边界的注意力权重，并在升级后制造多处过期陈述。

**把所有规则合并回单文件。** 普通问答和窄定位不需要审查细节，拆回单文件会丧失按需加载的收益。

## Consequences

新增或调整规则时先找唯一权威位置，避免复制粘贴；由 [test_protocols.py](../../../../tests/test_protocols.py) 的链接/锚点检查与跨协议去重校验拦截断链和整段重复。若某条规则因缺少背景在真实任务中反复被模型误解，只针对该条补一句硬边界或最小反例，不整段回迁历史考据。
