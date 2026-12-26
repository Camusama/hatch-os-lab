# OpenMausBot 架构审计：它包含 Muse Network 的全部要素吗

> 问题：用户指定的参考仓库 milind-soni/OpenMausBot（开源 Grok Bot 替代
> 实现）是否已经包含了 Meta《How We Built Muse Network》的全部架构
> 要素？本表于 2026-12-25 对该仓库（commit `af69f0e`）克隆后全文检索
> + 精读文档与关键 server 文件得出，逐项给出结论与证据。
>
> 取证范围与限度：证据来自仓库文本（docs/ 与 server/ 原文），未运行
> 其代码；Muse 侧负责开机器的云端 Admin（openmaus-cloud）在文档中被
> 引用，但其本体不在本仓库，涉及条目只能按本仓文档判断。

**总判断：没有包含全部。** 它完整覆盖的是「产品/单机层」的同构物——
沙箱隔离、凭据只用不读、审批卡人机回路、离线直读+写暂存，这四件做得
非常扎实；缺的是 Muse 的「分布式系统层」整整一类：VM/cell 拓扑、
独立 authd 与准入票据体系、混合后量子 peer transport、网络文件系统
形态的存储服务、多副本无状态编排与外置账本恢复。差异**主要是定位
不同**——它刻意是本地优先、单机 harness、每用户至多一台云机器的
产品，用 bubblewrap 进程沙箱替代 VM cell、用 HTTPS+能力令牌替代
Noise 传输、用整卷备份替代账本恢复；只有少数地方是同定位下的机制
取舍（如审批卡未绑内容哈希、cgroup 只做 namespace 不做配额）。

