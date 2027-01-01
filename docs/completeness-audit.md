# 完整性审计：还差哪些东西（2026-12-26）

> 2026-12-31 补：下文讲的自制文件服务（Ganesha、活盘 livedisk、本地卷）都已去掉，文件现在怎么存见 [storage-layer.md](storage-layer.md)。留作研究记录。

方法（借 pstack 的几条原则）：**attack-the-premise**——不预设
「已经齐了」，专找反例；**prove-it-works**——每条结论给
文件/命令证据，不给印象；**show-me-your-work**——查过的、
清掉的疑点也列出来。审计对象是单仓库化的全部三部分，
参照系两个：Muse 那篇文章的 15 要素、OpenMausBot 的
要素集（平台层 + agent 层 + 产品行为）。

## 一、文章 15 要素：全有，差的是强度（4 项，均已声明）

15 项逐项有可运行对应物（对照表在 README），这一条经得起
复查。剩下的差距全是强度级、且都在文档里如实标注过：

1. Peer Transport 没有 ML-KEM-768 混合后量子那一半
   （X25519 + HKDF + AES-256-GCM 是生产形态；transport.py
   第 14 行注释写明未做及原因）。
2. authd 的调用方身份靠网络位置与约定，不是内核盖章
   （cgroup/pidfd）；KEK 是文件不是 HSM。
3. ~~审批分级只在编排层执法~~ 2026-12-26 已下沉到 sentinel 的
   /propose 与 /call（caller 维度，与编排层的 thread 维度并存）；
   已知限制见 human-loop-and-recovery.md 第四、五节。
4. ~~sentinel 的 approvals.json 没迁进 PG~~ 2026-12-26 已完成
   （approvals 表，同上）。

## 二、OpenMausBot 要素：agent 层 6 项做了 5 项

| 要素 | 状态 | 证据/说明 |
|---|---|---|
| Handoff 生命周期 | ◐ 大部分 | 进度/心跳/叫停/wake/出处/协调器都有实测；~~差 crossed-handoff 与拒收回落，pace 是定步~~ → 2026-12-27：crossed-handoff、拒收回落、三档自适应 pace 均已实现（见文末补记与 docs/deny-fallback.md、docs/adaptive-pace.md）；差的是 pace 档位无独立 worker、拒收账本是进程内 |
| Routines | ◐ | daily-brief 在跑、游标 commit-after-keep 实测；材料只有状态行没正文，检查项只接了 inbox 与子对话两样 |
| Decision model | ◐ | decide() 两个调用点在产线日志里有数；单供应商（magpie），没有它那种多供应商兜底顺序 |
| 审批分级 | ◐ | 四档+继承+哈希豁免实测全链；执法点在编排层（见一.3），豁免表是全局作用域（04 篇实现状态已注） |
| Agent 记忆与连续性 | ◐ | 记忆跨子对话复利实测；差「收尾自动沉淀记忆」的固定动作，技能修订史只镜像了 save_skill 一条路 |
| **可插拔引擎** | ◐ 部分（2026-12-27 更新） | ~~○ 未做~~ 已有 Engine 接口 + 两个可互换实现（langgraph / 手写 toolcall），AGENT_ENGINE 切换、设置页可见、同走 `_exec_gate`，见 docs/agent-engines.md；**仍无** Claude/Codex/Grok/Copilot 这类 CLI 原生引擎与原生子 agent 继承。原状：只有 LLM_BASE_URL/LLM_MODEL 换端点换模型；没有它那种 Claude/Codex/Grok/Copilot 多引擎插件层与原生子 agent 继承 |

另外两个它有、我们零实现的产品行为（grep 全仓为零命中）：

- **MCP 服务器支持**（它的 custom-mcp-servers）：我们的工具
  全是手写函数，没有 MCP client，外部工具生态接不进来。
  2026-12-26 补记：已实现，配置里登记 server 即可接入其工具，
  见 [mcp-support.md](mcp-support.md)。
- **常驻队友名册**：Custom Agent 是「定义 + 记忆文件」，
  每次 spawn 仍是新 thread；它那种有名有姓、长命、能被
  直接喊话的 teammate 对话，我们没有对应物。

划界（不算缺口）：它的 Electron 桌面 UI、Composio 集成、
聊天平台接入、安装器属于消费产品面，不在「复刻架构与
agent 行为」的范围里；我们的前端 + 语音管道是等价的
自有表面。

## 三、「能指导另一套实现」吗：审计前差 4 件，审计当场补齐

这一节是本次审计最实的收获。拿「陌生人只拿仓库能不能
再实现一套」当尺子，查出四处知识只在运行环境里、不在
仓库里——已在本次审计一并补进仓库：

1. **Agent 层六张表的 DDL 不在仓库**（只在我方临时脚本里，
   graph.py 里没有一句 create table）→ 已整理为
   `db/migrations/`（2026-12-28 起是唯一的建表来源）。
