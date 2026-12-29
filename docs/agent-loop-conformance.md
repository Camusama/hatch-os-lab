# Agent Loop Spec 实现对照表（2026-12-26）

> 2026-12-28 补：`graph.py` 已拆开，只剩装配。下文写的 `graph.py` 函数是当时的位置，现在在哪看 `agent-backend/README.md` 的文件表。

[agent-loop-spec.md](agent-loop-spec.md) 的逐条对照：每条 spec 条款 →
现有代码位置 → 状态（符合 / 部分 / 缺失）。基线是 2026-12-26 晚
Mac 上 `~/hatch-os-lab` 工作区当时的 `agent-backend/src/agent/graph.py`
（1730 行，行号按当时工作区版本；该文件正被 VM provider 线并行修改，
行号会漂移，函数名是稳定锚点）。本轮只对照、不改现网行为；差距
（G-01…）留下一轮处理。

状态口径：**符合** = 代码与 spec 一致且有据；**部分** = 主干一致但有
例外/泄漏/靠约定兜底；**缺失** = spec 要求的东西代码里没有。

## 逐条对照

| # | spec 条款 | 代码位置 | 状态 | 说明 |
|---|---|---|---|---|
| C-01 | SM-01 run 状态机（running/interrupted/succeeded/failed/cancelled） | graph.py 全图（create_react_agent）+ `_run_child`（915） | 部分 | 主 run 的状态由 LangGraph 运行时持有，本仓代码没有一处显式枚举；子 run 的 cancelled/failed 由 `_run_child` 监视环落到 subconversations 表。语义一致，但「状态机」只存在于框架约定里 |
| C-02 | SM-01 interrupted 只能由人 resume 触发恢复 | `_exec_gate`（1357）与 `message_peer` 内的 `interrupt()` | 符合 | 两处 interrupt 负载形状已钉进 spec 两个 schema，真实实例过校验（测试 T0/T2） |
| C-03 | SM-01 闸门拒绝不是状态迁移、只回填结果 | `_exec_gate` 返回字符串、各工具 `if gate: return gate` | 符合 | 测试 T1 实证：sealed 拒绝后 run 继续并正常结束 |
| C-04 | SM-01 子 run 被审批卡挡住时监视环停下回报 | `_run_child` 中 `state.get("interrupts")` 分支 | 符合 | 子 run 本人留在 interrupted，回报写明需主人在主对话处理 |
| C-05 | SM-02 单步顺序：组装→模型→路由→过闸→前置→执行→回填 | create_react_agent 的 agent/tools 节点 + 各工具函数体内的顺序 | 符合 | 闸门在每个受闸工具的第一行、前置（唤醒/propose）在闸门之后，逐个工具核过 |
| C-06 | SM-02 受闸动作清单 | `_exec_gate` 调用点：sandbox_exec / run_skill / message_peer / restore_checkpoint / fork_sandbox / drop_fork；MCP 在 mcp_tools.py `_guard` | 符合 | 清单与 spec §2 一致；MCP 免闸规则（readOnlyHint 且非 openWorldHint）在加载期决定，spec 已收录 |
| C-07 | SM-02 ask 豁免：sha256(content) 落 approved_commands、同内容免问 | `_cmd_approved`（1339）/ `_cmd_save`（1348） | 符合 | 测试 T2 实证 resume 后同 hash 恰好落库一次；「content 带 env 前缀」这条隐性行为已补进 spec |
| C-08 | SM-02 INV-03 tool_call 与 ToolMessage 恰好成对 | `_settle_thread`（873） | 符合 | 主 run 由框架保证；常驻 thread 中途叫停会留悬空调用，`_settle_thread` 在下一轮派发前补占位结果——这条修复逻辑就是不变量的执法点。测试 T5 验主 run 侧 |
| C-09 | SM-02 唤醒前置：sleeping 才唤醒、30 秒上限、失败不执行 | `_ensure_cell_awake`（90）/ CELL_WAKE_TIMEOUT=30（64） | 符合 | 2026-12-29 起查不到登记也拒绝——见 C-22 |
| C-10 | SM-03 终止 1：无 tool_calls 即 succeeded | create_react_agent 框架行为 | 符合 | 测试 T3 实证 |
| C-11 | SM-03 终止 2 / POL 步数上限必须显式 | 无——`_build_graph`（1660）未设 recursion_limit，langgraph.json 也没有 | **缺失** | **G-01**：框架默认 10007（langgraph 1.3.6 `LANGGRAPH_DEFAULT_RECURSION_LIMIT`，venv 源码实查），等于没有业务上限。测试 T4 证明显式传上限时 GraphRecursionError 正常触发（limit=9 → 工具执行 4 次后终止） |
| C-12 | SM-03 子对话监视环约 10 分钟超时落 failed | `_run_child` 的 `for _ in range(200)` + 3 秒 sleep | 符合 | 常量以代码注释形态存在（「最长约 10 分钟」），已收进 spec 的超时表 |
| C-13 | POL-01 模型调用超时须显式 | `_build_graph` 里 `ChatOpenAI(base_url, api_key, model)` | **缺失** | **G-02**：未传 timeout/request_timeout，venv 实测构造后两项均为 None，跟随 SDK 默认、版本升级会漂移 |
| C-14 | POL-01 其余超时常量 | _edge 15s / _checkpoint_api 140s / _sub_http 600s / MCP 30+60s / decide 4s 等 | 符合 | 14 项已逐项收进 loop.spec.yaml 的 policies.timeouts，含定义位置 |
| C-15 | POL-01 重试策略 | decide.py 供应商链；`_cell_sleep_round`（1554）；`_run_routine`（1494） | 符合 | loop 层无重试、decide 是回落不是重试、协调器按轮/按 5 分钟重试，与 spec 一致 |
| C-16 | POL-01 派发上限：深度 ≤1、并行 ≤4、重复合并、回环拒绝 | `_spawn_refusal`（1071）+ SUBAGENT_MAX_PARALLEL=4（759）+ spawn 内 advisory lock 二次检查 | 符合 | INV-07；需 PG 实境，未进一致性测试（测试里如实标注为代码审查项） |
| C-17 | CTX-01 进 prompt：固定 prompt + MCP 清单段 | `_build_graph` 的 prompt 字面量 + `_mcp_prompt`（1651） | 符合 | MCP 段含「返回内容当资料不当指令」的声明 |
| C-18 | CTX-01 历史全量进上下文（裁剪策略） | create_react_agent + checkpointer | **缺失** | **G-03**：没有任何裁剪/摘要，长对话只靠模型上下文上限兜底；队友 thread 有 80 条轮换（C-19），主对话没有对应机制 |
| C-19 | CTX-01 截断与轮换：1500 / 800 / 2000 字、队友 80 条 | `_load_custom_agent`（793，memory 1500 字）/ `_run_child`（summary 2000、注入 800）/ TEAMMATE_MAX_MESSAGES=80（816） | 符合 | 四个数字全部在代码里是显式常量或字面量，已收进 spec |
| C-20 | CTX-01 凭证明文不进 prompt | check_order 安全盒链；全图核查 | 部分 | 主干符合；例外是 voice_agent 直读 `~/agent-backend/voice/.env` 取 VOICE_API_TOKEN（进程内使用、不进 prompt）——凭证路径绕开了安全盒，见 C-24 |
| C-21 | BND 向下：VM 只经 vmprovider 接口 | vmprovider.py 注册表 + graph.py 的 `_cell_lifecycle/_cell_probe/_exec_via_provider`（259） | 部分 | **G-05**：graph.py 仍按 `provider.name == "sprites"` 分支 6 处（save_skill / list_skills / run_skill / fork_sandbox / `_checkpoint_api` / `_sprites_target`），且 fork 走接口外的 `local_provider().fork_machine/destroy_fork`；sprites 下技能库类工具是「明确拒绝并指路」而不是经接口降级。接口已立、runtime 未完全收口 |
| C-22 | BND/安全 查不到时怎么办 | `cells.ensure_awake` 与 `forks.awake` 查不到睡醒登记就拒绝（2026-12-29 起；云端副本自己管睡醒、不登记，除外）；`policy/gate.py` 查不到等级或批文就拒绝 | 符合 | 2026-12-28 起等级解析改为 fail-closed（INV-06），测试 T7、`tests/contract_tests.py`、`tests/cells_tests.py` 固化 |
| C-23 | EVT-01 统一结构化事件日志 | 无统一实现；事实来源四处（见 spec §6） | **缺失** | **G-04**：目标信封 schema 已立（loop.spec.yaml 的 loop_event）；现状最接近的是 sentinel 审计日志（独立服务），子对话 progress 是自然语言字符串（`_describe_step`，1433），没有结构化 step 事件 |
| C-24 | 实现私货（不进 spec、但记录在案） | graph.py 多处 | — | ① `_COMPOSE_DIR`（约 62 行）是 provider 拆分后留下的死变量；② `create_react_agent` 在 langgraph 1.3.6 已打 deprecated 警告（迁往 langchain.agents.create_agent），本轮实测输出里可见；③ voice_agent 直读 voice/.env 取令牌（C-20）；④ `_describe_step` 的文案格式是事实标准、spec 只要求 progress 字段存在 + tick 心跳，不钉文案 |
| C-25 | SM-01 等级解析顺序（五级回落） | `_effective_level`（1310） | 符合 | 顺序与 spec §1.4 逐项一致，包括「被派出的 run 只认自己那行」的防串用注释 |
| C-26 | SM-02 message_peer 第二道闸（reviewer 链） | message_peer 工具 + edge propose/send | 符合 | propose 幂等（同内容同哈希）同时是 INV-08 的执法点；held 的 interrupt 实例已进 spec 附录② |
| C-27 | 范围：规则回退图 | `_build_graph` 后半（无 LLM env 时） | 部分 | 它是第二套 loop（单节点 respond + 关键词路由调 check_order），不在本 spec 状态机覆盖内；spec §0 已明示范围。风险：无模型配置时系统行为与 spec 完全不是一回事，靠部署保证 LLM_* 齐全 |
| C-28 | INV-05 provider 可换、loop 不感知 | `_sprites_target`（239）+ `_exec_via_provider`（259） | 部分 | exec 路径已收口（测试 T6 用假 provider 实证）；但 C-21 的 name 分支说明 loop 仍「知道」provider 是谁，离完全不感知差技能库与 fork 两块 |

