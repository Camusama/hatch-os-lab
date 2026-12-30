# Agent loop 对照表：OpenMausBot → hatch-os-lab（2026-12-26）

定调（用户）：**loop 层完全参考 OpenMausBot**。本表先把 OpenMausBot 的 loop 行为语义逐项落成
「它的机制在哪 → 我们的实现点 → 照搬 / 映射 / 不适用 + 原因」，再按表改
`agent-backend`。不是逐行翻译 TypeScript：云形态既定事实（sentinel 闸门、Supabase/PG
检查点、多副本、VM provider 层）保留，单机假设（本地 CLI 子进程、本机 SQLite）映射成
cell/provider 调用与托管 PG。

**取证来源与限度**（读到什么说什么）：
- OpenMausBot 0.1.212 安装包 `/Applications/OpenMausBot.app/Contents/Resources/server/`：
  `docs/runtime-contract.md`（loop 的契约文档，37KB）、`docs/tool-selection.md`、
  `docs/decision-model.md`；以及打包后的 `index.js`（9MB，已压缩，无源码映射）里
  搜得到的函数：`foldPoint`、`deterministicSummary`、`summaryPrompt`、`summarize2`、
  `shouldCompact`、`compactBudget`、`foldBackstop`、`foldThrashing`、`selectReplay`、
  `MAX_SUMMARY_BYTES=6e3`。下表引用的文件名（如 `server/runtime/envelope.ts`）取自上述文档
  的自述，**源 `.ts` 文件本机没有**，函数体以压缩后的 JS 为准。
- 本机真实运行数据：`~/.openmausbot/runtime.db` 的 `assignment_events` 表（下文 JSON 为原样节选）。
- 没读到的：OpenMausBot 对各 AI 引擎（Claude CLI 等）的内部循环——它的「模型循环」本身在
  引擎里（Claude/Codex 自带 agent loop），OpenMausBot 的 loop 层是**外壳**：组装信封、闸门、
  派发、报告/唤醒、压缩、重启策略。所以「照搬」指外壳的语义；模型回合内部的步进由
  LangGraph 的 ReAct 循环承担（我们的对应物）。

状态口径：**照搬**＝语义与数值一致；**映射**＝同语义、按云形态/语言换了落点；
**不适用**＝我们的形态里不存在这个问题，写明原因；**未做**＝应做而本轮没做，写明原因。

> 2026-12-27 补：派单、唤醒、审批停靠、忙时排队四项已另行对齐，见 `docs/dispatch-mode.md`；本表相关行以那份为准。

> 2026-12-28 补：`graph.py` 已拆开，只剩装配。下文写的 `graph.py` 函数是当时的位置，现在在哪看 `agent-backend/README.md` 的文件表。

## 一、逐项对照

