# 持久化与换机恢复：Muse 路线在本仓库的实现

> 2026-12-31 补：家目录和沙箱文件的现状以 [storage-layer.md](storage-layer.md) 为准，下文讲卷 `home_data`、`home_staged`、`sandbox_ws` 的地方是旧布局。长任务中途机器断了，现在怎么接着做，见 [interrupted-tasks.md](interrupted-tasks.md)。

> 回答四个问题：家目录和 postgres 怎么持久化、新 VM 怎么起来、长任务中途
> VM 没了怎么恢复、文件都在哪。每个答案先给机制，再给本仓库的对应物；
> 全部结论由 `m7-drill.sh`（已删，在 Git 历史 1015233 里）实测支撑（证据日志在演练时生成）。

> **存放位置以文末「单一事实源定版（2026-12-26）」为准**：下文写于 M7，
> 其中本地 postgres、卷 `home_data`、SQLite 账本的角色都已改变。

先把两条路线摆正（这是理解后面一切的前提）：

- **编排层在 VM 之外**，两条路线都一样：Muse 的主 agent 不住在 VM 里，
  VM 里的 Runtime cell 只是它在本地的执行端；Synora 的 Runtime 同样在沙箱外。
- **区别在状态放哪**：Synora 是一对话一台临时 VM（E2B / AgentBox 式），靠
  VM 自身的暂停/恢复（auto_pause 冻住整台机器），状态全在 VM 身上，用户文件
  靠 FUSE 挂入。Muse 是一用户一台长期 VM、内部再分 cell，且**状态从来不
  放在 VM 身上**：三块东西在 VM 外面独立存活，VM 本身随时可以整台丢掉重建。
- 对安全盒的推论：凭据放 VM 外这个前提两条路线都成立，所以「独立凭据服务
  （authd）+ VM 内登录代理（loginagent）」的方案不受路线差异影响。

## 问题 1：家目录和 postgres 怎么持久化？

持久化的不是「VM」，是三块**独立于 VM 生命周期的存储**：

| 块 | 内容 | 真实 Muse | 本仓库 |
|---|---|---|---|
| 用户数据 | 家目录 | 独立盘，只挂给那台 VM，VM 换掉盘还在 | Docker 卷 `home_data`，挂在 runtime 容器的 `/home` |
| 系统状态 | 连接、授权、规则、消息 | postgres（VM 外的状态层） | `hatch-postgres` 容器 + 独立卷 `pg_data`，表：`connections / grants / rules / messages`（建表见 `db/migrations/`，由 `db/migrate.py` 执行） |
| 凭据 | 按连接密钥、安全盒条目 | authd 独占的密钥库，没有读出接口 | 卷 `authd_secrets`，只有 authd 容器挂载 |

机制本质：容器的可写层是临时的（容器删掉即消失），卷是独立的存储对象——
拆掉整个 compose 工程（容器 + 网络全删）只删容器，不删卷；新容器把同一组卷
挂回同一个容器内路径，应用看到的文件树和拆机前一模一样。**持久化 = 状态
只写进卷/外部服务，永远不写进容器层。** 这也是纪律：服务代码里凡是要留下的
东西，路径必须落在某个卷上。

postgres 的持久化细节：数据目录 `/var/lib/postgresql/data` 整个落在 `pg_data`
卷上；建表脚本只在卷第一次初始化时执行；之后无论容器重建多少次，连的都是
同一份数据文件。真实系统里这块通常是 VM 外的托管数据库或独立云盘，道理相同：
**数据库进程可以换，数据文件不跟进程走。**

## 问题 2：新 VM 怎么启动、怎么吃到这些东西？

四层各就各位，启动就是把四层重新拼起来：

1. **黄金镜像（只读）**：每个服务一份 Dockerfile 构建出的镜像，就是这台
   「VM」的出厂系统。镜像里只有代码和运行时，没有任何用户数据。
2. **新容器 = 新机器**：`docker compose up -d --build` 用镜像新建全部容器，
   每个容器一张全新的可写层（对应原图的 overlay：用完就丢，重启后是新的）。
3. **挂回三块盘**：compose 文件声明了每个卷挂到哪个容器内路径
   （家目录→runtime 的 `/home`、pg_data→postgres 的数据目录、
   authd_secrets→authd 的密钥目录）。挂载完成的那一刻，新机器就「吃到」了
   全部持久状态，不需要任何拷贝/导入步骤。
4. **身份连续**：authd 挂回原密钥库后，这台新机器在网络上仍是同一个身份
   （连接密钥、准入关系都在）；编排层（在宿主机上，一直活着）发现 edge
   恢复应答后，按账本接着干活（问题 3）。

真实 Muse 里对应的就是：新版黄金镜像拉起新 VM → 挂持久卷 → 宿主进程按
新镜像启动 → 编排层读回外置状态把新 cell 接上 → 负载按 VM ID 切过来。

## 问题 3：任务跑了 10 小时、VM 关机，再恢复怎么续？

靠的不是 VM 快照，是**外置账本 + 恢复时先核对远端**：

