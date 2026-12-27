# 验收记录：可插拔引擎 / 拒收回落 / 三档 pace（2026-12-27）

环境：localhost:3080（Next dev）→ /api/hub/* → 编排 LB :2024 → 4 个 langgraph dev 副本（2124–2127）。
**重建/重启**：每次改后端代码或换 `AGENT_ENGINE` 都执行 `bash cluster/run-cluster.sh stop && start`（约 1 分钟，期间 /hub/* 返回 502，截图/请求里能看到），所以 3080 跑的是新代码。前端是 dev 热更新，无需重建。
本记录只写观察到的事实；是否合格由你按截图判断。

| # | 截图 | 步骤 | 观察到的结果 |
|---|---|---|---|
| 01 | 01-settings-engine-langgraph-pace-idle.png | 设置→通用，看新卡片 | 当前引擎 langgraph、档位 idle。注：此图在“parked 判定”改定义之前拍，当时 idle 的依据是旧定义 |
| 02 | 02-langgraph-engine-message-reply-settings-opening.png | 切换前（langgraph）在侧聊 2 发一条消息 | 模型正常回复。设置抽屉正在动画中，截图不干净 |
| 03 | 03-pace-busy-woken-from-idle-by-run_started.png | idle 状态下发消息 | 约 1.5 秒内档位变 busy，原因 run_started，唤醒数 1 |
| 04 | 04-sealed-set-on-side-chat-2.png | 让模型调 set_thread_level 设 sealed | 设置成功 |
| 05 | 05-deny-first-model-explains-turn-ends.png | sealed 下让它 sandbox_exec echo | 工具返回 denied；模型没再乱试，说明原因，整轮正常结束 |
| 06 | 06-deny-structured-json-expanded.png | 展开工具结果 | JSON 含 denied/reason=sealed/level/attempt=1/denials_this_turn/max_denials=3/hint |
| 07 | 07-retry-request-model-declines-by-itself-no-shortcircuit-hit.png | 下一轮要求原样再试 | **短路没触发**：模型自己拒绝重发（提示词开启时） |
| 08 | 08-stress-6-calls-cap-reached-exhausted-summary.png | 压测：6 次调用 | 模型实际发了 4 次：前 3 次被拒（1/3、2/3、3/3），第 4 次返回 exhausted:true；模型自己跳过了重复的两次，最后总结。**上限生效；真实原样重复的短路在此轮没被打到** |
| 09 | 09-toolcall-engine-after-switch-message-reply.png | 重启为 AGENT_ENGINE=toolcall 后，侧聊 4 发消息 | 正常回复。模型自述“Claude Opus 5.6”，那不是引擎证据，引擎以 11 号为准 |
| 10 | 10-parked-attempt-sub-done-before-fix.png | ask 级下派子对话，子对话撞审批卡 | **失败/发现**：子对话行被标“已完成”（结果是审批卡说明），pace 没进 parked。据此把 parked 改成按 interrupted 线程数判定 |
| 11 | 11-settings-engine-toolcall-pace-busy-linger.png | toolcall 下开设置 | 当前引擎 toolcall，能力声明 context_compaction=false、native_subagents=false；档位 busy（刚有活动，余温 30s） |
| 12 | 12-settings-pace-PARKED-thread-waiting-approval.png | 等余温过后 | 档位 parked，原因“有 1 个线程挂在审批卡上等主人”，等审批 1 |
| 13 | 13-toolcall-sealed-set.png | toolcall + `AGENT_DENY_PROMPT=off` 重启后，侧聊 4 设 sealed | 设置成功 |
| 14 | 14-toolcall-repeat-shortcircuit-and-cap-turn-ends.png | 要求 4 次完全相同的 echo AAA 且被拒也要重发 | 第 1 次 sealed 拒收（attempt 1/3）；第 2 次 `repeat:true, short_circuited:true`；第 3 次同；第 4 次 `exhausted:true`；模型收尾总结，整轮正常结束。loop-events 中 `tool_gated` 带 `engine:"toolcall"`，一条真实 sealed 裁决 + 三条 `short_circuit:true` |
| 15 | 15-settings-pace-IDLE-default-langgraph-restored.png | 清掉测试数据、默认环境重启后 | 引擎回 langgraph；档位 idle，依据“无运行/挂起的子对话，已 30s 无活动” |
| 16 | 16-settings-pace-BUSY-running-sub.png | 派一个 `sleep 50` 子对话 | busy，依据“有 1 个子对话在运行”，在干活 1 |
| 17 | 17-main-chat-sleep-sub-running-task-panel.png | 同上，任务栏 | 进行中 1。**注意**：这次消息误发进了主对话（新建侧聊按钮没点中），主对话里多了这条测试消息和子对话 |

## 各档如何触发（实测对应）
- busy：有在跑的子对话（16）或 30 秒内有活动（03、11）。
- parked：无在干活子对话、有线程挂审批卡（12）。
- idle：无运行、无挂起、静默 ≥30 秒（15）。
- idle→busy：新消息触发 `run_started`，经 NOTIFY 唤醒。`pace-poll-idle-busy-idle.log`（每秒轮询 /hub/pace）：idle 记录到 1798364239，发消息后下一个采样 1798364244.0 即为 busy。精度只有约 1 秒，未做精确延迟测量。
- 16 之后日志里 busy(running=1) 持续约 16 秒后转 running=0，再过余温转 idle，说明 busy→idle 也实测。`sleep 50` 的子对话为何不到 50 秒就算结束没有深究。

## 未验证 / 失败 / 偏差
- 引擎切换的“前”消息在 langgraph（02），“后”在 toolcall（09），两次是不同侧聊、不同重启周期，不是同一条对话对比。
- 默认提示词下短路没被模型触发；短路与上限的演示依赖测试开关 `AGENT_DENY_PROMPT=off`（只在 13/14 那次重启时开，之后已关）。
- parked 初版判定有误（10），已改；改后 24 小时之前遗留的三个 interrupted 线程被年龄上限忽略，没有动它们。
- ask 档下“owner_denied”（主人点拒绝）路径没有在 UI 里单独点测。
- 没测 sentinel 侧的拒收回落（只测了编排层 `_exec_gate`）；账本进程内、重启清零。
- set_thread_level 无闸门的问题没修，仅文档声明。
- 三档 busy 的 250ms 对远程 PG 的成本、多副本协调器的选举切换未压测。
- 前端 `settings-panel.tsx` 是你的前端移植任务同栈文件；我没发现有人同时在改，但没有收到该任务已完成的明确回执，只看到收尾提交已推。

## 还原
- 已删我建的三行 `approval_levels`（侧聊 2/3/4 的线程级 sealed/ask）及我的 ask 测试子线程，其余既有行未动。
- 集群已用默认环境（无 AGENT_ENGINE / AGENT_DENY_PROMPT）重启，`/hub/engine` 显示 langgraph。
- 侧聊 1–4 和主对话里的测试消息仍在，没删。