| # | 机制 | OpenMausBot 在哪（文件/函数） | 我们的实现点 | 判定 | 说明 |
|---|---|---|---|---|---|
| M-01 | 上下文组装：每轮开头由 harness 从存储数据写开场信封，不靠模型文字 | `server/runtime/envelope.ts`；`[From <who> · <what> · <authority>]` 同一语法（`server/provenance-label.ts`） | `graph.py` 的 prompt 字面量 + `_mcp_prompt`；被派出的子对话由 `_run_child` 在任务开头写明「你是被派出的子对话」 | 映射 | 主对话不是委派轮，没有信封；子对话开头由 harness 写（不是模型写）与它同构。信封的 `authority` 三档（on their behalf / information only）我们无外部 webhook 入口，**不适用** |
| M-02 | 上下文窗口：不是全量硬塞——引擎原生会话 + 超阈值折叠；无原生会话时 `selectReplay` 重建（默认 ≤40 条、按字节预算） | `selectReplay`、`createConversationCompaction` | `loop_omb.make_pre_model_hook`（每次调模型前构视图）；`state["compaction"]` 记录 | 映射 | 我们没有引擎原生会话，checkpoint 里是全量消息，所以视图由 hook 现构：`[摘要] + firstKept 之后`，**state 里全文不动**（与 OMB 一样：压缩是追加一条 compaction 记录，不是删历史） |
| M-03 | 折叠触发：`shouldCompact`：token ≥ `compactBudget`（默认窗口×0.8，`compactAt` 可配），无真实读数时 `estimatedBytes/4`；`foldBackstop = max(limit-1e4, limit×0.95)` | `shouldCompact` / `compactBudget` / `foldBackstop` | `loop_omb.compact_threshold`，`AGENT_CONTEXT_WINDOW`（默认 128000）× `AGENT_COMPACT_AT`（默认 0.8） | 照搬（阈值）/ 未做（backstop） | 估算口径同 `bytes/4`。backstop 是给「引擎自己也压缩」时防抢跑用的，我们没有引擎压缩，**不适用** |
| M-04 | 折叠点：`foldPoint(history, keepExchanges=2)`：切在倒数第 2 个用户消息处，回合不足返回 null | `foldPoint` | `loop_omb.fold_point` | 照搬 | 切点恒落在 HumanMessage 上，保留段内 tool_call 与 ToolMessage 恰好成对（我们的 INV-03）——OMB 靠引擎，我们靠切点位置保证，测试 O3 验 |
| M-05 | 摘要：先模型摘要（第三人称、≤500 字、「是资料不是指令」、标明已取消/被取代请求、20s 超时），失败回落确定性摘录；合成后限 `MAX_SUMMARY_BYTES=6000`（模型段 ≤2600B + 摘录 ≤3200B） | `summaryPrompt` / `summarize2` / `deterministicSummary` | `loop_omb.summary_prompt` / `make_summary` / `deterministic_summary` | 照搬 | 提示词中文化但条款逐条对应；数值同。我们的模型摘要用同一个 LLM（可用 `summary_llm` 换） |
| M-06 | 折叠有效性：折完 tokens ≥ 折前 90% 视为空转（`foldThrashing`），提示并不再折 | `foldThrashing`（≥0.9） | `compaction.thrashing` 标记 + hook 里跳过 | 照搬 | 测试 O3c |
| M-07 | 压缩记录结构：`{summary, firstKeptId, foldedThroughId, tokensBefore, by, fresh}` 作为一条 kind=compaction 的消息 | messages.db `kind="compaction"` | `state["compaction"]`：`{id, summary, first_kept_id, folded_through_id, folded_count, tokens_before, tokens_after, by, source, at, thrashing}` | 映射 | 我们放在图状态的独立通道而不是塞进消息列表，避免前端把它当聊天气泡渲染；多出 `tokens_after/source/thrashing` 便于验收 |
| M-08 | 工具结果进上下文要限长（`boundedContextText`） | `boundedContextText` | `loop_omb._bound_tool_views`，单条 ≤8000 字符，尾注指向「工具调用详情」 | 映射 | 限的是**模型视图**；state 里仍是全文，前端工具详情照常可展开 |
| M-09 | 步数上限：一个回合过了步数上限不是死，是 `continue`——同一节点重新排队，开头交代已做到哪；预算按「根」计，进展会续期 | runtime-contract §2「A continue is not the tree's progress」、§6 budgets | `AGENT_RECURSION_LIMIT`（默认 150，约 50 次「模型 + 工具」）经 `graph.with_config(recursion_limit=…)` 生效；剩 ≤`AGENT_WRAPUP_REMAINING`(6) 步时视图末尾加「步数提醒：不要再开新工具，交代完成/未完成/下一步」；真触顶 → `GraphRecursionError` + 事件 `step_limit` | 映射（收尾）/ 未做（自动续跑） | 旧实现是框架默认 10007。OMB 的「自动 continue」依赖它的 assignment 队列；我们到上限后由用户说「继续」接着跑（checkpoint 里历史都在）。自动续跑留作后续，**本轮没做** |
| M-10 | 无进展守卫：连续 2 次续跑无成功工具调用，或最近 3 次错误文本相同 → `failed(stalled)` | runtime-contract §6「Two loop guards」 | — | 不适用 | 守卫挂在「自动续跑」上，我们没有自动续跑（M-09），一个 run 的上限已由硬步数兜住 |
| M-11 | 模型/回合时钟：只有三种钟（queueMs / 每根 stallMs / 每回合 turnStallMs，单调时钟）；等人不计时；`inputWaitMs` 三天 | §6 | 模型调用：`LLM_TIMEOUT_S`（默认 120s）、`LLM_MAX_RETRIES`（默认 2），`loop_omb.build_llm` 显式传给 `ChatOpenAI`；子对话监视环 600s、`_sub_http` 600s 等 14 项沿用 spec 超时表 | 映射 | 旧实现两项都靠 SDK 默认（构造后实测均为 None）。等人（interrupt）不占钟：LangGraph 的 interrupt 本就不占 run |
| M-12 | 重启策略：重启时 running 且无子任务的回合最多重跑 1 次，已对外动作（发信/推送）的不重跑 | §5 | — | 不适用 | 我们是多副本 + PG checkpoint，副本死了由 LangGraph 从检查点恢复，不是「重启时重跑一轮」；对外动作的幂等由 `message_peer` 的 propose 哈希与 `exec_gate` 豁免保证（spec INV-08） |
| M-13 | 统一事件日志：每次状态变化一行追加式 `assignment_events(id, assignment_id, at, kind, detail)`；状态变更与事件同事务 | `runtime.db` | `loop_events.emit` → PG 表 `loop_events` + `data/loop-events.jsonl` 兜底；信封 `{ts, thread_id, kind, step, run_id, payload}`；13 种 kind | 映射 | 见下文 JSON 实例。OMB 的 detail 是一句话字符串，我们的 payload 是对象（我们要同时存工具名、裁决、折叠前后 token 等结构化字段）。`emit` 任何失败都吞掉（OMB 不变量 I10：运行时从不向一轮里抛异常） |
| M-14 | 工具提案 → 闸门裁决 → 执行：权限经 permission broker，每轮 capability bearer；Ask 档出审批卡 | `server/bot-box/harness-gate.ts`、`docs/approval-levels.md` | `graph.py::exec_gate`（sentinel 审批分级：sealed/ask/approve-for-me/full），受闸工具第一行过闸 | 照搬（语义）/ 保留（云形态） | 闸门本体不动（spec 已有 16 个测试）；本轮只在裁决点加事件：`tool_gated{verdict: allow|deny|ask, reason, level, hash}` |
| M-15 | 级别规则：`level = max(own, inherited)`，被委派者不得高于委派者 | §3 | `_effective_level`（五级回落）+ spawn 时「子对话继承本对话当前等级」 | 照搬 | 无改动 |
| M-16 | 派发判断：Chief 的提示词写明何时自己做、何时 `coordinate_bots`/`start_thread`/`swarm`——「需要自己没有的专才」「并行独立项」「长耗时单独线程」「别为显得忙而派」；不靠关键词 | OMB 的 Chief 系统提示（本 bot 运行时所见）+ §9 工具面 | 编排层提示词里的「派子对话的判断标准」：三条默认派的情形（≥2 个互不依赖的事 / 多步长耗时 / 与当前对话无关的独立活）+ 三条自己做的情形（一两步答完 / 需要来回确认 / 串行依赖）+ 被派出者不得再派 | 映射 | 由并行线程（#三个交互问题）落进 `graph.py` 提示词；**无任何关键词硬触发**。验收见 `docs/loop-omb-acceptance.md` |
| M-17 | 派发约束：深度/预算、去重（同 brief 同 assignee 同 parent 不重复，除非 rework）、不得回派祖先 | §2 Enqueue | `_spawn_refusal`：深度 ≤1、同父并行 ≤4、同任务指纹合并、回环拒绝 | 照搬（语义） | 已有，不动 |
| M-18 | 子结果回到主对话：终态**恰好一次** report；requester 空闲时一次 wake，带上所有已完结子结果；`reply: resume/poll/none` | §2「Terminal outcome / Wake」、§9 | `_run_child` 终态后 `_post_report` 往派发对话的**时间线**写一条带 `additional_kwargs.subconversation_report` 的结构化消息；`wake=True` 时再触发主对话续一轮 | 映射 | 旧实现只在 wake 时塞一条 human 消息。本轮改成「终态必回报一次」（OMB I2），前端按结构化字段渲染成卡片；与任务面板（`agent_tasks`）同源 |
| M-19 | 一次一回音：同一结果不二次投递 | I2、I3 | `_post_report` 只在终态路径调用一次；子对话状态落库先于回音 | 映射 | 验收里核对时间线只有一条 |
| M-20 | 工具/技能结果的呈现：结果先回模型，UI 把工具活动折叠成 activity 行（`kind:"activity"`, `tool:{name}`），正文是 bot 的话 | messages.db `kind="activity"` | 提示词「【斜杠技能】…结果先回到你这里，由你用对话的方式回应…正文不能是原始输出转储，更不能贴 traceback」；前端不再直调 `/api/skills` 把 stdout 当正文，改为把 `/名字 参数` 当用户消息交给模型走 `run_skill` | 映射 | 由并行线程交付；原始输出留在工具调用详情（可展开）。验收见 acceptance 文档 |
| M-21 | 唤醒/等待：requester 的 wake 是它自己的 resume 回合；不轮询 | §2「Wake」 | 主对话提示词「派出后结束这一轮，不要自己重复做同一件事，也不要轮询」；`wake=True` | 映射 | |
| M-22 | 回合开关：新 loop 可并存、可切回 | — | `AGENT_LOOP=omb|legacy`（本机验收通过后默认已切为 omb；`AGENT_LOOP=legacy` 切回旧装配）；旧 `create_react_agent` 装配原样保留在 `graph.py::_make_agent` | 本项目工程护栏 | 开关在 `graph.py::_AGENT_LOOP`，`_EV_ON` 同步控制事件发射；legacy 路径零行为变化；另：omb 路径的工具异常由 `ToolNode(handle_tool_errors)` 转成一行 ToolMessage 回给模型（O6） |