| # | 要素 | 结论 | 证据与要点 |
|---|---|---|---|
| 1 | 编排层在 VM 之外 | 部分有 | README:121-122「One small harness server on 127.0.0.1 owns every agent process」，引擎进程在 bubblewrap box 里跑、与 server 分离（`docs/bot-box.md`）。但根本没有 VM 这一层：编排与执行是同一台机器上的两个进程域（本机，或 Cloud home 的一台 Fly 机器）。 |
| 2 | 每用户一台长-lived VM + 内部 trusted/untrusted 子区 | 部分有 | Cloud home = 每客户一台 Fly 机器、常开（`docs/cloud-pro.md`：no auto-stop, one machine always running，每客户独立 Fly 私网，卷 `omb_home` 绑该机）。但机器内部没有 VM 级 cell 划分：子区是「server（可信）vs 每轮一个 bubblewrap box（不可信）」的进程级划分；box 按**轮次**而非按会话划分。Team Cloud 另有 per-audience engine homes（`docs/team-cloud.md`），仍是同机目录级隔离。 |
| 3 | Peer cell 只读根、独立 namespaces/cgroup、无直达凭据路由 | 部分有（机制接近，粒度不同） | `docs/bot-box.md` + `server/bot-box/plan.ts`：`/usr`、`/etc` 只读绑定；数据目录在 box 里只呈现为一个空的私有文件夹；独立 PID namespace；网络 namespace 只有 loopback、仅两条桥接通道；到 server 只能走 harness gate 的 `/api/internal/*` + 每轮 capability bearer（`server/bot-box/harness-gate.ts`），到凭据只能走 broker token——没有直达 Vault 的路由。差别：cgroup 只有 `--unshare-cgroup-try`（仅 namespace），资源控制靠内存准入门（`server/engine-memory.ts`），不是 cgroup 配额。 |
| 4 | 独立凭据服务（authd 形态） | 部分有 | 只用不读做得很实：Vault 独立密钥封存（`server/vault-store.ts`：`logins.json.enc` + 0600 密钥文件，永不进备份/导出）；`server/secret-vault.ts` 用一次性 ref（绑定 bot+会话、TTL 1 小时、仅 server 自有工具可兑）把秘密递给 bot；凭据 broker（`server/bot-box/broker.ts`）把真 key 换成 per-process token（绑 bot+会话、≤24h、进程退出即撤销、上游固定、由 broker 注入真 key）。差别：它不是独立服务/进程，就在同一个 server 进程里；没有按连接隔离的秘密+HMAC 成绩单证明，没有准入票据，没有 2.5 分钟定期撤销检查（撤销是进程退出/会话事件驱动）。文档自陈缺口：无 base-URL 设定的 key 仍以明文进 box、订阅登录文件在 box 内可读。 |
| 5 | Sentinel 审查（会话作用域、审批卡绑哈希、内核标记身份） | 部分有 | 作用域有：审批级别按 bot 存、会话可覆盖、子线程继承会话级别（`docs/approval-levels.md`、`server/host/spawn-level.ts`）；卡片路由到正确的人（`server/ask-routing.ts`、`server/host/ask-cards.ts`）；box 侧唯一通道是每轮的 permission socket + capability bearer。**未验证到**：审批卡绑定内容哈希——所查文档与代码中没有这一机制；调用者身份是能力令牌/套接字，不是内核标记的身份。 |
| 6 | Edge + Peer Transport（混合 Noise ML-KEM-768+P-521、AES-GCM、成绩单 HMAC、BPF 出口） | 没有（按此具体形态） | 全仓检索无 ML-KEM、无 BPF。实际形态：边缘是 Caddy TLS（`deploy/fly/Caddyfile`）；出口是 HTTP 代理门按解析后地址拒绝私网/链路本地/元数据（`server/bot-box/egress-gate.ts`，应用层代理非 BPF）；借出电脑的链路是出站 HTTPS 长轮询 + per-grant 256-bit secret（`docs/cloud-pro.md`）。仓里确有一份 Noise 实现，但那是手机伴侣中继用的 `Noise_NKpsk0_P256_AESGCM_SHA256`（`companion/src/e2e/noise.ts`、`docs/phone-relay-server.md`）——握手参数和用途都不同，不是 peer transport。 |
| 7 | 后端只存元数据、5 分钟准入票、只能拒绝 | 部分有 | 形似处：Admin 用 HMAC-SHA256 签名（时间戳+nonce+body 哈希）开**单次、300 秒**的配对窗口（`docs/cloud-pro.md`，`ttlSeconds:300`）；Admin 还能签名下发 plan（`POST /api/cloud/plan`）、读签名健康报告；借出电脑注册表是刻意的纯元数据（`server/lent-computers.ts`：只存名称/平台/计数/时间）。差别：Admin 是完整的开通/计费/镜像滚动控制面（能批准、能开通），不是「只能拒绝」；5 分钟票是配对票，不是按连接的准入票；且 Admin 本体不在本仓（未验证其内部实现）。 |
| 8 | 持久化三块分离、都在 VM 外 | 部分有 | 逻辑分仓齐全：用户数据 `workspaces/<bot>`、`task-workspaces/`；系统状态 `messages.db`/`registry.db`（SQLite）；凭据 Vault 封存文件 + broker，且 Vault 被刻意排除在备份之外。但三块都在同一个数据目录、同一块 Fly 卷、同一台机器上——是同机分仓，不是三个独立的外部服务；且无 VM 可言，「在 VM 外」无从谈起。 |
| 9 | 换机恢复：外置账本+重建+先验远端、exactly-once | 部分有（零件有，形态不同） | 有：workspace 备份/恢复（`server/workspace-backup*.ts`，v2 格式、可续传）、整卷 tar 备份 + SQLite 一致性快照暂存（`server/cloud-backup-stage.ts`）、Move to Cloud 迁移；且有一处真正的 exactly-once：给云电脑发命令时每调用一把幂等键、在目标机用原子 `mkdir` 抢占、先到者执行（`server/cloud-computer-once.ts`）。但没有「外置账本 + 重建 VM + 先验远端」的任务级恢复：恢复 = 把备份/卷恢复到一台机器上，且文档明说「A volume binds to one machine and is never adopted by another」。 |
| 10 | 存储即服务（NFS 等，开机挂载，与 VM 生命周期分离） | 没有 | 家目录就是机器本地的 Fly 块卷（`omb_home` 挂在 `/data`），全仓无 NFS（仅有一处无关的 CalDAV WebDAV 解析）。跨机器拿文件靠的是文件级同步副本（见第 11 条），不是网络文件系统挂载。 |
| 11 | VM 不启动时编排层直读家目录、写暂存 | 有（全表最像的一条） | `docs/files.md` + `server/lent-copies.ts`：电脑离线时 `shared_computer` 的读请求由云端副本直接回答并标注新鲜度；写请求按活写同等规则校验（夹内、无链接/`.git`、≤256KiB、`expected_sha256` 比对）后暂存于 `sync/staged/`（上限 500 条/64MB/30 天），电脑回来时按冲突规则落盘，本机始终是权威。另：bot 自己的 memory/skills 就在 server 本地 `workspaces/<bot>`，引擎直读、无需任何执行环境先启动。注意拓扑是反的：这里「关着」的是用户的桌面机，副本在云端家机器上。展开见 `docs/orchestrator-direct-read.md`。 |
| 12 | 沙箱执行面（隔离执行、持久 shell、技能存取） | 部分有 | 沙箱 ✓：bot box（bubblewrap，见第 3 条）。技能 ✓：`workspaces/<bot>` 存 bot 的 memory 与 skills、技能带保存的修订版（`docs/bot-box.md`、`docs/memory.md`）。持久 shell 部分有：引擎进程跨轮次保温（keep-warm），会话在引擎进程里续；但没有一个独立的「持久 shell 会话」服务，shell 是引擎进程的一部分。 |
| 13 | 控制面（元数据注册表、隔离/恢复） | 部分有 | 仓内：借出电脑注册表（纯元数据 + Remove/forget 操作，先结束其会话再删记录，`docs/cloud-pro.md`）；平台租户管理可 pause/stop/remove 客户、suspend/resume 整个 workspace（`docs/platform-admin.md`）。但这不是按连接的注册表+隔离/恢复：对象是电脑和租户而非 peer 连接；真正的云控制面（开机器、镜像滚动、健康检查回滚）在仓外的 openmaus-cloud，未验证。 |
| 14 | 多副本无状态编排（共享 DB checkpoint、任意副本续会话） | 没有 | README:121「One small harness server on 127.0.0.1 owns every agent process」；状态在同机本地 SQLite；每 home 恰好一台机器一个 server 进程。这是刻意的单机设计。 |
| 15 | 审批人机回路 | 有 | 聊天内审批卡（README 截图 `approval-card.png`）；per-bot/per-会话审批级别（Ask for approval / Full access 等，`docs/approval-levels.md`）；README:178「permission broker turns every risky action into a decision you make」；无人值守 routine 的审批卡（`server/routine-unattended-approval.e2e.test.ts`）；卡片可路由、副本卡可在原处作答（`docs/team-cloud.md`）；被拒/被停的轮次不执行；精确命令可预先存为 always-allow（`server/always-allow.ts`）。注：默认级别是 Full access，卡片主要出现在 Ask 级别、提问和缺凭据时。 |

