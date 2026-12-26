# 架构全图（按部署位置组织）

> 组织原则：不按功能罗列，而是按**东西到底住在哪**分三层——
> VM 里面、编排层（K8s 上）、这两者之外。每一项给出原图位置、
> 职责一句话、本项目对应物。先有这张位置图，再看任何细节文档
> 都不会迷路。

## 一、VM 里面：每用户一台 VM，内部按信任切 cell

VM 是「用户的地盘」：有状态、单用户、坏了可以整台重建——因为
要紧的状态都不住在这里（见第三层）。

| 组件 | 职责 | 本项目对应 |
|---|---|---|
| Runtime cell（可信） | 主 agent 的本地执行端：hatch 守护进程、审查员（reviewer）、outbox/mailbox | `hatch-runtime` 容器（/home 是 NFS 挂入的） |
| Peer cell（低信任，每对话一个） | 装单个对话的对端 agent：只读根、自己的命名空间与配额、无路可达 authd | `hatch-peer-bob`、`hatch-peer-alice` 容器，各自独立网络区 |
| Sandbox 执行 cell（低信任） | 跑 agent 写的任意代码：只读根、无凭据、出网过白名单门 | `hatch-sandbox` 容器，与 runtime cell 平级 |
| Edge（VM 的门户） | VM 唯一的对外通道：Peer Transport 的端点（加密握手、转录证明）、主 agent 通道的入口 | `hatch-edge` 容器（宿主机端口 18088，唯一海关） |
| Sentinel（执法点） | 按对话作用域执法：调用方动作白名单、敏感提议扣下走审批、哈希绑定批文 | `hatch-sentinel` 容器；策略读第三层的托管 PG |
| loginagent（凭据使用端） | 登录时向 authd 兑一次性令牌代填，明文不出 authd | `hatch-loginagent` 容器；它只是使用端，凭据本体在第三层 |

要点：cell 之间平级，谁也不在谁里面；peer 与 sandbox 够不着
authd，唯一出路是经 Sentinel / Edge。这一层全部可以丢弃重建。

## 二、编排层：K8s 上部署，无状态、多副本

编排层是「平台的大脑」：不持有用户状态，任何副本接手任何
thread，副本数随负载伸缩。本项目里它跑在 Mac 宿主机上
（4 副本 + 负载均衡），形态与 K8s 的 Deployment 完全同构，
差的只是部署机器。

| 组件 | 职责 | 本项目对应 |
|---|---|---|
| 主 agent（编排本体） | 对话循环、上下文、工具调度、Human Loop 的 interrupt/resume | LangGraph 后端 ×4 副本（:2124–2127）+ Caddy LB（:2024） |
| 控制面 | 只管连接元数据：注册、签发 5 分钟准入票据、隔离/恢复；只能拒绝、不能放行内容 | `controlplane/server.py`（:19090），注册表只有元数据 |
| 编排账本逻辑 | 长任务的步进与幂等：VM 不在就等待、回来先验远端再续跑 | 教学版 `agent/orchestrator.py`；正文版即主 agent + 第三层的 checkpoint |

要点：这一层关掉任何一个副本，对话从别的副本凭 thread_id
在 PG 里取 checkpoint 续上——已实测（杀副本后同 thread 照答）。

## 三、这两者之外：独立服务，谁都不许把状态藏在自己肚子里

这一层是「身家性命」：VM 炸了、编排层全灭，数据还得在。
全部是独立/托管服务，按接口被前两层调用。

| 服务 | 装什么 | 本项目对应 |
|---|---|---|
| 托管 PG（状态库） | 主 agent 的 checkpoint 四表 + 系统状态四表（connections / grants / rules / messages） | Supabase（免费档，连接池地址）；本地 hatch-postgres 是镜像 |
| 家目录（文件服务） | 用户文件：NFS 导出，一用户一导出根、服务端记关联台账 | `hatch-fileserver`（Ganesha NFSv4 + 只读 API + 写暂存）；市场形态是 EFS 这类托管 NFS |
| authd（凭据服务） | 每连接秘密、网站登录凭据：只用不读，写/用两面分离，吊销即刻生效 | `hatch-authd`（使用面在 VM 内网、写入面只在宿主机回环） |
| 对象存储（快照层） | 家目录快照、备份、大文件：不需要 POSIX 语义的东西才放这 | 本地归档卷代位；市场形态是 R2 / S3 |
| 模型推理（平台服务） | 大模型本体：原图里 inference 就画在 cell 之外 | magpie 网关（:3425），主 agent 与快脑都经它调用 |

要点：三块持久物——状态（PG）、文件（家目录服务）、凭据
（authd）——全部独立于 VM 与编排层。这正是「VM 只是执行端」
的物质基础：VM 里没有任何一份唯一状态。

## 一句话总览

VM 里面是**执行**（cell 们），编排层是**调度**（无状态副本阵），
两者之外是**状态**（PG / 家目录 / authd 三个独立服务）。
任何一层整层消失，另外两层都能把它重建或绕开——恢复流程见
`docs/human-loop-and-recovery.md` 第三节。
