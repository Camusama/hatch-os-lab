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

动手后又查出两个瓶颈，它们才是「主对话卡住」的另一半原因：

| 现象 | 根因 | 依据 |
|---|---|---|
| 活派出去了，主对话照样等。7 条请求（同时发 4 条）时，一句纯聊天等了 90 秒 | **每个副本同时只能跑 1 个 run**，子对话占着名额 | 副本日志 `Worker stats … max=1`；`loop_events` 里各 run 首尾相接 |
| 并发上来后，有 5 个任务的结果没送回主对话 | **数据库连接用尽**：每次工具调用都开会话模式短连接 | 日志 `EMAXCONNSESSION max clients reached in session mode` |

## 三、做了什么

规则、流程、开关与限制写在 `docs/dispatch-mode.md`，这里只列改动点。

| 改动 | 位置 |
|---|---|
| 协调者提示词，放在系统提示最前；按用户说的件数和步骤数判断 | `agent/dispatch.py` `PROMPT` |
| 护栏：主对话一轮最多动手 2 次，再调不执行并要求派单 | `agent/dispatch.py` `guard_tools` |
| 结果送回：等主对话空闲再写卡；异常、停滞、排队中被叫停也都回报 | `graph.py` `_deliver` |
| 一批任务齐了唤醒主对话一次，合成答复 | `graph.py` `_wake_parent` |
| 子对话等审批不再误标「已完成」，在面板里批准或拒绝 | `graph.py` `_run_child`、`hub.py` `decide_task`、`task-panel.tsx` |
| 忙时可发消息，排队显示、可取消 | `thread/index.tsx` |
| 后台写入后前端自动重读，且不打断正在进行的回复 | `hub.py` `bump_rev`、`Hub.tsx` |
| 任务短标题；队友任务的步数与步骤只算本次的 | `graph.py`、`hub.py` `task_progress` |
| 每副本并发 10；短查询走事务模式连接池并带重试 | `run-cluster.sh`、`agent/db.py` |

**派与不派的边界**：两件以上的事、两步以上的事、要等 10 秒以上的、调研或写代码 → 派；
单独一件一步办完的小事、闲聊常识、斜杠命令、对本对话自身的操作、用户说别派 → 主对话直接做。

## 四、验证（:3080 主实例，临时侧聊）

### 验收原题（真实界面）
发「帮我查一下西雅图现在的天气，再算一下 2 的 20 次方，把两件事的结果一起告诉我」：

| 要求 | 结果 | 证据 |
|---|---|---|
| 右侧面板出现任务条目 | 过：两条任务，带逐步记录，8.9 秒时出现第一条 | `D1-panel-tasks-and-main-free.png` |
| 主对话没被卡住 | 过：9.0 秒发第二条「法国的首都是哪里」，显示排队，14.7 秒答出巴黎，此时两个任务都还在跑 | `D1-panel-tasks-and-main-free.png` |
| 结果回到主对话 | 过：两张结果卡加一个合成答复，没有手动刷新 | `D2-results-back-combined.png` |

### 回归
| 项 | 结果 | 证据 |
|---|---|---|
| B1 真去算 | 过：主对话直接 `sandbox_exec`，1048576，没有误派 | `B1-pass.png` |
| B3 另开对话 | 过：42 以结果卡回来，面板有逐步记录 | `B3-pass.png` |

B3 说明：这次子对话是心算出 42 的，没有调工具，它自己照实写明了。B3 判据不要求子对话调工具，所以判过。

### 边界（接口层，7 条普通话术一起并发）
最终规则下跑了 3 轮，每轮 7 条（4 条该派、3 条不该派），**21 条全部判对**；
后两轮在修好并发和连接后跑，8 批派单都是唤醒 1 次、结果卡数量正确、没有连接错误。
纯聊天首轮响应从 90 秒降到 3.4 秒和 6.6 秒。

第一版规则不行，如实记录：验收原题两次都没派（模型心算了 2 的 20 次方，把剩下的当成一件小事），
多步任务也有一条没派。改成「按用户说的件数算」后才稳定。

### 审批（ask 档，真实界面）
两个子对话先后停在面板审批卡上，点「批准」后从原处继续并合成答复：
`D3-approval-in-panel.png`、`D4-approval-continued.png`。截图里「已用 110/60 步」和「当前：已完成」是当时的显示错误，
之后已修；步数和排队显示已在接口上复测，「停下等你审批」这句文案没有再截图复测。「拒绝」按钮没有实测。

### 自动测试
`dispatch_tests.py` 16/16，`loop_omb_tests.py` 21/21，前端类型检查通过。
`loop_conformance.py` 18/19：T9 失败，在改动前的 `f2a090b` 上同样失败，与本单无关，没有处理。

## 五、过程中的影响
- **主实例页面坏过几分钟**（约 16:23–16:28）：前端用了 SDK 类型里有、React 版实际没实现的队列接口，页面报错打不开。已改为自己实现。
- 编排副本重启了 6 次，每次约半分钟不可用。重启前没有用户的任务在跑；中断的都是本单自己的测试任务。
- 内置浏览器测试途中被别处切到了 x.com，没有动那个页面，另开标签页做完。

## 六、清理
- 临时侧聊全部删除；主对话、侧聊 4、5、6 没动（开工时就只有这几条侧聊）。
- 测试批准产生的 2 条命令豁免、21 份子对话回报存档、沙箱 `/tmp` 里 2 个日志已删；`primes-probe.txt` 由任务自己删除。
- **没清的**：常驻队友 researcher 的对话里留下了至少 9 条测试任务的记录（重启中断的几条没有逐一核对），任务计数也相应增加。
  那条线程里还有以前的内容，要清只能整条重置，需要用户决定。
- 没碰 homelab、kuma.db、livedisk/、公司电脑；`tsconfig.tsbuildinfo` 是构建产物，没提交。

## 七、限制
- 具名队友共用一条线程，两件事派给同一队友会排队，不是真并行。
- 几个子对话同时用沙箱的默认会话时，出现过短命令超时再重试，拖慢但没有给出错误结果。原因没有深查。
- 排队消息存在浏览器里，刷新页面会丢。
- 派不派最终由模型判断；换模型或改提示词后，要重跑清单 B1、B3、B12。