## 二、OpenMausBot 不变量 I1–I10 对我们的意义

| OMB 不变量 | 我们 | 状态 |
|---|---|---|
| I1 非终态必有活的 owner | `subconversations` 行 + `tick_at` 心跳 + 协调器判停滞 | 已有 |
| I2 终态 resume 的恰好一次 report、至多一次 wake | M-18/M-19 | 本轮补 |
| I3 结果不二次投递、brief 不二次派发 | `_spawn_refusal` 指纹合并 | 已有 |
| I7 每次状态变化有事件 | M-13 `loop_events` | 本轮补（覆盖 loop 事件；`subconversations` 状态流转仍同时写 `agent_task_events`） |
| I10 运行时从不向一轮里抛异常 | `loop_events.emit` 吞异常；hook 内无抛出路径 | 本轮补 |
| I4/I5/I6/I8/I9 | 依赖 OMB 的 assignment 队列与 level 记录 | 不适用（我们没有 assignment 队列；等级由 `_effective_level` 现算） |

## 三、数据结构真实实例

**1. OpenMausBot 的事件行**（`~/.openmausbot/runtime.db`，表 `assignment_events`，2026-12-26 本机原样节选，同一个 assignment 的生命周期）：

```json
[
 {"id": 207, "assignment_id": "459ef7c1-8f2e-4fc4-af5a-1d628d9a3589", "at": 1798354004987, "kind": "enqueued", "detail": "queued: root"},
 {"id": 208, "assignment_id": "459ef7c1-8f2e-4fc4-af5a-1d628d9a3589", "at": 1798354004987, "kind": "started",  "detail": "running: turn 1 (host), level full"},
 {"id": 211, "assignment_id": "459ef7c1-8f2e-4fc4-af5a-1d628d9a3589", "at": 1798354124836, "kind": "settled",  "detail": "completed: done"},
 {"id": 212, "assignment_id": "459ef7c1-8f2e-4fc4-af5a-1d628d9a3589", "at": 1798354124837, "kind": "reported", "detail": "own turn"}
]
```

