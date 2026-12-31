# Agent Note: 不再使用散文关键词子串断言守护协议

Status: rejected — 改措辞即失败，却拦不住断链、配置漂移、重复段落与逻辑漏洞。

## Problem

[test_protocols.py](../../../../tests/test_protocols.py) 原本包含大量 `assertIn('纯展示', text)`、`assertIn('截断', text)`、`assertIn('完成通知', text)` 等中文散文关键词断言。它们和仓库自己随附的 `lazycodex-code-reviewer` 反对的 brittle prompt tests 属于同一类反模式：协议一做正常瘦身或润色就大面积误报，而真正忽视的工程缺陷（子代理 hook 泄漏、`PYTHONSAFEPATH=1` 崩溃、`goal_route` 接管后循环重置、`.agents/notes` 断链风险、角色数量描述过时）一条也没拦住。

## Proposal

每增改一条协议规则，就在 `tests/test_protocols.py` 里加若干 `assertIn("新规则关键词", ...)`，以此保证规则“存在”。好处是编写成本低；代价是锁死表述、阻碍协议瘦身，并制造“覆盖率很高”的虚假信心。

## Alternatives considered

**用 SSOT 结构一致性校验替代散文子串断言（已采用）。** 在 [test_protocols.py](../../../../tests/test_protocols.py) 中改为校验可机读不变量：`manifest.json` 与 `bundle/protocols/*.md` 一一对应、仓库内所有相对 Markdown 链接与锚点真实存在、`README.md` 和 `delegation.md` 的角色模型表与 `bundle/agents/astra_*.toml` 完全一致、跨协议无大段逐字重复、每个 `astra_*.toml` 满足禁止再派生与只读 feature 禁用边界，以及托管指令模板可干净安装。

**把行为回归补到真正的执行边界上（已采用）。** 对 Hook、状态机、安装器、launcher 和统计脚本补对抗测试（`PYTHONSAFEPATH=1`、`session_id=null`、子代理 `SessionStart`、接管后交替失败、升级后历史回执回放、`run-bounded.py --`、`review-readonly.sh` 临时目录与失败阶段记录）。

## 重议条件

仅当某个字符串本身就是**机器解析契约**（例如托管区块起止标记、Reviewer 首行状态 `PASS (code)`、传给 Reviewer 的 `Prepared review workflow package:` 标记或安装模板占位符 `@@CODEX_HOME@@`）时，才允许对精确字面量做断言。自然语言指导语不再写子串锁定测试。