2. **Custom Agent 种子不在仓库**（researcher/summarizer 的
   AGENT.md 只活在家目录卷里，仓库 find 为零）→ 已收进
   `agent-backend/seeds/agents/`，附安装说明。
3. **agent-backend 没有 .env.example** → 已补（13 个键，
   只列键名与占位，不含值）。
4. **没有从零启动手册**（run-cluster 在全部文档里零提及；
   启动顺序、CLI 要单独装这些知识只在运维注记碎片里）
   → 已写 `docs/runbook.md`。

还没补的（列为下一步，不假装已完成）：

5. **测试几乎为零**：全仓只有一个测试文件
   （agent-backend/voice/test_fast_slow.py）。M1–M8 的验收
   全靠演练脚本与实测记录，没有可重复跑的回归套件；
   也没有 CI。一个「最佳实践」仓库应该有。
6. 子对话执行器仍寄生在副本进程内（死副本的子对话靠
   协调器标 stalled，不重跑）——生产形态是队列 + 独立
   worker，这条在 super-agent 文档里已声明。

## 四、结论

- 架构与机制：文章的整体架构 ✓、OpenMausBot 的核心
  agent 机制 ✓（除引擎插件层与 MCP 两项整缺、若干项
  是 ◐）。说「实现了两边的要素」成立，但要带上这份
  审计里的星号。
- 作为「指导另一套实现的最佳实践」：文档层（为什么、
  长什么样、真实 JSON）已经够格；复现层经本次补齐
  （schema、种子、env 模板、runbook）后，陌生人照着
  能把系统立起来；工程层（测试、CI、执行器队列化）
  还不是范本。这三层分开说，才是实话。

## 补记（2026-12-26 凌晨：按主人指示补齐，审计原文保留不动）

审计当晚主人点了四件，全部落地并实测，上表对应行以本节为准：

- **审批分级下沉 sentinel**（原一.3）：sentinel 的 /propose 与
  /call 已按 caller 等级执法（sealed 全拒、ask 拦会改状态的
  动作、等级随政策每 5 秒从 PG 刷新）；ask 豁免验票/验明/
  推理与只读查看（否则已批准的发送链路会被堵死，实测修正）；
  /send 对 sealed 同样拒绝。编排层 thread 维度与 sentinel 的
  caller 维度两层并存。
- **approvals 迁 PG**（原一.4）：approvals 表（本地 + Supabase）
  已建，登记/核销全走 PG、核销是单条原子 UPDATE（20 并发
  只成 1 次，实测），PG 不可用 fail-closed 返回 502；旧文件
  只在首启做一次性导入。顺带：Supabase 全部业务表已开启
  RLS，anon 角色零权限。
- **crossed-handoff**（原二表 Handoff 行）：同父去重（同任务
  哈希已有 running 子对话时合并到已有 sub）与回环拒绝已
  实现并实测；拒收回落与三档自适应 pace 仍未做。
- **decide 多供应商兜底**（原二表 Decision 行）：有序链已
  落地（默认链经网关探活组成为 haiku-5-5 → gemini-helium，
  每家 4 秒，第一家挂掉/端点不通时第二家接上、全挂 fail-open，
  decide_log 记 provider/model/errors，均有实测行）。
- **常驻队友名册**（原二「另外两个」之一）：teammates 表 +
  具名 agent 复用常驻 thread（暗号接力实测：第二个任务凭
  thread 上下文答出第一个任务的暗号，记忆文件逐字节未变
  作旁证）；80 条消息轮换、list_teammates / reset_teammate
  均已上线。同队友任务串行排队（不并行），这是复用 thread
  的固有代价，05 篇有记。
- **MCP 服务器支持**（原二「另外两个」之二）：已上线，见
  docs/mcp-support.md。官方 mcp SDK + langchain-mcp-adapters，
  filesystem 服务器 18 个工具在产线可调用，写类工具同样过
  审批分级闸门；streamable_http 只测过失败路径，未接真实
  远程 server。

仍未做的只剩：可插拔引擎（原二表，整缺如故）、拒收回落、
三档自适应 pace、测试套件与 CI（主人 2026-12-26 明确说
测试不用了，不再列为待办）。

**补记（2026-12-26，环境检查点）**：sandbox 与家目录都有了版本化检查点与回滚（tar 快照，经 edge → sentinel 授权，主 agent 三个工具，restore 过审批闸门），已实测；与 Sprites 块级快照的差别见 docs/skills-how-they-run.md 第五节。

**补记（2026-12-26，检查点竞态修复）**：验收发现家目录检查点没有与写暂存队列协调（create 漏掉已回 202 的写，restore 后旧的 pending 写仍会落盘），已修并按原时序实测：create 先排空队列（30 秒上限，超时 409），restore 把 pending 标为 `superseded`、永不落盘，恢复中到达的写排到恢复之后。语义见 docs/skills-how-they-run.md 第五节。

