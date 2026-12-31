# codex-agent-kit

将当前 Codex subagent 角色、调度协议和审查工具放在 Git 中维护，让多台机器使用同一套配置，也可以直接在 GitHub 网页或云端开发环境修改后同步。

包含 8 个 Astra 角色、4 个 LazyCodex 角色、按需读取的调度协议、7 个辅助脚本（含共享库 `_kit_common.py`），以及会话调度开关和委派相关的 hook。配置源是 `bundle/`；请在这里修改，提交后在各机器拉取并安装。

在本仓库的新会话里说「继续复盘 Codex 子代理」即可接着上次的计划分析。`python3 recap.py status` 显示本机最近一轮交接。参见[增量复盘与归档](docs/recap.md)。

## 安装

需要 Python **3.11+**、Git，以及支持本仓库配置项的 Codex。审查入口还需要 Bash。安装脚本仅使用 Python 标准库，不下载或升级 Codex，也不调用模型。

```sh
git clone git@github.com:bioShaun/codex-agent-kit.git
cd codex-agent-kit
python3 install.py             # 预览，不写入
python3 install.py --apply     # 备份、安装、回读验证
python3 install.py --check     # 0=已同步，1=待更新，2=配置/环境错误
```

目标目录按 `--target` > 当前 `CODEX_HOME` > `~/.codex` 选择，不修改环境变量。例如：

```sh
python3 install.py --target /path/to/codex-home --apply
```

安装后新开 Codex 主会话，确认角色列表和实际子会话的模型、effort，并在 `/hooks` 核对并信任 `astra_mode.py` 的两条注册、`force_fork_turns_none.py` 和 `reviewer_start_contract.py`。安装检查只证明文件及配置同步，不能证明某台机器的模型账号有权限，也不能证明实际运行时只读隔离。

若全局 `AGENTS.md` 是多家 agent 共用的符号链接，安装器默认拒绝修改链接。已经在共享指令中配置了 `astra-planner.md` 入口的机器（包括本次配置来源机器），安装、预览和检查时均追加 `--skip-instructions`。手工维护入口时，确保委派规则仅在 Astra ON 时生效，OFF 时按 Codex 原生规则调度。

## 任务范围与收尾

安装器默认将 [通用收尾规则](bundle/delivery-scope.md) 写入生效的全局指令文件，独立于 Astra 委派开关。追加工作前要核对验收条件和重大风险。按同一交付项累计两轮修正后，再继续前须简报阻塞和停止条件。非必要优化转入待办，必需验证和审查仍要完成。轮次由 Codex 在任务记录中维护，安装器不负责计数或强制停止进程。

`codex-delivery-scope` 和 `codex-agent-kit` 分别标记收尾规则和委派入口。请将个人规则放在两个区块之外。安装器保留区块外的内容，复用与模板一致的独立补丁，后续按上次安装的内容识别本地改动。收尾区块被手工改写时默认停止并提示核对。缺失或空白的指令文件可以重建。已有正文却丢失已登记的收尾标记，或标记不成对、重复、交叉时需先手动整理。使用 `--skip-instructions` 时两个区块都不写入，需自行维护。

## 当前会话的调度开关

安装或升级后新开一次 Codex 主会话，先在 `/hooks` 确认 `UserPromptSubmit` 和 `SessionStart` 下的 `astra_mode.py` 均已启用并受信任。之后在**对话框**中单独发送一条小写消息即可，无需重启。命令会作为普通消息提交给模型，可能消耗少量 token。在句子里提及命令不会触发切换。

| 消息 | 当前会话的效果 |
|---|---|
| `astra status` | 查看当前调度模式。新会话默认为 ON |
| `astra off` | 按 Codex 原生规则决定是否委派。跳过 Astra 角色路由、TaskSpec 和自动审查要求，停止强制改写 `fork_turns` 和注入 Reviewer 提醒 |
| `astra on` | 恢复 Astra 调度和上述两项 hook 行为 |

切换只影响之后的调度，保留已运行的子任务、原生 subagent 能力、个人和项目的其他约束及可选的任务恢复模块。已加载的角色、模型默认值、历史上下文和权限仍保留。显式选择某个自定义角色时，该角色自己的指令仍有效。

