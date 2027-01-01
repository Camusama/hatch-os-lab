# 架构全图（按部署位置组织）

> 2026-12-31 补：下文讲的自制文件服务（Ganesha、活盘 livedisk、本地卷）都已去掉，文件现在怎么存见 [storage-layer.md](storage-layer.md)。留作研究记录。

> 组织原则：不按功能罗列，而是按**东西到底住在哪**分三层——
> VM 里面、编排层（K8s 上）、这两者之外。每层先给总表，再给
> 详解：镜像是什么、开机怎么起来、跑起来里面长什么样、有几个
> 副本。数字凡属推演的都标明，实测的给出处。

## 一、VM 里面

| 组件 | 职责 | 本项目对应 |
|---|---|---|
| Runtime cell（可信） | 主 agent 的本地执行端：hatch 守护进程、审查员（reviewer）、outbox/mailbox | `hatch-runtime` 容器 |
| Peer cell（低信任，每对话一个） | 装单个对话的对端 agent：只读根、无路可达 authd | `hatch-peer-bob`、`hatch-peer-alice` |
| Sandbox 执行 cell（低信任） | 跑 agent 写的任意代码：能装软件（记账，换机器自动装回）、工具盘只读、无凭据、出网过白名单门 | `hatch-sandbox` 容器 |
| Edge（VM 的门户） | VM 唯一对外通道：Peer Transport 端点、主 agent 通道入口 | `hatch-edge` 容器（宿主机 :18088） |
| Sentinel（执法点） | 动作白名单、敏感提议扣下走审批、哈希绑定批文 | `hatch-sentinel` 容器 |
| loginagent（凭据使用端） | 向 authd 兑一次性令牌代填；凭据本体在第三层 | `hatch-loginagent` 容器 |

### 1.1 这台 VM 到底是什么

一个用户一台，长期存在。它不是「一台装了 agent 的电脑」，而是
**一个用黄金镜像（golden image）拉起来的、内部切好信任舱的
执行盒子**：

- **根文件系统只读**，来自黄金镜像——所有用户的 VM 开机那一刻
  长得一模一样；运行时写的东西进每 cell 自己的临时层（overlay），
  重启即弃。所以 VM 里没有任何一份唯一状态，整台炸掉不心疼。
- **镜像里装什么**（原图形态）：精简 Linux + hatch 守护进程
  （cell 的管家：拉起/看护各 cell、outbox/mailbox 投递）、runtime
  cell 的程序（本地执行端 + 审查员）、edge 传输端、loginagent、
  以及 peer cell 与 sandbox 的**空白模板**（有对话进来才实例化）。
  镜像里**不装**：用户文件、对话状态、任何凭据——三者都在第三层，
  开机后按需挂载/兑取。
- **本项目的实测镜像**（`docker images` 原文，容器代 cell）：

| 镜像 | 大小 | 装的是 |
|---|---|---|
| hatchos/runtime-cell:1.0 | 218MB | python 运行时 + NFS 客户端 + runtime 程序 |
| hatchos/peer-cell:1.0 | 116MB | peer 程序 + 传输层（bob/alice 共用一个镜像，靠环境变量分身） |
| hatchos/sandbox:2.0 | 376MB | Debian + python + 沙箱守护进程 |
| hatchos/tools:1.1 | 内容 418MB | node、uv 等工具，灌进一个卷，只读挂进沙箱，自己不跑 |
| hatchos/memory:1.0 | 785MB | 记忆索引服务 + 本机小模型 |
| hatchos/edge:1.0 | 116MB | edge 程序 + 传输层 |
| hatchos/sentinel:1.0 | 111MB | sentinel 程序 + PG 驱动 |
| hatchos/loginagent:1.0 | 79MB | 代填端，极小 |

### 1.2 开机流程（VM 从零到能干活）

1. 平台按黄金镜像拉起 VM（本项目：compose 拉起各容器）；
2. runtime cell 的 entrypoint 先把家目录从文件服务 **NFS 挂到
   /home**（挂不上就重试，不带病启动），再启动本体，并开始
   每 20 秒写一次心跳文件 `.vm-alive`；
3. hatch 守护进程向控制面报到，控制面只记元数据（谁的 VM、
   在哪、活没活）；
