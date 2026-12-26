# Super Agent 派子对话：这一要素我们有没有

> 结论：**没有。** 这是 OpenMausBot / Grok bot 那一层的 agent
> 产品要素，不在原图 15 要素里（原图的 peer 是「别人的 agent」，
> 不是「我的子对话」）。本文写清它是什么、我们现有什么擦边的、
> 缺哪几件、以及按云形态补齐的设计。

## 一、这一要素是什么

主对话（Super Agent）在对话进行中，能把子任务**派给子对话**：

- 子对话有自己独立的上下文（thread），不污染主对话的上下文；
- 子对话是完整的 agent：能多步调工具、自己往下推进，不是一问
  一答的函数调用；
- 异步：主对话派完可以继续聊别的，子对话跑完把结果**回报**
  主对话；可以同时派多个、可以中途追问进度、可以取消；
- OpenMausBot 的形态是多 bot：每个 bot 有自己的工作区与进程，
  主 bot 把活分给其他 bot 并行干、各自跑完回报——单机上是
  多进程，映射到云形态就是多 thread / 多副本。

## 二、我们现状（2026-12-25 实测盘点）

| 擦边能力 | 实情 |
|---|---|
| `ask_peer` 问 peer cell | **同步一问一答**，且对端不是完整 agent：peer 经 sentinel 调 hostsvc 的模拟推理作答，没有自己的工具循环与上下文连续性。这是「问邻居」，不是「派子对话」 |
| 语音快脑 `consult_slow_brain` | **真实的异步委派**：派活 → 先垫话 → 结果回来主动播报。但方向是快脑**向上**委派给主 agent，不是主 agent 向下派子对话 |
| 编排层 thread 机制 | 基础设施齐了：PG checkpoint 支持任意多 thread 并行存在、任意副本接手——缺的只是「派」这个动作本身 |
| 主 agent 的工具表（实测） | check_order / ask_peer / message_peer / sandbox_exec / save_skill / run_skill / list_skills / voice_agent / load_skill / read_home_file / write_home_file——**没有 spawn 类工具** |

所以缺口很具体：主 agent 不能在对话中新建一条子 thread、
给它一个多步任务、让它异步跑完再把结果送回主对话。

## 三、按云形态补齐的设计

复用现成件（checkpoint、sentinel 审批、PG 状态库都在），
只需三件新东西：

**① 一个工具**：`spawn_subconversation(task, brief)`——主 agent
调用后立即返回子对话 id，不阻塞主对话；另配
`check_subconversations()` 让主 agent（和用户在设置页）看
每个子对话的状态与结果摘要。

**② 一张登记表**（放同一个托管 PG，结构示意）：

```json
{"id": "sub-01a2b0c1", "parent_thread_id": "01a2af87-…",
 "child_thread_id": "01a2b0c1-…", "task": "把这三家店的退货政策查清并对比",
 "status": "running | done | failed | cancelled",
 "result_summary": null, "created_at": "…", "finished_at": null}
```

**③ 一条回报通道**：子 thread 跑完，把结果摘要写入登记表；
主对话在下一轮开始时先收一遍已完成的回报（有新回报就注入
上下文，像收到下属汇报）；急件可走 interrupt 唤醒。子对话
的权限边界：工具集继承主 agent，但一切对外动作照样过
sentinel 与审批卡；**子派子默认禁止**（深度 = 1），防失控
扇出；并发上限（如同时 ≤ 4 条）写进登记表的准入检查。

```text
主对话 ──spawn──→ 登记表（PG）──→ 任一编排副本拉起子 thread
  ↑                                    │ 多步执行（工具/checkpoint 照常）
  └──下一轮注入回报摘要 ←── 子 thread 写回 status=done + result_summary
```

与 OpenMausBot 的对应：它的「bot 工作区」= 我们的子 thread
（独立上下文 + 可选的家目录子目录），它的「bot 间消息」=
我们的登记表 + 回报注入，它的「主 bot」= 主对话。单机多进程
换成云端多 thread 多副本，语义一一对应。

工作量估计：一个工具 + 一张表 + 一个注入点，半天量级。
做不做、什么时候做，等主人定。