- **账本在 VM 外**：宿主机上的 orchestrator 把「任务是什么、拆成哪几步、
  每步做到没有」记在 `teaching-orchestrator/state.json`（主 agent 那边是 LangGraph 的
  SQLite checkpointer，`agent-backend/data/checkpoints.db`）。VM 关机，
  账本毫发无损，因为它从来不在 VM 里。
- **步骤状态分三种**：已完成、未开始、**在途未知**（发出去了、回执没回来
  VM 就没了——这步可能已做、可能没做，是恢复里唯一的难点）。
- **恢复协议**：VM 回来后，编排层不凭账本盲目重发，而是**先查远端真实
  状态**（这一步的结果在对方那里留没留下：peer 信箱里有没有这条消息），
  查到了就标记完成跳过，查不到才补发。所以同一件事不会做两遍（恰好一次）。
- **和 Synora 的对照**：auto_pause 是把整台 VM 连同内存冻住、解冻续跑，
  状态的家就是 VM 本身；Muse 路线是 VM 可以彻底消失，靠「状态外置 +
  重建 + 核对」续跑。前者恢复的是机器，后者恢复的是**工作**。

`m7-drill.sh` 的实测剧本（证据：`/tmp/m7-evidence.log`）：20 步任务由一个
看守进程盯着信箱，第 8 步落地瞬间冻住 edge/sentinel（让第 9 步真实地进入
在途未知），随即整台拆掉；编排层在宿主机上持续等待（日志里 5 行「等待」）；
新 VM 构建启动后它自动续跑，逐条核对信箱，最终 20 条消息每条恰好出现
一次；同时断言三块持久数据完好、容器层临时文件消失。

演练还撞出一个真故障，值得记下来：拆机的 SIGKILL 正好落在 sentinel 重写
`approvals.json` 的中间，文件被截成 0 字节，重建后 sentinel 读它必抛错、
投递全线失败——**状态文件非原子写，硬杀必留烂尾**。修法是纪律层面的：
先写临时文件、fsync、再 rename 替换（原子写），读时对坏文件容错（留底
改名、从空表恢复）。authd 的安全盒存储本来就是原子写，这次把 sentinel
也补齐了。这正是「账本可靠」的下水道细节：账本本身先得经得起硬杀。

## 问题 4：文件都在哪、怎么恢复回去？

完整文件地图（本仓库，容器内路径 ← 卷/宿主机路径）：

| 东西 | 在哪 | 恢复方式 |
|---|---|---|
| 家目录文件 | 卷 `home_data` → runtime 的 `/home` | 新容器挂回 `/home`，原样可见 |
| postgres 数据 | 卷 `pg_data` → postgres 的 `/var/lib/postgresql/data` | 新容器挂回，表和行都在 |
| 凭据（安全盒条目、连接密钥） | 卷 `authd_secrets`（只有 authd 挂） | authd 挂回即恢复，别人仍无路 |
| Sentinel 状态 + 审计日志 | 卷 `state_data` → sentinel 的 `/state` | 同上 |
| peer 信箱 / 共享块 | 卷 `bob_mail / alice_mail / bob_share / alice_share` | 同上 |
| 沙箱工作区 / 技能库 | 卷 `sandbox_ws / sandbox_skills` | 同上 |
| 编排账本 | 宿主机 `~/hatch-os-lab/teaching-orchestrator/state.json`；主 agent 检查点 `~/agent-backend/data/checkpoints.db` | 本来就不在 VM 里，无需恢复 |
| 黄金镜像 | Docker 镜像（各服务 Dockerfile 构建） | 重新构建/拉取，只读发放 |
| 容器可写层（overlay） | 随容器存在，删容器即消失 | **不恢复**——演练里的 `/m7-scratch.txt` 就是它，拆机后确认消失 |

「恢复回去」这个动作本身值得说清：**没有任何一步在拷贝文件**。恢复 = 新
容器按同一份 compose 声明把同一组卷挂回同一路径。数据从未离开过卷，离开
的只是读它的进程。

## 已声明的简化（和真实系统的差距）

- postgres 是单容器 + 本地卷；真实系统是 VM 之外的独立服务/云盘。容器只在
  `trusted` 网络上，peer 所在网络没有到它的路由，这条结构是真的。
- 卷是 Docker named volume（宿主机本地目录）；真实是云盘/网络存储，可跨
  物理机挂载——本仓库的「换机」是同一台宿主机上换容器集，已如实标注。
- 黄金镜像是本地构建、未签名；真实系统应签名后只读发放。
- 账本是宿主机上的 JSON 文件；真实系统在控制面的数据库里。
- postgres 的口令是教学值写在 compose 里；真实系统由 authd/密钥服务下发。
- sentinel 的实时策略目前仍读自己的 `policy.json`；postgres 里的
  grants/rules 是系统状态仓的正本，策略执行的迁移动作未做，已在此声明。

## 附：账本实测与一次真实事故（2026-12-25）

教学版 orchestrator 的账本 `teaching-orchestrator/state.json` 实测节选（M7 任务）：