4. 有对话进来才实例化对应的 peer cell；要跑代码才用 sandbox；
5. 登录网站时 loginagent 现场向 authd 兑令牌——凭据从不预置。

### 1.3 跑起来里面长什么样

```text
┌─────────────────────── 用户 VM（黄金镜像，只读根）──────────────────────┐
│                                                                          │
│  ┌─ Runtime cell（可信）─────────────┐   ┌─ Peer cell · bob（低信任）─┐  │
│  │ entrypoint: 挂 NFS → /home        │   │ python3 app.py            │  │
│  │ python3 app.py                    │   │ 只读根 · 独立网络区        │  │
│  │  ├ hatch 守护（看护/投递）         │   │ 够不着 authd / 够不着 runtime│  │
│  │  ├ reviewer 审查员                │   └──────────────┬────────────┘  │
│  │  └ outbox / mailbox               │   ┌─ Peer cell · alice ───────┐  │
│  └──────────────┬────────────────────┘   │ （同模板，另一对话）       │  │
│                 │ 审查/批文               └──────────────┬────────────┘  │
│  ┌─ Sentinel ───┴───────────┐   ┌─ Sandbox cell ──────┴─────────────┐  │
│  │ 白名单 · 扣留 · 审计      │   │ python3 app.py（守护进程）         │  │
│  │ 策略读 VM 外的 PG         │   │ 只读根 · 无凭据 · 出网过 egress 门 │  │
│  └──────────────┬───────────┘   └──────────────┬────────────────────┘  │
│                 │            ┌─ Edge（唯一门户）─┴──────────────────┐  │
│                 └────────────┤ 传输加密 · 证明校验 · 主 agent 通道   ├──┼──→ 外面
│                              └───────────────────────────────────────┘  │
│  /home ← NFS 挂载（文件本体在 VM 外）   凭据 ← 用时向 authd 兑（不在 VM） │
└──────────────────────────────────────────────────────────────────────────┘
```

进程视图（`docker top` 实测原文节选）：runtime cell 里就是
entrypoint shell + 一个 python 主进程 + 心跳的 sleep；sandbox
与 peer 里各只有一个 python 守护进程——cell 内部刻意保持单薄，
复杂性都在编排层和状态层。

网络（实测 6 个隔离区）：trusted（runtime/sentinel/fileserver/
authd 所在）、peerzone、peerzone2（两个 peer 互不可见）、
sandboxzone（只有 sentinel 和出口门）、hostzone、wan（只有
出口门能出公网）。

### 1.4 副本数：VM 没有副本

- **VM 本身：每用户恰好 1 台，没有 replica 的概念。** 它是
  单写者的地盘（家目录关联、cell 布局都是独一份），高可用不靠
  多开几台，靠「坏了能整台重建」——状态在外面，重建后按账本
  续上（见 human-loop-and-recovery 的恢复流程）。
- **cell 的数量随负载变**：runtime cell 1 个；peer cell =
  活跃对话数（一个对话一个）；sandbox 按需起、闲置回收。
- 本项目单机上就是 12 个容器代这一台「VM」里的全部角色。

### 1.5 休眠与唤醒（2026-12-26）

闲置的 cell 停掉、要用时再叫醒，学的是 Sprites 的 idle sleep 与
wake on demand。

| cell | 睡不睡 | 原因 |
|---|---|---|
| peer-bob / peer-alice / sandbox | 睡 | 状态都在卷里，停掉不丢 |
| runtime-cell | 不睡 | reviewer 住在里面，审批链要随时能扣件 |

- **谁管**：编排层。登记在 PG 的 `cell_activity` 表。warden 线程
  （PG advisory lock 选主，只有一个副本在跑）每 60 秒取一次各 cell
  的最近活动时间，闲置超过 `CELL_IDLE_SLEEP_MINUTES`（默认 15）就
  `docker compose stop`。
- **唤醒**：graph 工具打 edge 之前先过 `_ensure_cell_awake`：睡着就
  `docker compose start`，等健康路径通了再继续；30 秒不通就向模型
  如实报「cell 唤醒超时」。实测从工具调用到拿到结果约 1.3 秒。
