# 拒收回落（2026-12-27）

代码：`agent/policy/deny_ledger.py` + `agent/policy/gate.py::exec_gate`（裁决在 `policy/approval.py`，由 `tools/spec.py` 统一套到每个工具上）。

## 行为

1. 闸门拒绝（sealed，或 ask 下主人点了拒绝）时，工具不抛错，返回结构化 JSON 给模型：
   `{"denied":true,"action":…,"reason":"sealed|owner_denied|level_unavailable|approval_unavailable","level":…,"attempt":n,"denials_this_turn":n,"max_denials":3,"hint":"换方案：…"}`。整轮不失败。
2. 同一线程同一轮里，**同动作 + 同参数**（内容哈希）再提：直接返回 `{"denied":true,"repeat":true,"short_circuited":true,…,"hint":"已拒收，勿重试…"}`，**不再问闸门**（事件 `tool_gated` 带 `short_circuit:true`）。
3. 每轮拒收上限常量 `DENY_MAX_PER_TURN = 3`（环境变量同名可改；被短路的重复也计数）。超限后返回 `exhausted:true`，hint 要求停止调工具、向用户说明；模型据此正常收尾，不报错。
4. 账本在每次根 run 开始（`LoopEventHandler.on_chain_start`）和 `set_thread_level` 时清零。
5. 系统提示里有“被拒收时”一段：读 reason/hint、换办法、不重提、不自己改审批等级。

## 与 OpenMausBot 对比

| 点 | OpenMausBot | 我们 |
|---|---|---|
| 拒收后模型能换方案 | 有（从协议文档读到 team-refused-handoff / 拒收回落） | 有，结构化 JSON + 提示词 |
| 原样重试防护 | 没读到具体机制，不下结论 | 账本短路 + 上限常量 |
| 上限 | 没读到数值 | `DENY_MAX_PER_TURN=3`，可配 |
| 账本持久性 | 未知 | **进程内**；副本重启、中断续跑后清零 |

OpenMausBot 一栏只来自公开审计材料，非源码，可能不准。

## 已知限制

- 工具 `set_thread_level` 只能把等级改严；放宽只有界面「设置 → 权限 → 审批等级」一个入口（2026-12-28 封死）。
- 账本不跨副本、不持久。
- 模型自觉很强：默认提示词开启时，压测里模型自己不重发相同调用，短路分支触不到。验收时用测试开关 `AGENT_DENY_PROMPT=off` 去掉那段提示词才演示出短路与上限（生产不要开）。
