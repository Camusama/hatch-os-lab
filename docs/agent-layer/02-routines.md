# 02 · Routines：定时与主动行为是一等公民

> 2026-12-28 补：`graph.py` 已拆开，只剩装配。下文写的 `graph.py` 函数是当时的位置，现在在哪看 `agent-backend/README.md` 的文件表。

## OpenMausBot 是怎么做的

它有一个 routines 引擎（`server/routines.ts`），routine 不是
一条 cron 命令，而是一个**带检查项的例行任务**：

- **检查项（checks）**：一个 routine 由若干 check 组成，典型
  三类——`calendar`（未来 36 小时内的日程）、`mail`（自游标
  以来新到的邮件）、`runs`（其他 routine 的运行结果）。每个
  check 有自己的处理指令。
- **游标与 seen 账（幂等的核心）**：每个 routine 的游标、已
  判定过的条目 id、当天运行次数都存在 `routine-checks.json`。
  **游标只在这一轮的回答被确认保留之后才推进**——中途失败，
  游标不动、退避、下次重来，同一封邮件永远不会被处理两遍，
  也不会被漏掉。
- **主动 owner**：有一只被指定的 bot（proactiveOwner）负责
  主动行为，默认 routine 叫「Keep an eye on my day」：每天
  生成一张简报卡，**无事不发**——没有值得说的事，那天就不
  出现。简报卡在固定对话里原地编辑，不刷屏。
- **确定性自动化是另一条线**：`automation-queues` 跑不需要
  模型判断的固定自动化（队列化执行），与需要 agent 判断的
  routine 分开——便宜的事不烧模型。

## 我们的现状

复刻品里的 agent 完全被动：没有定时 turn、没有 internal turn
（系统发起的轮次）、没有游标概念。Muse 本人的 cron 在产品
之外，不算复刻品的能力。

## 按层映射到我们这里

| 层 | 做什么 |
|---|---|
| 状态层（PG） | 两张表：`routines`（id、owner agent、指令、检查项定义、开关、节奏）与 `routine_state`（routine_id、check_name、cursor、seen_ids、last_run、run_count） |
| 编排层 | 调度器：任一副本里的定时线程（PG 抢锁单实例）按节奏唤醒到期的 routine，以 **internal turn** 的形式给 owner agent 的常驻 thread 发起一轮——消息带 `[routine:<name>]` 标记，与人发的消息在同一 thread 里但来源可辨 |
| agent 层 | routine 的指令就是一段写给 owner agent 的常驻任务说明（放它的家目录，见 05 篇）；agent 按检查项逐个处理，处理完把「本轮简报」作为结果交回 |
| 提交语义 | 调度器在简报成功写入目标 thread 之后，才把各 check 的游标推进到本轮位置；失败则游标不动、退避重试——照抄它的 commit-after-keep |

## 实现步骤

1. PG 建两张表；家目录加 `routines/` 目录存 routine 定义
   （名字、节奏、检查项、指令），先落一个默认 routine：
   「每日简报」——检查项 = 家目录 inbox.log 新增行 + 子对话
   登记表新完成项（都是现成数据源，不依赖外部账号）。
2. graph.py：识别 internal turn 标记的话术与权限（routine
   发起的轮次里，对外动作照样过 sentinel 与审批，不因为
   是系统发起就放行）。
3. 调度器线程：60s 一跳扫到期 routine（节奏粒度先做到分钟
   级），抢锁、发 turn、收结果、推游标、写 run 账。
4. 简报落点：owner agent 的一条常驻 thread；无事时 agent
   按指令回 `无事`，调度器识别后不落卡（无事不发）。

## 验收

- 到点后简报 thread 里出现一张当日简报，内容来自真实新增
  数据（inbox 新行、子对话完成项）；
- 人为让一轮失败（比如临时停掉某个数据源），游标不推进，
  恢复后同一批数据只被处理一次，不重复不遗漏；
- 没有新数据的日子，简报 thread 里不出现新卡；
- 杀掉正在跑 routine 的副本，另一副本接手调度，游标账
  完整（PG 里查得到）。

## 实现状态（2026-12-25 夜，已落地并实测）

- PG 两表 routines / routine_state 已建；默认 routine
  `daily-brief`（24 小时，检查项 = inbox.log 新增行 + 自游标
  以来新完成的子对话）已种子化。
- 协调器（见 01 篇的 warden）到期接手：先收集材料，两项皆空
  就只顺延 next_due 不发轮次（无事不发）；有材料才给 owner 的
  常驻简报 thread 发 internal turn（带 【routine:daily-brief】
  标记），简报成功写入后才推进游标，失败顺延 5 分钟退避、
  游标不动——commit-after-keep 已按设计实现。
- 实测：手动触发后 6 秒内简报 thread 建立，首份简报基于当天
  真实子对话活动生成（10 条：7 完成 / 2 失败 / 1 取消，与当晚
  测试活动吻合）；游标随后推进，next_due 推到 +24h。第二次
  触发恰逢新的子对话完成，产生了第二份简报——不是重复投递，
  是真有新材料。
- 已知简化：材料里的子对话只有状态行、没有回报正文（首份简报
  里 agent 自己也指出了这一点）；检查项暂未接日历/邮件（我们
  没有对应的数据源在复刻品内）；节奏粒度分钟级。

- 2026-12-28 修正：inbox.log 每行是 JSON，以 `{` 开头属正常数据；
  简报对话的登记丢了（404）就用原 id 补登记，历史不丢；失败每
  5 分钟重试，一轮最多 3 次，用完停到下个正常周期，每次失败记在
  `loop_events`（kind=routine）和 `routines.last_error`；跑之前先
  占住，同一轮不会重复启动。

## 附：真实 JSON 实例

`daily-brief` 在 PG 里的两张表（2026-12-25 夜实测后原样）：

```json
{
  "name": "daily-brief",
  "owner": "main",
  "interval_hours": 24,
  "enabled": true,
  "brief_thread_id": "01a2b114-a34c-765f-99be-d9355f501bc2",
  "next_due": "2026-12-26T23:02:16.545321-08:00"
}
```

```json
[
  { "routine": "daily-brief", "check_name": "inbox", "cursor": "0" },
  { "routine": "daily-brief", "check_name": "subs", "cursor": "1798268516" }
]
```

subs 的游标是上次简报成功落库时的时间戳——它只在简报写进
brief_thread 之后才被推进到这个值；inbox 游标是已读行数，
当晚 inbox.log 不存在（家目录重播种后未再产生），所以停在 0，
这一项检查被如实跳过而不是报错。

## 管理（2026-12-29）

「设置 → 通用 → 定时任务」能看、能管，接口是 `GET /hub/routines` 和 `POST /hub/routines/{名字}/{run|pause|resume}`。

- 运行记录直接读 `loop_events`（`kind=routine`）：结果、为什么跑（到点 / 手动 / 重试）、摘要、错误，列最近 5 次。
  没有新内容、没写简报的那次也记，写明「没有新内容」。更早的记录没有原因和摘要。
- 暂停时正在跑的那次会跑完。恢复时已经过点的，从现在起重新数一个周期，不会一恢复就突然跑。
- 暂停着不能立即运行；正在跑时再点也不会重复启动。