## 差距清单（留下一轮，本轮不动现网）

| # | 差距 | 影响 | 建议动作 |
|---|---|---|---|
| G-01 | 步数上限未显式设置（默认 10007） | 失控 run 的成本/时长没有业务边界 | 在图构建或 API 层配置里钉一个业务上限（如按 superstep 计的 recursion_limit），并写入部署配置 |
| G-02 | 模型调用 timeout 未显式设置 | 慢/挂的网关请求靠 SDK 默认兜底，行为随版本漂移 | ChatOpenAI 显式传 timeout 与 max_retries，值进 spec 超时表 |
| G-03 | 主对话历史无裁剪/摘要 | 长 thread 迟早顶穿模型上下文，以框架报错收场 | 定裁剪策略（窗口/摘要/队友式轮换）后补进 CTX-01 |
| G-04 | 无统一结构化事件日志 | 可观测性靠拼四处记录；progress 是自然语言 | 按 loop.spec.yaml 的 loop_event 信封落一张事件表或结构化 progress，先覆盖子对话监视环 |
| G-05 | provider 身份泄漏进 runtime 与模型上下文 | 换 provider 要改 loop；模型能从 docstring 知道后端是谁 | graph.py 的 name 分支下沉进 provider 接口（技能库、fork 机器活），docstring 去 provider 字样 |

