# Agent loop 对照 OpenMausBot：本机验收记录

日期 2026-12-27。对照表见 [`loop-omb-mapping.md`](loop-omb-mapping.md)。
验收环境：隔离实例（不碰 :2024 / :3080 现网集群）——后端 `langgraph dev :2200`，
`AGENT_LOOP=omb`，`AGENT_CONTEXT_WINDOW=3000`（调小以便折叠可触发）；前端是
`agent-chat-ui` 的拷贝跑在 :3090、`NEXT_PUBLIC_API_URL=http://localhost:2200`（页头显示 localhost:2200）。
LLM 为真模型，sandbox 为真沙箱。证据在 `tools/evidence/loop-omb-20261227/`。

## 1. 自动化测试（`env -i`，无 PG/网络）

| 套件 | 结果 |
|---|---|
| `tests/loop_conformance.py`（原 16 条 spec 驱动 + T8 闸门事件 + T9 开关），`AGENT_LOOP` 未设 | 19/19 PASS |
| 同上，`AGENT_LOOP=omb` | 19/19 PASS |
| `tests/loop_omb_tests.py`（O1 步数上限/收尾提示、O2 超时、O3 折叠/配对/thrash、O4 事件日志、O5 工具结果限长、O6 工具异常回给模型） | 21/21 PASS |

## 2. 点击验收（:3090，侧聊「侧聊 6」，真模型）

| # | 验收项 | 做法 | 结果 | 证据 |
|---|---|---|---|---|
| A | 斜杠技能成功，对话式呈现 | 输入 `/sha256 omb-ui-1` | 模型调 `run_skill(name=sha256.py, skill_args=omb-ui-1)`，正文是「`omb-ui-1` 的 SHA-256 是…」；原始输出在折叠的 Tool Result 里 | `1-slash-success.png` |
| B | 斜杠技能失败，对话式呈现 | 输入 `/fetch http://nonexistent.invalid/x` | 脚本 traceback 只在 Tool Result 卡片里；正文是「没抓到内容，请求被拒绝了（HTTP 403）…」，不含 traceback，并如实标明推断 | `2-slash-failure.png` |
| C | 可拆任务默认派子对话（无关键词触发） | 「帮我同时查两件事：东京天气和美元兑日元汇率，查完汇总」 | 主 agent 自行派出 2 个子对话（`spawn_subconversation`），任务面板出现两条 | `3-dispatch-echo-taskpanel.png` |
| D | 子对话结果回显到派发对话 | 同上，等子对话结束 | 主对话时间线出现「子对话已完成」卡片（含 sub_id/任务/结果），任务面板同步「已完成 · 侧聊 6」；每个子对话恰好一条 | 同上 |
| E | 长对话触发折叠并继续 | 把窗口压到 3000 token，在同一侧聊再发一条 | `compaction` 事件：tokens 3249→1724，折叠 22 条；之后继续正常回答，且能说出折叠前的暗号 CODE-UI-7 与最早的哈希对象 | `4-compaction-continue.png`，`events-excerpt.jsonl` |

API 级补充（同一实例）：窗口 6000 时，5 轮长消息触发 3 次 `compaction`（6620→5226、7411→5380、5400→3230），
模型回答「第 1 轮的内容我现在看不到」——**折叠摘要会丢细节**，这是摘要压缩的固有代价（OMB 同理，OMB 靠摘要+摘录兜底）。

## 3. 事件日志实测（`events-excerpt.jsonl`，27 行节选）

覆盖 `run_started / step / message / tool_proposed / tool_gated / tool_executed / compaction /
child_spawned / child_finished / run_finished`。`child_finished` 的 `echoed:true` 对应回显消息写入成功。
`child_spawned` 与 `child_finished` 的 thread_id 都是**派发对话**，便于按线串起来。

## 4. 验收中发现并修掉的问题

1. **斜杠技能的参数从未传给脚本**（旧 bug，与 loop 无关）：LangChain 把参数名 `args` 改写成 `v__args`
   （数组），`**_extra` 把它静默吞掉，所以 `/sha256 hello` 算的永远是空串。改名为 `skill_args`（a2610b7）。
2. 工具异常原先会让整轮失败（`TypeError` 直接冒出）；omb 路径改成一行 ToolMessage 回给模型（O6）。

## 5. 未做 / 未验证 / 已知差距

- **步数上限后不自动续**（OMB M-09 的 continuation）：到上限只有收尾提示+终止，没有自动续跑。
- 重启策略、`foldBackstop` 的持久化重放：不适用（我们的 checkpoint 在 PG，副本无状态）。
- OMB 源码只有 bundle 后的 minified `index.js`，对照表里的机制是读它与 `runtime-contract.md` 得来，无 `.ts` 源码可逐行比。
- 点击验收只在单副本 :2200 上做；**4 副本 + caddy 集群（:2024）上未跑 omb**，`with_config(callbacks)` 在多副本下的行为未验证。
- 失败的技能输出在折叠态的 Tool Result 卡片里仍预览前几行 traceback（可展开的详情里，不在正文）。
- 折叠摘要会丢细节（见上）。
- 语音管线、设置页、审批、任务面板之外的功能未做专门回归（侧聊/审批/检查点由 conformance 覆盖）。