`UserPromptSubmit` 每轮读取模式，`SessionStart` 在 resume 和 compact 时恢复模式。OFF 用安装目录下的空目录 `.astra-mode/<session_id>.off` 表示，ON 移除此标记。模式标记不保存消息，不修改全局配置。相同安装目录和相同会话 ID 共用状态。没有收到本轮状态确认或出现超时时，检查 `/hooks`、安装目录写权限，再用 `astra status` 核实。

## 更新与云端编辑

1. 在 GitHub 网页、Codespaces 或本地编辑 `bundle/agents/*.toml`、`bundle/config.toml`、`bundle/hooks/` 或协议入口 `bundle/astra-planner.md`、`bundle/protocols/` 专项协议，提交到仓库。
2. 各机器在克隆目录运行：

   ```sh
   git pull --ff-only
   python3 install.py
   python3 install.py --apply
   python3 install.py --check
   ```

3. 新开主会话。进行中的审查绑定了整套协议和辅助脚本哈希，应先完成再更新。旧的单文件协议升级后，原审查包会被拒绝，不能沿用旧哈希冒充当前审查。

本仓库不会后台自动拉取或替你提交本机配置。云端仓库是配置源；每台机器在明确执行安装时更新。首次安装会备份并替换同名角色/脚本；后续安装发现这些文件被本机修改时会拒绝覆盖。优先把修改同步回仓库；确需采用仓库版本时，用 `--overwrite-local --apply`，旧文件仍会备份。

## 安装内容和边界

| 内容 | 安装行为 |
|---|---|
| `bundle/agents/*.toml` | 安装全部 12 个角色并显式注册；保留其他角色 |
| `bundle/config.toml` | 合并其中的审查模型、`[features] hooks = true`、子代理开关与默认子模型、并发参数 |
| `bundle/astra-planner.md`、`bundle/protocols/manifest.json` 及其专项协议 | 安装完整协议集，按实际安装目录替换路径占位符；受管文件支持漂移检查和备份 |
| 7 个辅助脚本 | 安装到目标目录根部（含 `_kit_common.py`）；脚本通过相邻文件定位依赖 |
| `bundle/hooks/astra_mode.py` | 注册 UserPromptSubmit 和 SessionStart，供委派 hook 共用会话状态 |
| `bundle/hooks/force_fork_turns_none.py`、`reviewer_start_contract.py` | 合并 PreToolUse 和 SubagentStart 条目，OFF 时不改动调用和子代理上下文 |
| 全局指令 | 由 `bundle/delivery-scope.md` 与 `bundle/delegation-entry.md` 模板更新两个独立区块，非空 `AGENTS.override.md` 优先，否则使用 `AGENTS.md` |
| 本机记录 | `.codex-agent-kit.json` 保存受管文件及收尾规则的哈希，`backups/` 保存每次修改前的版本 |

已有主模型、provider、登录、API、MCP、插件、权限和项目 trust 配置保持原值。首次合并需要修改 `config.toml` 时，会重新序列化 TOML：**值保留，注释与格式不保留**，原文在备份中；配置已经一致时不重写文件。输出只列文件名，不打印配置或密钥。

仓库不包含完整的本机 `config.toml`、认证、会话记录、模型目录或个人全局指令。新机器请单独配置登录/provider 和主模型。模型标识沿用当前部署，不自动降级或替换；具体支持由目标机器的 Codex/provider 决定。

| 角色 | 模型 | effort |
|---|---|---|
| `astra_locator`、`astra_validator` | `gpt-6-luna` | low |
| `astra_worker_fast` | `gpt-6-luna` | medium |
| `astra_explorer` | `gpt-6-luna` | high |
| `astra_worker`、`astra_validator_complex` | `gpt-6.2-sol` | medium |
| `astra_evaluator` | `gpt-6.3-astra` | high |
| `astra_reviewer`、三个 `lazycodex-*-reviewer` | `gpt-6.2-sol` | high |
| `lazycodex-qa-executor` | `gpt-6-luna` | high |

Root 的模型和推理强度由本机配置和会话选择决定，以当前会话实际加载的值为准。只切换主模型时无需重装本套件。修改角色或协议后，运行 `python3 install.py --apply` 和 `python3 install.py --check`，再新开会话验证。

### 首版试用与纠正

