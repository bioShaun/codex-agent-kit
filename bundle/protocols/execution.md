# 执行、预算与并发

## Root 的执行顺序

1. 读用户目标、AGENTS.md 与域文档，判断信息缺口和是否委派（独立问题才并行）。
2. 按 [TaskSpec](tasks.md) 确定边界、公共接口和验收条件，不把模糊需求交给 Worker-fast。
3. 采集执行前状态并登记唯一写入者；保留既有未提交修改。
4. 写入停止后核对实际变更。必要检查由 Root 或 Validator / Validator-complex 执行，保留原始命令、退出码、输出、失败尝试和重跑证据。
5. 按下文风险分流决定是否送审；需审时冻结中性证据并启动 fresh Reviewer。strict gate 须使用 `review-readonly.sh` 并取得运行时权限证据。
6. 接受前再次核对审查对象未漂移，汇报完成项、验证证据和未覆盖范围。

终审前只针对本轮改动相关的已知失败面确认证据（如权限/限额、取消与授权撤销、继承上下文、首次持久化与恢复、结果解析边界、路径/挂载别名），不把清单当成所有项目必跑项。修正轮次随包附带 finding→变更→验证映射。未齐备所有运行证据前可用 `review_kind=code`，不得冒充 final。

## 按风险分流

- **可直接验证（免审查包）**：仅局部纯展示（排版、配色、等义示意）、文案或机械配置调整，确认不改变含义、交互、执行行为或数据且无必审要求。用真实样例核对，执行适用的试用和交付回读，不记为独立 PASS。
- **必须独立审查**：统计标签可能改变理解、新增分类或省略限制、行为或业务口径变化、公共接口、权限、并发、锁、持久化、数据完整性及风险不明。混合改动按最高风险处理，不得拆改规避。

## 用户效果验收

