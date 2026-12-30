# TaskSpec 与常规回传

按任务需要提供字段，不为窄任务填写无关模板：

- 普通只读任务：Goal、只读 Scope、Context（路径、已知事实、未决问题和项目约束）、Acceptance、Return（状态、证据位置、限制）。默认使用 advisory 预算，由 Root 记录开始和下次评估时间即可。
- 修改任务：在上述基础上增加具体文件 ownership、Out of scope、Verification（必要命令、预期结果及真实使用场景）和预算安排。Worker-fast 必须另有明确转换规则、排除项、命中范围和验收方法。
- 验证任务：给出完整命令或操作流程、环境和前提、通过条件、允许产生的文件及独占执行窗口；明确 ordinary 或 strict 证据要求。测试不得因名称看似本地就被假定无生产访问或外部副作用。
- 审查任务：必填 `review_kind`（`code` 或 `final`）、`scope_id`、`snapshot_id` 和 `isolation_requirement`（`ordinary` 或 `strict`），并明确当前范围所需证据。kind 描述审查范围，不是预设 verdict；不向 Reviewer 提供 Root 的状态判断来代替中性事实。代码审查仅判断指定代码/文档范围；final 审查对照本轮全部 Acceptance。strict 是隔离要求，与 kind 独立，不得用 `code` 标签免除任务指定的 strict 证据。
- 严格验收任务：额外明确冻结证据范围、前后哈希或快照、完整日志位置、独立审查及运行时权限要求。Budget 写入模式、无进展判定和纠正轮数；advisory 使用 UTC `startedAt` 与 `nextAssessmentAt`，hard 使用 UTC `startedAt`、`deadline` 与取消能力。任何层级使用 hard 截止时都必须提供上述 hard 预算字段。
- 需要可执行方案的实施工作包：在方案或对应 TaskSpec 中写明重评条件，例如规定的验收连续失败、接口或约束与方案不符、范围或目标变化。未触发这些条件时按当前方案继续，不因例行进展重开规划。是否重规划由 Root 根据这些条件决定。这是叙述约定，不向 review-workflow 的 spec、验收状态 JSON 或 metrics spec 增加新字段；窄任务不必填写此项。

实现路由：Root 处理简单任务、范围决策及依赖主上下文的复杂实现；明确机械转换用 Worker-fast；边界清晰且委派有收益的行为实现用 Worker。Worker 可自主选择边界内的命名、局部算法和既有模式；Worker-fast 不承担行为设计、跨项目语义重命名、公共接口变更或复杂实现。

原生 Codex 的任务说明与报告是文本协议，不提供额外的 schema 校验保证。结构化外观不等于结构化传输。

## 派发前核对

Root 在 `spawn_agent` 和 `followup_task` 前逐项对照**将发送的内容**，只核对所选角色需要的条件；已有且仍有效的上下文可引用。先补缺口，不让子代理猜测，也不增加固定表单或预检代理。

- Locator / Explorer：给出实际工作目录、可读范围、具体问题和返回证据。区分 Git 仓库与普通目录；查工作树内容时可以限定路径只读检索。需要历史、跟踪状态或 Git 差异时，明确仓库位置和版本，不能用普通文件搜索替代。
- Worker / Worker-fast：写入边界、预期行为与验收命令明确；机械修改还须有转换规则、命中范围和排除项。
- Validator：给出工作目录、可原样执行的完整命令（含标准输入脚本正文或可访问的脚本及参数）、断言和预期结果。逐条反查断言能否从授权命令的输出直接判断。若重定向日志，给出可执行的日志读取和统计命令，核对总数、失败、跳过、退出码；不能用退出 0 推断无跳过。要求独占或资源审计时写明已确认的执行窗口、前置证据或获取命令和停止条件。只有统计口径或命令前缀时先补全。Validator-complex 还须给出分阶段环境、依赖、证据位置和失败停止条件。
- Reviewer：使用已检查的冻结请求，确认审查阶段、范围、快照、隔离及证据；只传中性事实。修正后仍须独立新审。
- Evaluator（`astra_evaluator`）：全新无历史线程。仅给用户问题、普通访问入口、允许的试用范围、资源与权限限制、停止条件。不给答案、按钮路径、实现摘要、内部证据或历史评语。示例：“作为首次访问者，比较清单 A 和 B 为什么没有结果。请指出你实际看到的依据、无法回答之处和操作路径。只读，完成这两项即停止。” 首行 COMPLETE / PARTIAL / BLOCKED。Root 核对答案；COMPLETE 只表示找到依据。禁止复用实现者、Reviewer 或已经知道答案的线程。