客户界面和解释性报告首次可用时，由全新 `astra_evaluator` 只看用户入口，按问题独立试用一次。Root 对照来源核实后再批量推广、送整包审查或宣告完成。试用题与核对依据分开，参见[脱敏样例](docs/user-trials.md)。

待复审的修复标为 `pending_review`，保留失败计数。收到通过回执后在新草稿更新原批次；历史 `passed` 需要匹配的回执。对约定等复审后再提交的正式计算和发布，按[执行前核对](bundle/protocols/review.md#执行前核对)运行 `before-action`。它不会拦截绕过该命令的操作。

升级前先结束在途审查；在途旧包不能跨工具或协议版本使用，但 `goal_history` 中已关闭目标的历史回执在升级后仍可校验自身哈希并回放。多轮审查推荐用 `review-workflow.py series`（`init`/`goal`/`prepare`/`receive`/`status`）自动维护 `prior_returns`、`baseline_manifest` 和 `goal_history`。新建 spec 需要 [user_check](bundle/protocols/review.md#用户效果证据)，第四次退回起还需 `reassessment.previous_stop`。`review-workflow.py route` 给出[停派与接管判断](bundle/protocols/execution.md#重复失败与接管)，不会自行终止进程、切换模型或修改任务。旧会话如未加载新角色，不能把已有实现线程当作独立试用者。

用户可见的复审从第二次退回起提供 [goal_history](bundle/protocols/review.md#按目标记录修正历史)。同一目标跨工作表、语言和入口累计，执行 `route --history draft.json`，在修正前检查 action。用户可见的 final 需要 [delivery](bundle/protocols/review.md#交付入口核验)。先审后发的包可以标记 pending，发布获准后再对真实入口执行 `verify-delivery`。审查通过与交付版本匹配单独记录。

默认子模型为 `gpt-6-luna/low`，审查模型为 `gpt-6.2-sol`，最多 3 个并发子代理。LazyCodex 角色仅用于相应工作流；其技能/`omo` 等外部工具不随此仓库安装。

资源调度、重任务阈值和临时目录规则由各机器的用户级及项目级 `AGENTS.md` 维护。调度协议和角色遵循当前环境的适用规则，由 Root 在 TaskSpec 中显式传给子代理；本仓库不统一要求安装特定调度工具。测试只使用本仓库 `.work/` 下的小型隔离目录。

## 条件委派与用量核对

Astra ON 时，Root 先打通用户可试用的路径，共用昂贵读取或一次验收的实施步骤合并。独立任务能减少等待或隔离大量探索上下文，且收益超过交接成本时，按任务类型委派。简单、强耦合或写入冲突的任务由 Root 处理。使用 `--skip-instructions` 时需自行维护同等的条件委派入口。

按[实际风险](bundle/protocols/execution.md#按风险分流)决定是否送审。局部等义展示可直接验证；改变统计含义、行为、风险不明或项目指定必审时独立审查。普通代码修正提供上轮快照和处理证据后可[增量复审](bundle/protocols/review.md#派发前就绪检查与复审归因)，仍核对所有文件哈希。初审、strict、final 和范围变化保留完整审查。

`python3 work-package-metrics.py --spec WORK.json` 沿用 `threads[].role` 的 `root` / `child` 输入。Guardian 和业务子代理都填 `child`，明确列出参与本工作包的轮次。输出的 `threads[].kind` 和 `by_thread_kind` 根据日志来源区分 `root`、`guardian`、`delegated` 和 `unknown`。`by_role_model` 保留原有父子分组；两种汇总包含相同请求，不能相加。工具不会自动发现遗漏的线程或轮次。

## 协议按需读取

`astra-planner.md` 是短入口：普通问答不加载专项协议；委派读取角色路由与 TaskSpec；实施和验证读取执行协议；独立审查才加载完整的审查契约。专项协议通过相对链接定位，安装到不同用户名、目录或服务器时保持可用。

`protocols/manifest.json` 是受管协议清单。新增专项文件时同时更新清单和入口路由。审查工具对清单本身、入口及全部列出的文件计算组合哈希，避免只修改专项规则却仍接受旧审查包。工具读取文件校验版本，不等于要求模型通读所有协议。缺少清单或任何列出的文件时校验失败。

长任务 compact 恢复模块可用现有安装器部署：

```sh
python3 install.py --with-context-recovery                 # 预览
python3 install.py --with-context-recovery --apply         # 备份并安装
python3 install.py --check                                # 后续检查会记住模块已启用
```

共享全局 AGENTS.md 的符号链接环境继续加 `--skip-instructions`。安装后在 Codex `/hooks` 信任恢复 hook，并新开会话。新安装的恢复 hook 使用 `python3` 和脚本路径，不绑定安装时的解释器。已有 registration 若与磁盘上的受管 handler 一致（含旧的绝对解释器路径）会原样保留，升级后不必重新信任。完整步骤和任务状态用法见 [上下文恢复部署](docs/context-recovery.md)。脚本与协议随仓库同步，任务状态留在对应项目内，不随配置部署搬运。

## Astra ON 时的子代理 fork_turns 护栏

`bundle/hooks/force_fork_turns_none.py` 是一条 PreToolUse command hook。Codex 在省略 `fork_turns` 时默认继承父会话全部历史。参数还不是 `"none"` 时，hook 复制完整的原始 `tool_input`，只把 `fork_turns` 改成 `"none"`，并同时返回 `permissionDecision: "allow"` 和 `updatedInput`。已经是 `"none"` 时不输出、直接放行。输入无法解析，或事件明显不是这次验证过的调用时，失败开：退出码 0、没有 stdout，也不打印回溯。失败的改写不会改变原来的派发；非零退出或拒绝派发会把解析错误变成一次失败的委派。

这是护栏，不是隔离边界。安装后必须在 `/hooks` 中按当前定义信任一次。Codex 0.160.1 的 `multi_agent_v2` 上，实际 `tool_name` 是 `collaborationspawn_agent`，matcher `^collaborationspawn_agent$` 能完成改写。同一次测试里 `^Agent$` 和 `^spawn_agent$` 都没有触发，因此安装器不写入这两个 matcher，脚本也不把 `Agent` / `spawn_agent` 当成别名。顶层 `agent_type` 表示调用者（Root 上没有该字段，子代理里是角色名），hook 不读取它。子代理再派生子代理的路径没有在这次测试里验证。详见 [issue #4](https://github.com/bioShaun/codex-agent-kit/issues/4)。那次信任是通过 app-server 写入的，没有在 TUI 里操作 `/hooks`。

安装器还会注册 `SubagentStart` hook。启动 `astra_reviewer` 时，它会提醒 Reviewer 按 TaskSpec 指定的类型输出首行状态。安装后在 Codex `/hooks` 中检查并信任这条 hook。Root 仍会核对首行格式和审查类型。

安装器优先沿用受管 hook 所在的文件。两份配置各有受管 hook 时，需要手动协调来源。首次安装时，若只有 `config.toml` 含事件处理器，安装器会把四条受管 hook 写入内联表。其他情况下写入目标目录下的 [`hooks.json`](https://developers.openai.com/codex/hooks)。用户添加的 hook 会保留。受管条目的本地改动需要显式指定 `--overwrite-local`。受管命令和用户处理器共用一个 matcher 组，或自定义包装命令引用受管脚本或留有安装标记时，需要手动协调，以保留用户的其他操作。内联合并会重排 TOML，原始配置和注释可在备份中查看。

## 备份与恢复

安装输出会显示 `目标目录/backups/codex-agent-kit-时间戳/`。目录权限为 `0700`，备份文件为 `0600`，其中可能包含目标机器原来的私有配置，不能提交到仓库。

修改失败时脚本尝试恢复本轮已经写入的文件；若发现并发修改则保留并报告。不要同时运行多个安装器或在安装期间编辑目标配置。机器断电或进程被强杀时不能保证整批原子性，应依据备份检查后恢复。

手工恢复时先停止配置编辑：按备份 `manifest.json` 的文件清单，把备份里的原文件复制回目标位置；`before` 为 `null` 表示此前不存在，确认没有后续修改后移除本次新增文件。安装器不提供会覆盖后续修改的一键回滚命令。

## 开发验证

```sh
python3 -m unittest discover -s tests -v
bash -n bundle/review-readonly.sh
```

GitHub Actions 会执行相同的离线检查，不读取账号凭据或调用模型。请参见 [配置说明](docs/configuration.md) 与 [Codex 宿主兼容性与历史实测记录](docs/codex-host-notes.md)。