方向未定且推广代价高时，先做单个真实样板、完成一次独立试用并提供预览及取舍。客户界面、解释性报告或已有误读反馈的改动，将“首个样板能打开”作为试用起点，按[试用要求](tasks.md#派发前核对)派一次 `astra_evaluator`；Root 对照原始需求和独立来源核对后，才能批量推广、送整包审查或宣告完成。无依赖计算、局部测试和标明未完成的授权预览可并行。

1. **列问题与入口**：按用户原话写明必须回答的问题、实际入口和能区分好坏的样例（多项目覆盖有实质差异的输入类型）。
2. **首版即试用**：按普通用户权限只看交付物作答并记录画面/原文依据，再用独立来源对照。必须靠口头补充、日志或源码才能读懂核心答案的先修；资料不足明确标未知，不推断为零。
3. **对照易混样例**：至少核对一对易混路径（如“从未有记录” vs “有记录但被过滤”），保留最小脱敏证据。
4. **先修核心缺口**：影响核心使用的缺口修完复验后再整包审查；按[用户效果证据](review.md#用户效果证据)记录 `user_check`。
5. **交付回读**：从用户最终收到的文件、解压目录或服务入口重新验证关键操作和版本；多入口逐项核对，不拿构建目录替代。按[交付入口核验](review.md#交付入口核验)区分已审、已发布和已回读。

盲测尽量用无提示试用：只给问题、入口和边界，不给答案或路径。记录卡点和误读后再由 Root 对照来源。无法独立试用时标注仅自测（必需试用缺失则 blocked）。

## 首次退回后的纠正

收到 `REQUEST_CHANGES` 后，先从缺陷提取要保护的业务条件、共用入口和相邻输入形态，写入修复 TaskSpec。验证原触发例和最易受影响的相反场景（应放行/应拒绝、重叠/未命中、失败后旧结果保留）。每次修正记录变更、验证位置和未关闭 findings。

每次退回**动手前**先读 `receive` 的 `next_action`：
- **第 2 次**：对照用户目标、剩余模块与上轮覆盖。
- **第 3 次起**：在下一版 spec 写[重评记录](review.md#纠正计数与目标重评)，并在 `reason` 中区分反例来源（当前规范输入 / 明确承诺兼容 / 真实生产依赖 / 未承诺历史变体）；未承诺变体先评估明确拒绝与迁移成本。
- **第 4 次起**：核对上轮停止条件并填写 `previous_stop`。
- **第 5 次起**：补充 `strategy` 与 `scope_check`，先对照原始任务边界检查改动文件与范围是否溢出，并在 `strategy` 中写明继续适配与明确拒绝、拆分出当前变更或回退扩改的比较及弃选理由。

`stop_when` 须区分局部验证、待复审正式计算与待授权发布；提交前按[执行前核对](review.md#执行前核对)运行 `before-action`（排队也算提交）。

## 控制读取和状态检查

大范围检索先取文件名、命中数和位置再读片段；避免在单次命令中拼接多个长文件读取或宽泛搜索，防止输出截断后反复重读同文件；长日志先定位失败、退出码和关键证据。优先用完成通知，等待期间推进独立工作；无通知时合并状态查询。

## 重复失败与接管

同一用户问题连续两版仍无法回答传 `--unresolved-previews 2`；两轮不同缺陷纠正后核心目标仍无进展传 `--stalled-reviews 2`。每轮纠正后、下次写入或派发前运行：

```sh
python3 @@CODEX_HOME_SHELL@@/review-workflow.py route --history draft.json
```

按同一用户目标跨字段、入口和会话累计，不得重置；换人或改名不清零。多目标取最严格动作：
- `await_review`：待复审批次记 `pending_review`，保留失败计数，只送审或等回执。
- `retry`：允许一次有新依据的纠正；逐目标检查 `required_owner`，接管后的 `retry` 只允许 Root 修复或明确重评，不能重新派 Worker。
- `check_outcome`：停下纠正循环，回到用户原问题核对效果与缺口。
- `root_takeover`：停止派 Worker，确认原写入者停止后由 Root 复现并亲自修复。接管后单独计算 Root 的修复失败，保留此前历史；`required_owner=root` 持续生效，直到 Root 验证 `passed` 或明确 `replanned`，不能转回 Worker 重置计数。
- `replan`：Root 连续两次失败或命中暂停条件，停止原方案并换思路、暂缓或询问业务取舍。

工具不自动取消任务、改模型或授写权限；触发停派时在决策/checkpoint 中记录证据、计数、接管者和恢复条件。

## 升级、预算与终止

需决定需求/接口/架构、修改实质超出 ownership，或同一假设连续两次失败且无新证据时升级。

- **advisory**（默认）：记录开始和下次评估时间（180 秒作窄任务起点），到点评估进展但不自动中断。
- **hard**：启动前写明 UTC `startedAt`、`deadline` 和取消能力；等待不超过 `min(60 秒, 剩余时间)`。到期发出中断并确认终态，延长须在原 deadline 前记录原因。

取消或接手前必须先确认原写入者及相关进程停止。文本 `STOP` 与 `interrupt_message` 均非硬取消执行器。

## 并发与权限

同一 cwd 同时最多一个写入者（含会生成文件的 Validator）；并行写入须用隔离工作目录并单独整合验证。

四个只读 Astra 角色（`astra_explorer`、`astra_locator`、`astra_evaluator`、`astra_reviewer`）在 TOML 中声明 `read-only` 并通过 `[features]` 禁用 `apps`/`plugins`/`memories`/`request_permissions_tool`（保留 `shell_tool`），但角色 `sandbox_mode` 仍可能被父会话覆盖；不能仅凭 TOML 宣称隔离。版本差异与实测历史见仓库 `docs/codex-host-notes.md`。

需要文件系统隔离的 strict 审查必须使用 `review-readonly.sh`。新包 spec 必填 `budget`（正整数 `timeout_seconds` ≤ 86400、正整数 `review_seconds`、非空 `reason`，至少为父入口预留 60 秒）。从被审查项目 cwd 运行：

```sh
bash @@CODEX_HOME_SHELL@@/review-readonly.sh review-round-1 --artifacts review-run-1 > review-events.jsonl 2> review-stderr.log
```

`review-readonly.sh` 在 `codex exec --sandbox read-only`（父 low effort）下启动 fresh `astra_reviewer`，并通过 `run-bounded.py` 管理进程组时限（TERM + 10 秒宽限 + KILL；退出 124 超时、137 强杀需查残留）。默认将临时目录建在 `--artifacts` 内（或 `REVIEW_READONLY_SCRATCH_BASE`），避免污染项目 cwd。兼容旧 JSON 入口仍使用 `REVIEW_READONLY_TIMEOUT`（默认 600 秒）。strict 失败不能降级为 behavior-only PASS；接受前须核对父子双方权限探针与 `timing.jsonl`。
