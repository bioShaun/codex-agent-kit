# Codex 宿主兼容性与历史实测记录

本文档集中保存 Codex 版本源码核对、历史实测耗时和已知宿主限制，避免将考据信息混入每次 Root 加载的运行时协议。协议中的硬规则以 `bundle/` 为准；本文档不替代目标机器上的运行时验证。

## 源码核对基线（`rust-v0.166.0`）

- [角色可应用的覆盖字段](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/agent/role.rs)：角色 TOML 中的 `[agents] enabled = false`、`sandbox_mode` 与 `approval_policy` 在该基线中不会应用到子代理。
- [子代理权限快照继承](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/agent/child_config.rs)：父会话权限快照会覆盖子代理权限；同一写入会话内的“只读角色”仍只是行为约定。
- [子代理登记与 Root 计数](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/agent/registry.rs)与 [agents / Multi-Agent V2 并发换算](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core/src/config/mod.rs)：
  - `[agents] max_concurrent_threads_per_session = 3` 只统计已派生子代理，不含 Root（旧别名 `agents.max_threads` 本套件不写入）。
  - `features.multi_agent_v2.max_concurrent_threads_per_session` 按包含 Root 的总会话线程计数，不可与前者混用。
- [OpenAI Subagents 文档](https://learn.chatgpt.com/docs/agent-configuration/subagents)、[配置参考](https://learn.chatgpt.com/docs/config-file/config-reference)、[Hooks 文档](https://developers.openai.com/codex/hooks)。

## 历史版本行为差异

- **0.149.0-alpha.4.1**：[openai/codex#40278](https://github.com/openai/codex/issues/40278)（仍开放）报告 `followup_task` 曾将全权限子代理重置为 read-only/on-request；尚未在 `0.166.0` 基线复测，因此协议要求复用 Worker/Validator 后先确认写权限。
- **0.154.0**（配置源服务器历史观察）：即使未传 `--yolo`，`workspace-write` Root 下的 `astra_reviewer` 仍能写入工作区，`astra_locator` / `astra_explorer` 元数据也显示 `workspace-write`。不证明其他机器或新版本行为。
- **0.160.1 `multi_agent_v2`**：[issue #4](https://github.com/bioShaun/codex-agent-kit/issues/4) 实测 PreToolUse 的 `tool_name` 为 `collaborationspawn_agent`；`^Agent$` 与 `^spawn_agent$` 未触发，故安装器只注册 `^collaborationspawn_agent$`。该测试中信任通过 app-server 写入，未在 TUI 中点击 `/hooks`。
- **0.162.0+**：整数 `fork_turns` 不再表示最近 N 轮，按全部历史处理，仅接受 `none` / `all`（[openai/codex#51329](https://github.com/openai/codex/pull/51329)、[spawn.rs](https://github.com/openai/codex/blob/rust-v0.162.0/codex-rs/core/src/tools/handlers/multi_agents_v2/spawn.rs)、[发布说明](https://github.com/openai/codex/releases/tag/rust-v0.162.0)）。
- **0.164+**：角色层 `[features]` 支持关闭 `apps`、`plugins`、`memories`、`request_permissions_tool`（及可选 `shell_tool`）。本套件四个只读 Astra 角色（`astra_explorer`、`astra_locator`、`astra_evaluator`、`astra_reviewer`）已关闭前四项并保留 `shell_tool`。
- **0.170.0**：官方文档（2026-11-19）称自定义代理可覆盖默认沙箱，但父会话实时覆盖仍优先；本机 0.170.0 角色默认值仍待实测。

## Strict 审查耗时历史参考

- **2026-09-20**：`astra_reviewer`（`gpt-5.6-sol/high`）完成一次 strict 审查耗时 115–524 秒，广泛审查多超过 400 秒；父入口自身约 30–50 秒。原默认 420 秒曾两次截断无 verdict，故旧兼容入口默认 `REVIEW_READONLY_TIMEOUT=600`。
- **2026-09-22**：已完成父子配对的额外耗时中位数约 133 秒，仅作估算 `budget` 的参考，不代表每次固定开销。新包须在 `spec.json` 显式填写 `budget`（至多 86400 秒，且为父入口至少预留 60 秒）。

## 待在真实 Codex 宿主复测项

1. **`SubagentStart` 的 `session_id` 归属**：确认 `SubagentStart` 事件里的 `session_id` 是父 Root 会话 ID 还是子线程 ID。若是子线程 ID，则 `astra off` 对 `reviewer_start_contract.py` 不会生效，需要改用父会话映射或提示词层约束。
2. **升基线后的 spawn matcher**：升级 Codex 后按 issue #4 方法复测 `collaborationspawn_agent` 与是否新增 `Agent` / `spawn_agent` 事件名。
3. **默认沙箱覆盖**：在目标版本下实测 `workspace-write` Root 派生的只读角色是否仍继承写入权限。
4. **`followup_task` 权限保持**：验证 `0.166.0+` 是否仍存在 #40278 的权限降级现象。