## 对本项目的用法（用户 2026-12-25 定调）

原则：**细节参考它，形态按云映射。** OpenMausBot 缺的只是云形态，
不是完成度——它的产品行为和机制细节（command loop、何时动用执行
环境、skill 怎么加载、什么在哪执行、审批、凭据 broker、离线副本、
沙箱配方、数据根组织）是完成度很高的现成实现，拿不准时先读它；
但落地到本项目时，一律先映射成云形态：

| OpenMausBot 的单机形态 | 本项目的云形态 |
|---|---|
| 一个 harness server 管全部 agent 进程 | 编排层在 VM 外、多副本无状态、状态在托管 PG 的 checkpoint 里 |
| bubblewrap box（每轮一个） | 每用户一台 VM、内部按信任分 cell；沙箱是编排层旁的执行面 |
| 数据根 （workspaces/<bot> 等） | 存储服务上的家目录：NFS 脸给 VM 挂载、只读 API 脸给编排层直读 |
| lent copies（电脑离线时云端副本答读、写暂存） | 同一语义，方向按云拓扑：编排层直读存储服务，写走 VM/沙箱执行面 |
| 凭据 broker 的 per-process token | 独立 authd：只用不读、准入票据、撤销检查 |
| 本地 SQLite（messages.db） | 托管 Postgres（系统状态表 + LangGraph checkpoint） |
| 整卷/整机备份恢复 | 外置账本 + 重建 + 先验远端，恰好一次 |

平台层五样（VM/cell 拓扑、独立 authd 与准入票据、混合后量子 peer
transport、NFS 形态存储服务、多副本无状态编排 + 外置账本恢复）
它有意不做，依据是原图；本 lab 的实现见 README 架构全图与各里程碑
文档（M3–M8）。

## 附：一个真实数据点（转录自对方源码）

正文说它的 handoff 协调器按忙闲变速——这是它
`server/handoff-ticks.ts` 里的 pace 常量原值，转录成 JSON
（三档的量级差就是它的设计意图：忙时亚秒、停泊时秒级、
空闲时只剩每小时一次的清理）：

```json
{ "busy": 250, "parked": 10000, "idle": 3600000 }
```

（单位毫秒。我们自己的协调器目前是 20 秒定步，差距与借鉴
顺序见 docs/agent-layer/01-handoff-protocol.md。）