- **唤醒只走编排层这条路**，与 Sprites 唤醒走控制面一致。绕过它直连
  edge（demo 脚本、前端的系统页与技能页）打到睡着的 cell，得到的是 502。
- **单写者约束**：compose 的一个 service 只有一个容器，start 幂等，
  多个副本同时唤醒也只会有一份。这对应 Sprites「同一 Sprite 绝不能
  双宿主机开机」，但只在单台 Docker 主机上成立：这里没有跨主机的
  epoch / 租约，换成多宿主机就要另做 fencing。
- **停机与调用不打架**：warden 停机期间握着该行的行锁，工具放行前也要
  更新同一行；撞上时工具等停完、看见 sleeping 再唤醒。
- **睡着会丢什么**：停的是容器，不是内存快照。sandbox 的 shell 会话
  （cwd、环境变量）、后台进程、`/tmp` 和内存里的 journal 都会没；
  `/workspace`、`/skills`、检查点和 peer 的信箱在卷里，不受影响。
  后台进程自己不算活动，要跑超过阈值的长活先调大阈值。

真实的 `cell_activity` 行（验收时原样；sandbox 刚被叫醒，bob 还睡着）：

```json
{"cell":"sandbox","last_activity_at":"2026-12-26T22:30:16.417673+00:00","state":"running","updated_at":"2026-12-26T22:30:16.417673+00:00"}
{"cell":"peer-bob","last_activity_at":"2026-12-26T22:13:50.556061+00:00","state":"sleeping","updated_at":"2026-12-26T22:29:46.741626+00:00"}
```

## 二、编排层（K8s 上部署）

| 组件 | 职责 | 本项目对应 |
|---|---|---|
| 主 agent（编排本体） | 对话循环、上下文、工具调度、Human Loop 的 interrupt/resume | LangGraph 后端 ×4 副本 + Caddy LB（:2024） |
| 控制面 | 连接元数据与生命周期（邀请、双方确认、代次、结束）、签发 5 分钟准入票据、隔离/恢复 | `controlplane/server.py`（:19090） |
| 编排账本逻辑 | 长任务步进与幂等：VM 不在就等、回来先验远端再续 | 教学版 orchestrator；正文版 = 主 agent + PG checkpoint |

### 2.1 在 K8s 里长什么样

```text
Namespace: muse-orchestration
├─ Deployment/agent（主 agent）        replicas: HPA 自动伸缩（见 2.2）
│    └─ Pod × N：无状态，状态全在 PG，任何 Pod 接任何 thread
├─ Deployment/control-plane           replicas: 3（高可用最小集）
│    └─ Pod × 3：注册表读写、签票、隔离标记（数据在 PG 里）
├─ Ingress / Service（LB）            把请求轮询打到 agent 的 Pod 们
└─ （旁路）前端站点、语音管道 worker  各自独立 Deployment
```

一个主 agent Pod 里装什么：Agent Server 运行时 + graph 定义 +
工具集；启动时只做一件事——连上 PG 的 checkpointer。它自己
**不存任何对话**，thread 的全部状态按 thread_id 在 PG 里。
本项目实测形态：4 个 `langgraph dev` 进程（:2124–2127）+ Caddy
轮询，就是这张图的单机版。

### 2.2 「160 个 Pod」对不对——副本数的算式

对，量级就是这么来的。编排层副本数不由用户数决定，由
**并发活跃对话数**决定（推演示例，非原图数字）：

```text
主 agent Pod 数 ≈ 晚高峰并发活跃对话 ÷ 单 Pod 可扛的并发
              ≈ 8000 条 ÷ 50 条/Pod ≈ 160 个 Pod
```

K8s 里这就是一个开着 HPA 的 Deployment：白天低谷缩到几十个，
晚高峰涨到一两百个，平台不用改任何配置。控制面 3 个雷打不动，
再加上 LB、前端、语音 worker 这些旁路 Deployment，整个编排
层几百个 Pod 是常态——但注意：**用户数涨到一百万，涨的是
第一层的 VM 数量（一人一台），不是这一层的 Pod 数**；Pod 数
只跟「此刻有多少人在同时说话」走。这是两层伸缩逻辑的根本
区别，也是为什么编排层必须无状态。

