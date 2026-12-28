# 派单模式对齐 OpenMausBot：报告（2026-12-27）

## 一、OpenMausBot 是怎么派单的（取证）

来源：本机安装的 OpenMausBot 0.1.223，`/Applications/OpenMausBot.app/Contents/Resources/`。
代码是打包压缩过的 JS，没有原始 `.ts`；下面写的是「文件 : 字符偏移或标识符」，偏移只对这个版本有效。
`docs/` 是安装包自带的契约文档。

| 问题 | 它的做法 | 出处 |
|---|---|---|
| 主 agent 何时派、自己做什么 | **两套互斥的系统提示词，由团队设置切换。** `COORDINATING`：「Chief 协调，其他 bot 干活……**不要替队友干活，哪怕自己干看起来更快**；自己只回答不需要队友的：关于团队的问题、状态、澄清问题、已返回结果的汇总」。`OWN_WORK`：「自己干，合适时才找队友」。开关是 `chiefCoordinates()`，读部门规则的 `coordinator()` | `server/index.js` : 2549302 起（`OWN_WORK=` / `COORDINATING=` / `chiefOfStaffPrompt`）；`server/chunk-DWNH433B.js` : 60228（`chiefCoordinates`） |
| 派单后主对话做什么 | 「it returns at once and keeps you available to the user: 给出自足的说明，然后**结束本轮**，结果回来时自动续上……不要轮询或等待」；派了只能说「已派」，不能说「已完成」 | `server/index.js` : 2551687（`delegation2`） |
| 派给谁 | 队友用 `coordinate_bots`；派给自己另一条线程用 `start_thread`（每轮最多 5 条、自派的不能再派；`report_back: true` 才会带结果唤醒） | `server/chunk-GRXHG5FD.js` : 132224、139791 |
| 如何登记 | 每一次派活都是 `runtime.db` 里 `assignments` 的一行；每次状态变化与一条 `assignment_events` 同事务落盘 | `server/docs/runtime-contract.md` §2 前的 Storage 段（第 25 行） |
| 界面如何实时显示 | 聊天页按 `/api/threads/<id>/job` 长轮询（带 `wait` 与 `version`）取这轮工作的节点树，画成「谁 ⇄ 谁 · working…」的条目，点开看那条对话的过程，可单独叫停。逐条运行记录在右侧 Inspector 面板 | `ui/assets/ChatRows-vd_KzAw1.js` : 13816、26289；`ui/assets/InspectorPanel-BCdYzugD.js` : 12492 |
| 结果如何回来 | **唤醒**：派活方空闲时由运行时发起一轮续跑，「一次带上所有已结束的子任务」，每个结果至多唤醒一次；只在终态、需要输入、停滞时唤醒，进度不唤醒 | `runtime-contract.md` §2「Wake」「Terminal outcome」，§7 I2/I3/I9 |
| 子任务要审批怎么办 | 停在 `needs_input`，不算结束；人在卡片上处理后从原处继续 | `runtime-contract.md` §2「Cards park any node」 |
| 忙时用户再发消息 | 设置「Sending while a bot works」：插进当前轮（steer）或排队（queue），不会丢 | `ui/assets/locale-en-*.js` 的 `settings.followUp.*`、`composer.queued.*` |

**一处需要说清楚的事实**：OpenMausBot 并不是无条件默认派单。它的「默认都派出去」来自团队的协调者设置；
没开这个设置时 Chief 用的是 `OWN_WORK`（自己干）。本次对齐的是前者，这也是用户要的行为。

「Muse」是另一个产品，本机没有它的代码，**没有取证**，报告里不对它的实现下结论。

## 二、复刻的差距（改动前，f2a090b）

| 现象 | 由哪个环节决定 | 依据 |
|---|---|---|
| 主对话倾向自己干 | **提示词**。判断标准里留了出口：「后一步依赖前一步结果的串行小任务」自己做；「多步骤」没有数量界限。loop 本身（ReAct，上限 60 步）不限制主对话连续调工具，**工具面**也对主、子对话完全相同，所以没有任何一处会拦 | `agent-backend/src/agent/graph.py` `_build_graph` 的【派子对话的判断标准】；`loop_omb.py` `build_agent` |
| 右边面板不显示 | 面板读 `agent_tasks`，而写入它的动作只有：`spawn_subconversation`（经 `hub.sync_subconversations` 映射）和带 `@tracked` 的同步工具（peer / fork）。主对话自己跑 `sandbox_exec` / `run_skill` **不登记**，所以没派就没条目。面板本身没坏 | `hub.py` `sync_subconversations`、`tracked`、`list_tasks` |
| 主对话被卡住 | ①活在主对话的 run 里干，干多久占多久；②前端 `handleSubmit` 在 `isLoading` 时直接 `return`，消息发不出去也没有提示 | `agent-chat-ui/src/components/thread/index.tsx` `handleSubmit` |
| 结果回来只是一张卡 | 子对话结束只往父对话写一条回报消息，**不唤醒主对话**，多件事没有合成答复；`wake` 参数只存库，没有代码读它 | `graph.py` `_post_report`、`wake_parent` |
| 回报可能丢 | 父对话正忙时写回只重试 5 次、共约 10 秒，之后放弃。派单后用户会接着聊，更容易撞上 | `graph.py` `_post_report` |
| 执行异常时没有回报 | `_run_child` 的异常分支只改状态，不写回父对话 | `graph.py` `_run_child` 末尾 |
| 子对话要审批会被标成「已完成」 | 监视环遇到审批卡就 `break`，此时状态仍是初值 `done`；而用户在主对话里也没有地方批准它 | `graph.py` `_run_child` |