**补记（2026-12-26，R2 活盘后端 MVP）**：独立实验证明一块 ext4 盘的持久状态可以只在 R2（nbdkit + 1 MiB 块写直达；删缓存删容器后凭 R2 重挂，校验全中、fsck 干净，kill -9 后日志恢复正常），未接现网；异步上传、元数据层、fencing、版本化快照均未做，见 docs/r2-livedisk-mvp.md。

**补记（2026-12-26，R2 活盘后端 v1）**：阶段一完成，在独立测试卷上实现了内容寻址块 + 不可变 manifest + head CAS，带检查点回滚、读回校验和防重复挂载，五项演练（kill -9、弃缓存弃容器重挂、回滚、重复挂载被拒、独立校验）全过；未接现网，无 epoch 接管、后台上传、GC、压缩，见 docs/r2-livedisk-v1.md。

**补记（2026-12-26，cell 休眠 / 唤醒）**：peer-bob / peer-alice / sandbox 闲置 15 分钟由 warden 停掉，编排层工具调用时按需叫醒，已实测（调用到结果约 1.3 秒；停机与调用撞上、docker 不可用、30 秒超时三条路径也测过）；runtime-cell 不睡。顺带修了 edge 在 peer 重启后不重新握手、问答一直 502 的旧问题。见 docs/architecture-by-placement.md 1.5。

**补记（2026-12-26，子对话 Fork 独立沙箱）**：可从 sandbox 检查点或当前状态克隆出独立容器 + 独立卷，子对话凭 `sandbox_env` 在里面执行；流量仍走 edge → sentinel（按 forks 表校验 env），已实测 marker 一致、双向隔离、出口白名单、drop 后被拒。fork 不休眠、无数量上限，子对话用哪个环境是软约束，见 docs/super-agent-subconversations.md 第五节。

**补记（2026-12-26，存储收敛 + R2 快照）**：每类状态的唯一权威已定版，本地 postgres 退为 `offline-seed` 夹具、默认不启动；写暂存队列 `.staged` 落卷，重建 fileserver 不再丢；家目录 tar 快照每 24 小时自动上 R2、保留 7 份，上传、恢复、定时、清理均已实测。安全盒条目仍无离机备份。见 docs/persistence-and-recovery.md 与 docs/cloud-deployment.md 末节。

## 补记（2026-12-27：可插拔引擎 / 拒收回落 / 三档 pace，诚实版）

三项已实现并在 localhost:3080 上点过，证据与逐步记录在
`tools/evidence/engine-deny-pace-20261227/RECORD.md`。本节只写事实，不下“完成”结论。

- **可插拔引擎**：`agent/nodes/engines.py`。接口 = name / label / capabilities / build()；两个实现
  `langgraph`（原有）与 `toolcall`（手写 StateGraph，bind_tools + Send 逐个工具调用，约 100 行）。
  `AGENT_ENGINE` 在进程启动时读，**换引擎 = 重启编排副本**，没有运行时热切换。
  `/hub/engine` 与设置页显示当前引擎、能力声明、切换方式。两者的工具都在装配时套上同一道闸门，
  toolcall 引擎下也实测了 sealed 拒收。**没做**：CLI 型原生引擎、原生子 agent 继承；toolcall 没有上下文压缩。
  `VM_BACKEND=local|vps` 是算力层，与本项无关。
- **拒收回落**：sentinel/闸门拒收后工具返回结构化 JSON `{denied,reason,level,attempt,hint:"换方案…"}`，
  整轮不失败；同动作同参数再提被短路（不再问闸门）；每轮上限常量 `DENY_MAX_PER_TURN=3`，
  超限返回 `exhausted:true`，模型收尾向用户说明。账本是**进程内、按线程**的，副本重启或中断续跑会清零；
  `set_thread_level` 只能改严，放宽只能在界面操作（2026-12-28 封死）。
  详见 docs/deny-fallback.md（含与 OpenMausBot 的对照）。
- **三档 pace**：`agent/background/pace.py`。busy 250ms / parked 10s / idle 1h（`PACE_*` 可配），规则：有在跑的子对话或
  30 秒内有活动 → busy；否则有线程挂在审批卡 → parked；否则 idle。新活动经 PG NOTIFY 唤醒协调器，
  idle→busy 实测在约 1 秒内（轮询粒度 1 秒，不是精确测量）。当前档位、切换原因、各档间隔在设置页和 `/hub/pace`。
  **要点/限制**：协调器仍只有选举出的一个副本在跑；“parked”按 24 小时内处于 interrupted 的线程算（更老的视作遗弃）；
  busy 档的 250ms 只在有活跃子对话时用，对远程 PG 有持续查询成本，未做压测。
- **测试开关**：`AGENT_DENY_PROMPT=off` 仅用于验收，去掉系统提示里“被拒收时”一段，否则模型自觉不重提、短路分支触不到。

仍未做：CLI 原生引擎与原生子 agent 继承、引擎运行时热切换、账本跨副本持久化、
pace 的 worker 独立化与压测。
