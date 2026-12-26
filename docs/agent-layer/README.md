# Agent 层五件套（对照 OpenMausBot 的实现设计）

> 这一文件夹是 Agent Runtime 编排层的五个专题，每个一篇：
> 先写清 OpenMausBot 在单机形态里是怎么做的（机制细节，带它
> 仓库里的文件名与文档名），再按我们的云形态逐层映射，给出
> 落到本项目的实现步骤与验收标准。映射原则照旧：细节参考它，
> 形态按云——单机 harness → VM 外多副本编排，本地文件 → 家
> 目录服务 + PG，进程内状态 → 托管状态库。

| # | 专题 | 一句话 | 建议顺序 |
|---|---|---|---|
| 01 | [Handoff 协议](01-handoff-protocol.md) | 派活要有进度、能停、能唤醒，不是一发了之 | 先做 |
| 02 | [Routines](02-routines.md) | 定时与主动行为是一等公民：带游标的例行检查 | 第四 |
| 03 | [Decision model](03-decision-model.md) | 专门的快脑做路由与抽取，大模型只干正活 | 第五 |
| 04 | [审批分级](04-approval-levels.md) | 等级属于 agent、可被对话覆盖、被子对话继承 | 第三 |
| 05 | [Agent 记忆与连续性](05-agent-memory-continuity.md) | 每个 agent 有自己的地盘和一生，不是用完即散 | 第二 |

01 与 05 是一对：01 让派活有生命周期，05 让被派的 agent
成为常驻角色——两件做完，Super Agent 层才算完整。04 给这套
体系配上权限刻度，02 让 agent 自己会动，03 让调度变便宜。

## 运维注记（2026-12-25 夜实测得来）

- Caddy 的 lb_policy 已从 round_robin 改为 first：langgraph dev
  的 thread/run 簿记有进程内成分，同一条线的连续请求被轮询
  打散到不同副本时会间歇性报 __error__（run 本身在某个副本
  上其实跑成功了）。亲和到第一个健康副本后消失；多副本的
  续跑能力已由 checkpoint 在 PG 单独证明过，这里牺牲的是
  dev 拓扑的均衡，不是架构性质。生产版 Agent Server 的
  簿记在共享存储里，没有这一条。
- 同晚还挖出一个潜伏实例：:2024 一度被一个旧的单实例
  langgraph dev 占着（Caddy 早被 stop 杀掉、它不是），从 LB
  进去的 spawn 全灭、直连各副本却全好。run-cluster.sh 已加
  防呆：起 Caddy 前先清掉 :2024 上的非 Caddy 监听者。

## 一行看全层（真实数据）

五件套的全部状态都落在 PG 与家目录里。一条 handoff 的登记行
（节选，完整版在 01 篇附录）：

```json
{
  "id": "sub-9a2a22c9",
  "status": "done",
  "progress": "已产出阶段性文字",
  "wake_parent": true,
  "level": "approve-for-me",
  "provenance": { "decided_by": "default", "task_sha256": "f1bdadf808d7…" },
  "result_path": "agents/_default/threads/01a2b135-0658-7360-957d-5e592c157944/summary.md"
}
```

这一行同时踩中五篇：progress/tick_at 是 01 的心跳，
result_path 指向 05 的工作夹，level 是 04 的继承快照，
provenance.decided_by 是 03 的决定留痕，而把它汇总进每日
简报的，是 02 的 routine。
