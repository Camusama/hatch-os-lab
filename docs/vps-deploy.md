# 一键上 VPS：部署机制与消费方式

状态（2026-12-27）：用户还没有 VPS。这里交付的是机制和本地彩排，没有真部署。

## 一、盘点：今天这套由什么组成

处置三类：**随栈走**（部署脚本带到 VPS 上）、**外部依赖**（本来就不在机器上，VPS 只是连过去）、
**部署时注入**（密钥与配置，只从本机未跟踪的文件读）。编排层留在 Mac，另列一类。

### 1. 容器

| 服务（容器） | 镜像来源 | 端口（今天，宿主机） | 数据卷 | 处置 |
|---|---|---|---|---|
| edge（hatch-edge） | services/edge | 18088→8006，今天绑 0.0.0.0 | 无 | 随栈走；VPS 上改绑回环 |
| authd（hatch-authd） | services/authd | 127.0.0.1:18081→8007（写入面） | authd_secrets | 随栈走 |
| loginagent（hatch-loginagent） | services/loginagent | 127.0.0.1:18082→8008 | 无 | 随栈走 |
| fileserver（hatch-fileserver） | livedisk/v1 → livedisk/v1/fileserver → services/fileserver/Dockerfile.livedisk，三层依次构建 | 127.0.0.1:18083→8499；NFS 只在内网 | home_checkpoints、home_staged；家目录本体在 R2 活盘 `home-prod` | 随栈走；特权容器，要宿主机内核的 `nbd` 模块 |
| runtime-cell（hatch-runtime） | services/runtime | 无 | 无（/home 经 NFS 挂自 fileserver） | 随栈走；要内核的 `nfsv4` 模块 |
| sentinel（hatch-sentinel） | services/sentinel | 无 | state_data | 随栈走 |
| hostsvc（hatch-hostsvc） | services/hostsvc | 无 | 无 | 随栈走 |
| peer-bob / peer-alice | services/peer | 无 | bob_share、bob_mail / alice_share、alice_mail | 随栈走 |
| sandbox（hatch-sandbox） | services/sandbox | 无 | sandbox_ws、sandbox_skills、checkpoints_data | 随栈走 |
| egress-gate（hatch-egress） | services/egressgate | 无 | 无 | 随栈走 |
| postgres（hatch-postgres） | services/postgres | 无 | pg_data | 随栈走，仅自带库模式启用（compose 的 offline-seed profile） |
| hatch-sandbox-`<id>` | 同 sandbox | 无 | fork-`<id>`-ws / -skills | 不部署；fork 时由编排层动态创建 |
| dockge-hatch | louislam/dockge:1 | 5002 | 自己的目录 | 不部署；本机运维网页，不是栈的一部分 |

compose 里还声明了 `home_data`（旧数据存档，没有服务挂它）和 `home_net`（活盘之前的家目录卷，
VPS 的 `HOME_BACKEND=local` 模式会重新用它）。

### 2. 网络

`trusted`、`hostzone`、`wan` 普通网桥；`peerzone`、`peerzone2`、`sandboxzone` 是 internal（无直接出网）。
全部由 compose 定义，随栈走。

### 3. 外部依赖

| 依赖 | 谁在用 | VPS 上怎么办 |
|---|---|---|
| Supabase（托管 Postgres） | sentinel、authd 读策略与连接；编排层读写检查点、forks、cell_activity 等 | 填 `LAB_PG_DSN` 就连它；留空则在 VPS 上起自带 postgres |
| Cloudflare R2 | fileserver 的活盘（`vol/<卷>/`）与 tar 快照（`snapshots/`） | `HOME_BACKEND=livedisk` 时要；`local` 时不用 |
| 镜像与包源：Docker Hub、Debian、Alpine、PyPI、Go 模块、download.docker.com | 构建期 | VPS 要能出网 |
| 沙箱出网白名单（wttr.in、huggingface.co、pypi.org 等） | egress-gate | VPS 要能出网 |

### 4. 部署时注入

| 变量 | 给谁 | 来源 |
|---|---|---|
| MAIN_AGENT_TOKEN | edge；编排层要拿同一个值 | 首次部署自动生成 |
| HOME_API_TOKEN | fileserver、sentinel；编排层要拿同一个值 | 首次部署自动生成 |
| LOGIN_AGENT_TOKEN、VAULT_ADMIN_TOKEN | authd、loginagent | 首次部署自动生成（今天的 compose 里是写死的教学值，上 VPS 不沿用） |
| POSTGRES_PASSWORD | 自带 postgres | 首次部署自动生成（同上） |
| LAB_PG_DSN | sentinel、authd | 用户填；留空 = 自带库 |
| R2_ENDPOINT、R2_BUCKET、R2_ACCESS_KEY_ID、R2_SECRET_ACCESS_KEY | fileserver | 用户填；仅 livedisk 模式 |

authd 的主密钥（卷 `authd_secrets` 里的 `kek`）不注入：新栈首次启动自己生成。
所以**安全盒里已存的条目不会自动出现在 VPS 上**，要重新录入。

### 5. 留在 Mac 的部分

按现有架构，编排层在「VM」之外，不随栈部署：

| 部件 | 端口 | 说明 |
|---|---|---|
| LangGraph 副本 ×4 + Caddy | 2124–2127、2024 | 这就是要去消费 VPS 的 Runtime |
| 前端 agent-chat-ui | 3080 | 服务端路由直连 edge 与 authd 写入面 |
| 模型网关 magpie | 3425 | 只在 Mac 上，编排层靠它调模型。这是编排层暂时不能整体搬走的主要原因 |
| controlplane、voice | — | 本机工具，不在部署范围 |