## 常规结果与验证证据

Locator、Explorer 的结果第一行使用 complete / partial / blocked，附结论、证据位置及未覆盖范围；partial 明确证据缺口，由 Root 决定下一步。事实抽取升级到架构分析不由子代理自行派发。

实现报告包含 status、changes、files_changed、checks、risks、blockers。Worker 状态为 COMPLETED / ESCALATE / BLOCKED；COMPLETED 只表示实现者报告完成。Root 直接实现时提供同等事实摘要，作为审查包中的实现报告，不要求另建报告文件。

普通任务不为内部通信另建报告文件；项目、审查流程或 TaskSpec 明确要求的日志和证据产物照常保存。工具输出本身可作为普通检查证据；长日志存于授权路径，回传状态、关键片段和位置即可。strict 验证保留时间、证据路径及规定范围的前后哈希；ordinary 验证保留实际命令、退出码、输出、失败尝试及范围内文件变化，不默认要求逐文件哈希。

Validator 只处理已给出的精确确定性检查；Validator-complex 处理多阶段 host 流程和证据解释。后者遇到缺失或歧义步骤应 BLOCKED，不能自行补程序或宣称 host 不支持。TaskSpec 必须保留目标项目要求的完整调用形式，包括 CLI 输出模式、provider 和参数。两者区分请求的 tool call、实际 tool result 和 ledger/file 变化，保留失败尝试与修正后的重跑。只有所有要求都有当前通过证据才能 PASS；exit 0 本身不构成 PASS。缺依赖、无法运行或跳过必需检查返回 BLOCKED。禁止自动修复，披露生成物和意外变化。

## 工作包复盘的最小记录

对需要复盘的非平凡工作包，以及首次试用轻角色的同类任务，在既有任务或验收记录中补充下列事实，不要求另建文件，也不要求子代理读取全套协议：

- 工作包标识、任务类型、scope_id，以及适用时的 snapshot_id；关联 Root 和参与子线程/turn，区分角色与实际 model/effort，取不到运行时元数据记 unknown，不用配置值冒充实际值。
- 每次 spawn/followup 的轮次及用途；审查区分 initial（初审）、correction（修复或补证后的复审）、scope_change（需求/验收范围变化后的审查）、format_only（仅重发格式）。代码审查与 final 审查分别标注 review_kind，不把正常阶段切换算作返工。
- 实际结果及证据位置、开始/结束时间、阻塞或返工原因；运行 completed 不等于验收 PASS，未知结果不计通过。区分实现缺陷修复、材料/契约补齐、范围变化，不能按 Reviewer 数量直接推算返工次数。
- 可取得的 usage 与端到端耗时；缺失记 unknown/partial，不填零。费用需要可靠价格，缓存 token 不等于免费。复用 review.md 所述 work-package-metrics.py 和已有遥测，不为统计额外派代理。

这些是记录内容约定，不向 review-workflow 的 spec、验收状态 JSON 或 metrics spec 塞入未经支持的新字段；补充信息写在既有叙述记录中，工具输入继续遵守原 schema。比较同项目同类任务的 Root+子代理总耗时、用量和验收结果，先区分任务难度与审查阶段，再决定路由、模型或并发调整。
