# 配置加载与项目约束

- Root 在每个主会话首次委派、实施、验证或审查时读取 `astra-planner.md`，按入口加载本轮所需专项协议；协议更新或 compact 丢失规则时补读。子角色不读本协议，以自包含 TaskSpec 为准。
- 八个 Astra 角色安装于 `@@CODEX_HOME@@/agents/`，不绑定项目路径或测试命令。项目级配置可能覆盖用户级同名角色；配置、provider 或宿主版本变化后须核对实际运行元数据，不以自述或安装成功代替运行时验证。
- 全局脚本（`_kit_common.py`、`review-readonly.sh`、`run-bounded.py`、`review-contract.py`、`review-workflow.py`、`work-package-metrics.py`、`context-state.py`）保持在 `@@CODEX_HOME@@/`。`review-readonly.sh` 须从被审查项目 cwd 调用；传 `--artifacts` 时临时目录建在产物目录内（或使用 `REVIEW_READONLY_SCRATCH_BASE`），否则回退到 cwd。
- 另有 `lazycodex-*` 角色时仅用于对应工作流，不默认与 Astra 重复叠加；项目强制门禁不得省略。
- 资源调度工具、重任务阈值、日志与临时目录规则由用户级和项目级 AGENTS.md 定义，由 Root 在 TaskSpec 中显式传递。所需本地工具缺失时报告规则来源和未执行的检查，不记为失败；不擅自终止他人任务或扩大额度。

## 参考

- [OpenAI Subagents 文档](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- [OpenAI 配置参考](https://learn.chatgpt.com/docs/config-file/config-reference)
- [Hooks 文档](https://developers.openai.com/codex/hooks)
- Codex 版本源码核对与历史实测记录见仓库 `docs/codex-host-notes.md`。
