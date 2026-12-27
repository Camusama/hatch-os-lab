# 三档自适应 pace（2026-12-27）

代码：`agent/pace.py`，由 `graph.py::_warden_loop` 使用（warden 由 PG advisory lock 选举，同一时刻一个副本在跑）。

| 档 | 默认间隔 | 配置 | 触发 |
|---|---|---|---|
| busy | 250 ms | `PACE_BUSY_MS` | 有在跑（非挂起）的子对话；或 `PACE_BUSY_LINGER_S`（30 s）内有活动（run 开始、派子对话、叫停、手动跑 routine） |
| parked | 10 s | `PACE_PARKED_MS` | 没有在干活的子对话，但有线程挂在审批卡（LangGraph status=interrupted，且 `PACE_PARKED_MAX_AGE_H`=24 小时内有动静）等主人 |
| idle | 1 h | `PACE_IDLE_MS` | 其余；等待会被最近一个 routine 到期时间或 cell 休眠截止时间截短 |

busy 档下清扫（标记 stalled、到期 routine）至少间隔 `PACE_SWEEP_MIN_S`（2 s），避免 250 ms 一次全表扫。

## 唤醒

协调器用 `LISTEN pace_wake` 等待；`run_started`、`child_spawned`、子对话叫停、`run_routine_now` 会 `NOTIFY pace_wake`。idle 状态下新活动立刻把协调器叫醒并切回 busy（经 Supabase 会话池实测 NOTIFY 约 1.1 s 到达；UI 实测 idle→busy 约 1 s 内，轮询粒度 1 s）。

## 可见性

`GET /hub/pace` 与设置页“引擎与协调器节奏”卡：当前档位、本档起于、上次切换原因、判定依据、各档间隔、条件快照（运行中子对话/等审批/距上次活动）、最近唤醒、切换/tick 数。状态写在 PG 单行表 `pace_state`（`db/schema.sql`）。

## 实测发现与限制

- 子对话撞上 `ask` 审批卡时，其 subconversations 行被标 done（结果文本是卡片说明），线程本身是 interrupted，所以“parked”按 interrupted 线程数判定，不是按 running 的子对话行。
- 只有选举出的一个副本跑协调器，没有重选举；busy 档对远程 PG 的持续查询成本未压测。
- 不做 worker 独立化；子对话仍在副本进程内线程里跑。