## 三、这两者之外：独立服务（相当于第三方服务）

这一层每一样都按「外部服务」的方式存在：有自己的端点、
协议、可用性承诺；前两层只是它的客户端。它挂了，前两层
降级或等待，但数据不丢。

| 服务 | 装什么 | 端点 / 协议 | 本项目对应 |
|---|---|---|---|
| 托管 PG（状态库） | checkpoint 四表 + 系统状态四表 | 连接池 :5432（Supavisor） | Supabase 免费档；本地 PG 只是离线播种夹具，默认不启动 |
| 家目录（文件服务） | 用户文件，一用户一导出根 | NFSv4 挂载 + HTTP 只读/暂存写 API | hatch-fileserver（Ganesha + homeapi :18083）；市场形态 = EFS |
| authd（凭据服务） | 每连接秘密、网站登录凭据 | 使用面（内网）/ 写入面（仅宿主机回环）两面分离 | hatch-authd（:8001 / 回环 :18081） |
| 对象存储（快照层） | 家目录快照、备份、大文件 | S3 兼容 API | 本地归档卷代位；市场形态 = R2 / S3 |
| 模型推理（平台服务） | 大模型本体 | OpenAI 兼容 API :3425 | magpie 网关 |

逐个说清「第三方服务」的含义：

- **PG 之于编排层，就像 RDS 之于任何 web 应用**：编排层只拿
  一条连接串，checkpoint 的表结构由 saver 自己管；PG 挂了，
  编排层全体等待，恢复后凭 thread_id 原样续。
- **家目录之于 VM，就像 EFS 之于 EC2**：VM 开机挂载、用完
  不带走；同一份家目录明天可以挂给重建的新 VM。服务自带
  关联台账（哪个导出根属于哪个用户），就像 EFS 的 access
  point。
- **authd 之于 VM，就像 Secrets Manager 之于服务**：调用方
  拿令牌「用」凭据，永远读不到明文；吊销在服务端生效，
  不需要进 VM 改任何东西。
- **推理之于所有人，就像调用外部大模型 API**：主 agent、
  电话快脑都只是客户端，模型权重不住在任何一层里。

## 总图

```text
        ┌──────────────────── 编排层（K8s) ────────────────────┐
        │  agent Pod × ~160（HPA)   control-plane × 3   LB     │
        └───────┬──────────────────────────────┬───────────────┘
       对话/工具 │                              │ 元数据/签票
        ┌───────┴──────────── 用户 VM ──────────┴───────────────┐
        │ runtime cell · peer cells · sandbox · sentinel · edge │
        └───────┬───────────────┬──────────────────┬───────────┘
          checkpoint/策略        │ NFS 挂载           │ 兑令牌
        ┌───────┴───────┐ ┌─────┴────────┐ ┌────────┴─────────┐
        │ 托管 PG        │ │ 家目录服务    │ │ authd 凭据服务    │  ← 两者之外
        │ (Supabase)     │ │ (NFS / EFS)  │ │ (Secrets 类）     │
        └───────────────┘ └──────────────┘ └──────────────────┘
                     推理 API（magpie）→ 三层共同的外部依赖
```

一句话：VM 里是**执行**，编排层是**调度**，两者之外是
**状态与凭据**。任何一整层消失，另外两层都能把它重建或绕开。

## 附：真实 JSON 实例

`docker compose ps --format json` 里 edge 的一行（2026-12-25
夜原样）——「VM 的唯一对外口」在部署数据里就是长这样，
PublishedPort 18088 是当晚从 18080 换过来的（见正文事件记录）：

```json
{"Service": "edge", "Image": "hatchos/edge:1.0", "State": "running",
 "Publishers": [{"URL": "0.0.0.0", "TargetPort": 8006, "PublishedPort": 18088, "Protocol": "tcp"},
                {"URL": "::", "TargetPort": 8006, "PublishedPort": 18088, "Protocol": "tcp"}]}
```

对照 egress-gate 的一行——它没有任何 Publishers，这就是
「只有经网关才能出网」在部署层的样子：

```json
{"Service": "egress-gate", "Image": "hatchos/egressgate:1.0", "State": "running", "Publishers": []}
```