```json
{"task_id": "cf5b57ec",
 "task": "让 Bob 说：M7-230539-01；让 Bob 说：M7-230539-02；…（共 20 步）"}
```

正文版的待定写入（checkpoint_writes 实测一行，字段含义见
`docs/human-loop-and-recovery.md` 附录 ⑤）：

```json
{"thread_id": "01a2af87-…", "checkpoint_id": "1f200bab-…",
 "task_id": "c037b8c7-…", "idx": 0, "channel": "messages",
 "type": "msgpack", "blob_bytes": 129}
```

**事故记录（同日晚）**：一次 Colima 重启（由 NFS hard 挂载的
僵死容器触发）后，多个本地 Docker 卷的内容丢失：sentinel 的
state_data（审计日志与批文登记）、家目录卷里预置的技能与备忘、
沙箱技能库、本地 PG 的历史投递行。而**真正要紧的状态一份没丢**
——LangGraph checkpoint 与 grants/connections 都在 Supabase
（VM 外的托管 PG）里，重启后原样读回；丢失的全是本地卷上的
缓存与夹具，已从 git 仓库（skills-examples）与重新播种恢复。
这恰好实证了本文的划分：**状态必须住在 VM 外的服务里；留在
本地卷上的东西，要按「可以丢、能重建」来对待。** 另一个同源
教训：宿主机到 edge 的 18080 端口转发在同次重启后失效（请求
落进失效的转发通道，表现为下游 DNS 报错），edge 已改挂
18088 并由 EDGE_URL 环境变量统一寻址。

## 单一事实源定版（2026-12-26）

每类状态只有一个权威。其余都是缓存、备份或夹具：可以丢，不能反过来覆盖权威。
「Supabase」指根 `.env` 的 `LAB_PG_DSN` 与 `agent-backend/.env` 的 `DATABASE_URL`，
两者是同一个库。

| 状态 | 唯一权威 | 缓存 / 副本及其角色 |
|---|---|---|
| LangGraph checkpoint | Supabase `checkpoints` / `checkpoint_blobs` / `checkpoint_writes` | `agent-backend/data/checkpoints.db` 是切换前的旧 SQLite，已停写；只有没配 `DATABASE_URL` 时才会启用 |
| 执法 grants 与 connections | Supabase `grants` / `connections` | sentinel 的策略缓存（见下）；`services/sentinel/policy.json` 是引导兜底 |
| 审批 approvals（含 `approval_levels`、`approved_commands`） | Supabase 同名表 | sentinel `/state/approvals.json` 是旧登记，只供一次性导入，已导完 |
| 子对话与例行任务（`subconversations` / `teammates` / `routines` / `routine_state` / `forks` / `cell_activity`） | Supabase 同名表 | 无 |
| 家目录文件 | R2 `home/main/files/`，历史版本在 `home/main/versions/`（2026-12-30 起，见 [storage-layer.md](storage-layer.md)） | 旧活盘 `vol/home-prod/`、`snapshots/` 的 tar、本地卷 `home_checkpoints` 是搬家前的存档，之后不再更新 |
| 机器的 `~` | R2 `hatch-e2b-home/`、`hatch-vm-home/`（JuiceFS，2026-12-31 起）；Sprites 在它自己的盘上 | 机器上的本地缓存，丢了从 R2 取 |
| 安全盒条目 | 卷 `authd_secrets`（只有 authd 挂） | 无，**也没有离机备份** |
| sentinel 策略缓存 `/state/policy-cache.json` | 不是权威，是**可重建缓存** | 权威是 Supabase；丢了不用恢复 |
| 本地 PG（`hatch-postgres`） | 不是任何状态的权威 | 离线播种与 m7 演练的夹具，在 profile `offline-seed` 里，默认不启动 |

**策略缓存的规则**：sentinel 启动先读 PG，失败才用缓存，缓存也没有才用 `policy.json`；
之后每 5 秒从 PG 刷新并覆写缓存。除 sentinel 外没有代码读这个文件。
不要手改它，也不要从它往 PG 回填。

**已知边界**：历史版本和留底都在同一个 R2 桶里，
能防误删、误改，防不了整个桶丢失或凭据失窃。

### 证据：两边早已不是同一份数据

2026-12-26 21:07 对两个库逐表 `count(*)`：

```
table                     supabase    local
approval_levels                  4        1
approvals                        3        0
approved_commands                1        0
cell_activity                    3        3
checkpoint_blobs              1414   无此表
checkpoint_writes             1448   无此表
checkpoints                    944   无此表
connections                      2        2
decide_log                      35   无此表
forks                            6        0
grants                          27       11
messages                         0        0
routine_state                    2   无此表
routines                         1   无此表
rules                            2        2
subconversations                34   无此表
teammates                        2   无此表
```

本地 PG 只有 `10-init.sql` 的种子行，当时也没有任何客户端连接。`cell_activity` 行数相同，
但 Supabase 最近一次更新是当天 21:02，本地停在 14:25。
旧 SQLite 里是 30 个 thread / 160 个 checkpoint，Supabase 是 92 / 944。