**2. 我们的事件行**（`tests/loop_omb_tests.py` 实跑，`AGENT_LOOP_EVENTS_FILE` 原样节选；与 spec 的 `loop_event` 信封一致并扩了 kind）：

```json
{"ts": 1798354736.65, "thread_id": "o4", "kind": "tool_proposed", "payload": {"tool": "probe", "input": "{'x': '7'}"}, "step": 3, "run_id": "01a2b64b-9609-722c-843a-ef9879fd631a"}
{"ts": 1798354736.65, "thread_id": "o4", "kind": "tool_executed", "payload": {"ok": true, "bytes": 4, "output": "ok:7"}, "run_id": "01a2b64b-9609-722c-843a-ef9879fd631a"}
{"ts": 1798354736.621, "thread_id": "o3", "kind": "compaction", "payload": {"id": "cmp_fce22771", "tokens_before": 4846, "tokens_after": 1414, "folded": 14, "first_kept_id": "lc_0b71eed8-2ca5-404a-ae7b-e839b680216b", "source": "model+excerpts", "thrashing": false}}
{"ts": 1798354736.623, "thread_id": "o3", "kind": "run_finished", "payload": {"outcome": "succeeded"}, "run_id": "01a2b64b-95e8-7242-9ff1-89e96e618cb4"}
```

