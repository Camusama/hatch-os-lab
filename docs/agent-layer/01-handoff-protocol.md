# 01 · Handoff 协议：派活要有生命周期

> 2026-12-28 补：`graph.py` 已拆开，只剩装配。下文写的 `graph.py` 函数是当时的位置，现在在哪看 `agent-backend/README.md` 的文件表。

## OpenMausBot 是怎么做的

在它那里，「一个 bot 把活交给另一个 bot」叫 handoff，是一套
有状态的协议，不是发一条消息了事：

- **角色**：有 Chief（协调者）和 teammates（常驻下属）。Chief
  用 `coordinate_bots` 协调、用 `start_thread` 给某个 teammate
  开一条工作 thread 并声明 `report_back`（干完回报给谁）。
  被派的 thread 有自己的上下文，但归属关系登记在案。
- **协调器心跳（handoff-ticks）**：有个 coordinator 以自适应
  节奏 tick：忙碌 250ms、停泊 10s、空闲 1h（`server/handoff-ticks.ts`
  原文的 pace 表）。任何写入都会 `kick()` 一下让它立刻 tick；
  tick 时检查哪些 handoff 到期、超时、该催、该收。节奏随忙闲
  变，既不迟钝也不空转。
- **全套生命周期动作**：`handoff-wake`（被派方能唤醒派方）、
  `handoff-stop`（中途叫停）、`handoff-status`（查状态）、
  两条 handoff 交叉时的处理（crossed-handoffs）、派错/拒收的
  回落（delegated-question-fallback、team-refused-handoff）。
- **名册与出处**：`peer-roster` 是 bot 名册（谁是谁、归谁管），
  `peer-provenance` 给每条跨 bot 消息标出处——谁说的、以谁的
  名义说的，事后可查。
- **连引擎原生的子 agent 也纳入**：Claude 引擎自己派的
  subagent 会被浮现到聊天里（claude-subagents），而不是黑箱。

## 我们的现状

昨晚刚落地的 spawn 是胚胎版：`spawn_subconversation` 起一个
后台线程拉起子 thread，结果写回 PG 登记表，主对话靠
`check_subconversations` 轮询收。没有进度（跑到哪一步黑箱）、
不能停、子对话不能主动唤醒主对话、子对话用完即散、回报不带
出处链。

## 按层映射到我们这里

| 层 | 做什么 |
|---|---|
| 编排层 | 协调器：一个轻进程（或挂在任一副本里的定时任务，靠 PG 抢锁保证单实例）按 pace 表 tick 登记表——busy 时亚秒级、idle 时小时级；tick 里做超时判定、停滞检测、完成收割 |
| 状态层（PG） | 登记表升级：加 `progress`（最新一步摘要）、`tick_at`（最后心跳）、`cancel_requested`、`wake_parent`、`provenance`（派出方 thread + agent + 任务原文哈希） |
| 执行侧 | 子对话执行器每完成一个工具步就回写一次 progress + tick_at（从子 thread 的 state 里取最后一步）；查 `cancel_requested` 为真就停 run 并标 cancelled |
| 呈现 | 主对话 check 时拿到的是带进度的状态行；子对话完成且标了 wake 的，主对话下一轮开头先注入回报（已有雏形），急件走 interrupt 唤醒 |

## 实现步骤

1. PG：`subconversations` 加五列（progress / tick_at /
   cancel_requested / wake_parent / provenance jsonb）。
2. graph.py：`_run_child` 改为轮询式执行（runs/stream 或分段
   wait），每段把子 thread 最新消息摘要写回 progress；
   新增 `stop_subconversation(id)` 工具（置 cancel_requested，
   执行器在段间检查后调 runs/cancel）。
3. 协调器：先做进程内版（副本启动时起一个 tick 线程，PG
   advisory lock 选主），pace 表照抄 250ms / 10s / 1h 三档；
   超时（如 15 分钟无 tick）标 stalled 并写进 check 的输出。
4. provenance：spawn 时把 {parent_thread_id, agent_name,
   task_sha256} 写进登记行，回报时原样带回并展示。

## 验收

- 派一个多步子任务，check 中途能看到它「正在做第几步、干什么」；
- 对运行中的子对话下 stop，它几秒内停下并标 cancelled，正在跑的命令也一起停；
- 子对话完成时主对话下一轮自动收到带出处（哪个 agent、原任务
  哈希）的回报，不用手动 check；
- 杀掉正在跑子对话的那个副本，协调器在超时后把该行标 stalled，
  主对话 check 时如实看到，而不是永远 running。

## 实现状态（2026-12-25 夜，已落地并实测）

- 登记表已加 progress / tick_at / cancel_requested / wake_parent /
  provenance / level / result_path 七列；`_run_child` 改为轮询执行：
  每 3 秒回写进度（`_describe_step`）与心跳，段间检查取消标记。