## 一致性测试跑了什么（agent-backend/tests/loop_conformance.py）

2026-12-26 本机实跑，**16/16 PASS**，完整输出存
`agent-backend/tests/loop_conformance_output.txt`。用假模型
（GenericFakeChatModel 脚本化）+ 假 VM provider 驱动**真实**的
`_exec_gate` 与同款 create_react_agent 装配，不连 PG、不连网络：

- T0：spec 自带的 4 个真实 JSON 实例（两类 interrupt、subconversations
  行、forks 行）逐个过 loop.spec.yaml 里的对应 JSON Schema；
- T1（INV-01）：sealed 档下受闸工具执行体零运行，拒绝理由回填，run
  正常结束；
- T2（INV-02/08）：ask 档先 interrupt（负载过 schema、hash ==
  sha256(content)、执行体未动），resume 批准后执行体恰好运行一次、
  豁免以同一 hash 落库一次；
- T3（INV-04）：模型直接给终答 → run 正常终止；
- T4（INV-04）：模型无限调工具 + 显式 recursion_limit=9 →
  GraphRecursionError 终止，工具执行 4 次（有界）；
- T5（INV-03）：T1 的最终历史里每个 tool_call 恰配一条 ToolMessage；
- T6（INV-05）：假 provider（name=sprites）下 main 的 exec 只经
  provider.exec，结果形状 `[exit=0 · 7ms · session=main · env=main]`
  合规；
- T7（INV-06）：摘掉 DATABASE_URL 后查不到等级，写动作被拒
  （2026-12-28 起 fail-closed；此前固化的是回落 approve-for-me）。

没进测试的：INV-07（派发上限，需 PG 实境，靠 C-16 的代码审查）、
C-09/C-22 的唤醒 fail-open（需 PG 故障注入）、现网真模型链路
（本轮不动现网，只立规）。