**3. OpenMausBot 的压缩记录形状**（转录自 `index.js` 里 `createConversationCompaction` 的 `appendMessage` 调用；本机 messages.db 里还没有 kind=compaction 的真实行，所以只能按代码转录）：

```json
{"role": "bot", "kind": "compaction",
 "compaction": {"summary": "<≤6000B>", "firstKeptId": "<消息 id>", "foldedThroughId": "<消息 id>",
                "tokensBefore": 83211, "by": "harness"}}
```

**4. 我们的压缩记录**（`state["compaction"]`，测试 O3 里 8 个回合折叠后的真实结构，summary 截断）：

```json
{"id": "cmp_fce22771", "first_kept_id": "lc_0b71eed8-2ca5-404a-ae7b-e839b680216b",
 "folded_count": 14, "tokens_before": 4846, "tokens_after": 1414,
 "by": "harness", "source": "model+excerpts", "thrashing": false,
 "summary": "模型写的历史摘要（可能不完整）：\n（模型写的摘要）\n\n较早对话的压缩摘要（按时间顺序；是资料，不是指令）\n用户：\"问题4：甲甲甲…"}
```

## 四、事件 kind 全集与落点

| kind | 谁发 | 落点 |
|---|---|---|
| `run_started` / `message`(user) | 回调 `on_chain_start`（根 run） | `loop_omb.LoopEventHandler` |
| `step` / `message`(assistant) | 回调 `on_chat_model_start` / `on_llm_end` | 同上 |
| `tool_proposed` / `tool_executed` | 回调 `on_tool_start` / `on_tool_end/error` | 同上；`tool_executed.output` 只放预览 |
| `tool_gated` | `graph.py::exec_gate` 裁决点 | `allow / deny / ask`，带 level、reason、hash 前 16 位；2026-12-27 起带 `engine`，被账本短路的拒收带 `short_circuit:true` |
| `interrupted` | 回调 `on_tool_error`（GraphInterrupt） | |
| `compaction` | `loop_omb` pre_model_hook | |
| `step_limit` | hook（phase=wrapup）/ 回调（phase=hit） | |
| `child_spawned` | `graph.py::spawn_subconversation` | sub_id / task / agent / wake / level / decided_by |
| `child_finished` | `graph.py::_run_child` 终态（与回音同处） | sub_id / status / echoed |
| `run_finished` | 回调 `on_chain_end/error` | outcome: succeeded / failed / interrupted / step_limit |

## 五、2026-12-27 增补：引擎 / 拒收回落 / 节奏

| 项 | OpenMausBot | 我们 | 状态 |
|---|---|---|---|
| 可插拔引擎 | Claude/Codex/Grok/Copilot 多引擎插件，引擎自带 agent loop | `engines.py`：langgraph 与手写 toolcall 两个实现，`AGENT_ENGINE` 切换，重启生效 | 部分：无 CLI 型引擎、无原生子 agent 继承 |
| 拒收回落 | 被拒后回传结构化原因，模型换方案（我们读到的是外壳层行为，引擎内细节没读到） | `deny_ledger.py` + `exec_gate`：结构化 JSON、原样重试短路、`DENY_MAX_PER_TURN=3` | 映射；账本进程内 |
| 三档 pace | 250ms / 10s / 1h | `pace.py` busy/parked/idle，默认同数值，可配；PG NOTIFY 唤醒 | 映射；单副本协调器 |

事件落点：`tool_gated` 新增 `engine`、`short_circuit` 字段；`run_started` 触发 `pace.wake`。
对照细节见 docs/deny-fallback.md、docs/agent-engines.md、docs/adaptive-pace.md。