- `stop_subconversation` 工具实测：对运行中的子对话下令，它在下一
  步之前停下，登记状态 cancelled（sub-bf6d2ce7）。
- wake 注入实测：wake=True 的子对话完成后，回报以一条
  【子对话回报 · sub-9a2a22c9（默认）】消息直接注入父对话，
  父对话无需主动来收。
- 协调器（warden）：每个副本都起一个线程，PG advisory lock 选主，
  20 秒一跳；实测把一个人为做旧（心跳 20 分钟前）的 running 行
  标为 stalled 并写明判定理由。
- 出处（provenance）：每次 spawn 写 {parent_thread_id, agent_name,
  task_sha256, decided_by}，decide 选人时 decided_by 带理由原文。
- 与 OpenMausBot 的差距仍在：它的 pace 是 250ms/10s/1h 三档
  自适应，我们的协调器已改为三档自适应（2026-12-27，见 docs/adaptive-pace.md）；crossed-handoff 已做
  （见下节），拒收回落已做（2026-12-27，见 docs/deny-fallback.md）；子对话执行仍寄生在某个副本的进程内线程上，
  副本死掉时靠协调器标 stalled 兜底，不是队列 + 独立 worker。

### crossed-handoff（2026-12-26，已落地并实测）

spawn 在真正派出之前查登记表（graph.py 的 `_spawn_refusal`），
任务是否相同按 provenance.task_sha256（任务原文的 sha256）判定，
所以只认一字不差的重复，换个说法的同义任务不会合并：

1. **同父去重**：同一父对话名下已有 running 的同任务，不新派，
   返回已有的 sub id。后一次带 wake=True 的话，要求会并到已有
   那行上。去重不看 agent：同一任务换个 agent 再派也会合并。
2. **回环拒绝**：调用者自己是某个子对话，且派出它的父对话名下
   正跑着同一任务，拒绝并写明是哪一行。深度上限 1 仍在其后兜底。

检查做两遍：decide 选人之前一遍（省掉注定不派的决策调用），
登记时在按父对话加的 PG advisory lock 里再一遍，模型同一轮里
并行调两次 spawn 也只派出一个。登记时即写 tick_at，副本在开跑
之前死掉的行也能被协调器标 stalled，不会一直挡住同一任务。

实测：

- 同一父对话连派两次「sleep 100 && echo crossed-ok」：第二次返回
  「同一任务已在执行（crossed/重复派发已合并）：sub-b151b3a7」，
  登记表只有这一行 running。
- 同一轮并行两次相同 spawn：只有 sub-4bbd858c 一行。
- 以 sub-b151b3a7 的子 thread 身份再派同一任务：「拒绝派出
  （crossed-handoff 回环）」；派别的任务则由深度限制拒绝。
  这条是用脚本把当前 thread 换成子 thread 直接调工具函数测的，
  没有诱导真实子对话去派。

## 附：真实 JSON 实例

一条跑完的 handoff 在登记表里的完整样子（2026-12-25 23:16 的
wake 实测，`select row_to_json(...) from subconversations
where id='sub-9a2a22c9'` 原样输出）：

```json
{
  "id": "sub-9a2a22c9",
  "parent_thread_id": "01a2b134-e429-7595-a6ae-c132954354dd",
  "child_thread_id": "01a2b135-0658-7360-957d-5e592c157944",
  "agent_name": null,
  "task": "用沙箱（sandbox_exec）执行命令 echo wake-test-ok，并回报输出。",
  "status": "done",
  "result_summary": "任务完成：已在沙箱中执行 `echo wake-test-ok`，输出为 `wake-test-ok`，退出码 0，执行正常。",
  "created_at": "2026-12-25T23:16:11.850092-08:00",
  "finished_at": "2026-12-25T23:16:18.947913-08:00",
  "progress": "已产出阶段性文字",
  "tick_at": "2026-12-25T23:16:18.785628-08:00",
  "cancel_requested": false,
  "wake_parent": true,
  "provenance": {
    "agent_name": null,
    "decided_by": "default",
    "task_sha256": "f1bdadf808d77dc8c513204f1a560cf7d404875f63f6e42480cd7052a2f5e474",
    "parent_thread_id": "01a2b134-e429-7595-a6ae-c132954354dd"
  },
  "level": "approve-for-me",
  "result_path": "agents/_default/threads/01a2b135-0658-7360-957d-5e592c157944/summary.md"
}
```

字段与协议动作的对应：progress/tick_at 是执行器每 3 秒回写的
心跳（协调器靠 tick_at 判停滞）；cancel_requested 是 stop 的
落点；wake_parent=true 的行一完成就触发向父对话注入回报；
provenance 是出处链（谁派的、任务哈希、选人是谁决定的）。
