# 一键上 VPS：部署机制与消费方式

> **2026-12-31 改**：VPS 和 Mac 上同一套存储：文件服务装在容器里（`fileserver`），你的文件和沙箱的 `~` 都在 R2，用自己的目录（`HOME_ROOT`、`HATCHOS_HOME_DISK`，见 `deploy/vps/secrets.env.example`），所以 R2 的几项现在必填。`HOME_BACKEND`、活盘、NFS、内核模块 `nbd` / `nfsv4` 都不需要了，下文讲它们的地方是旧的。**这一版只检查过配置能解析，没有彩排过。**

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
| hostsvc（hatch-hostsvc） | services/hostsvc | 无 | `HOSTSVC_LLM_BASE_URL`、`HOSTSVC_LLM_API_KEY`（审查同伴消息的小模型；不配就每条都先问主人） | 随栈走 |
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

## 二、部署

### 准备（一次）

1. 一台 Ubuntu 或 Debian 的 VPS，建议 2 核、4 GB 内存、30 GB 盘起。只需开放 SSH。
2. 能免密码登录：用密钥，用户是 root 或有免密 sudo。端口和私钥写进 `~/.ssh/config`，目标就填那个别名。
3. 第一次先手动 `ssh <目标>` 一次，确认主机指纹（脚本不替你接受陌生指纹）。

### 一条命令

```sh
deploy/vps/hatch-vps.sh deploy <ssh 目标>
```

依次做：装 Docker 与内核模块 → 同步栈定义 → 注入密钥 → 按依赖顺序拉起 → 15 项体检 → 列出端点。
任何一步失败都非零退出。只体检用 `check`。

- **同步的是 git 里已提交的内容**（`git archive HEAD`）。未提交的改动不会上去，会提示；未跟踪的文件（含密钥）不可能混进去。
- **密钥**在 `~/.hatch-vps/<名字>/secrets.env`（仓库外，0600）。首次部署自动生成口令；要接 Supabase 或 R2 就编辑它再跑一次。
  字段见 `deploy/vps/secrets.env.example`。到了 VPS 上是 `/opt/hatch-os-lab/.env`（0600）。
- **重复执行**：没有变化的容器不动。fork 沙箱不归 compose 管，也不受影响。休眠中的 cell 会被一并叫醒。
- 自带库的 `POSTGRES_PASSWORD` 只在首次建库时生效，之后改它不会改库里的密码。

### 两个可选项

| 选项 | 默认 | 另一种 |
|---|---|---|
| 系统状态库 | 留空 `LAB_PG_DSN`：VPS 自带 postgres | 填 Supabase 串 |
| 家目录 | `HOME_BACKEND=local`：VPS 本地卷 | `livedisk`：R2 活盘，首次用某个卷加 `--livedisk-create` |

默认组合是一套独立的新栈，数据从零开始，和本机那套互不相干。
**默认组合没有离机备份**：家目录、数据库、安全盒都只在 VPS 的盘上。

**不要让两套同时在跑的栈共用一个库或一个活盘卷。** 共用库会互相停对方的 cell、抢 fork 名额；
共用卷会在租约过期（90 秒）后互相挤掉。所以卷名 `home-prod` 默认被拒绝。
要把现在这套真正搬过去：先停本机编排层和本机栈，填同一个 Supabase 串和 `home-prod`，加 `--takeover` 部署。
这条迁移路径没有演练过；安全盒条目和沙箱卷也不会跟着过去。

## 三、让 Runtime 消费 VPS 上那套

```sh
deploy/vps/hatch-vps.sh consume <目标> on     # 起隧道，改 agent-backend/.env 和 agent-chat-ui/.env.local
agent-backend/cluster/run-cluster.sh stop && agent-backend/cluster/run-cluster.sh
```

切回本机：`consume <目标> off`，再重启一次编排层。前端开发服务器也要重启。

- `on` 只在两个 env 文件末尾加一段带标记的内容，同名变量后写的生效；`off` 删掉那一段。
- 用的是既有的 `VM_BACKEND` 缝：`VM_BACKEND=vps` 选中 `VpsProvider`，它继承 `LocalProvider`，
  机器动作是同一份代码，只有 docker 指向和 compose 定义换成 VPS 的。`graph.py` 没有改动。
- 端点仍是原来那些变量（`EDGE_URL`、`HOME_API_URL`、`LOGINAGENT_URL`、`DATABASE_URL`、`DOCKER_HOST`）。
- **缺一项就拒绝启动**，不回落到本机默认值，否则停机和建 fork 会落到生产栈上。
- 切过去后 `DATABASE_URL` 也换了，所以自带库模式下看到的是空的对话列表；切回来原对话都在。

```
Mac：编排层 / 前端 ──SSH 隧道──▶ VPS 回环端口（edge、authd、loginagent、fileserver、postgres）+ docker.sock
```

隧道断了不会自动重连，断开期间工具调用会报错；`tunnel <目标> up` 可随时重新拉起。长期使用应交给 launchd 或 autossh，目前没做。

## 四、哪些验过，哪些要等真 VPS

### 彩排里验过（2026-12-27，本机 Ubuntu 24.04 arm64 虚拟机，不预装 Docker）

从零部署、重复部署、带 fork 重复部署、整机重启、cell 停机与唤醒、检查点与恢复、B1、fork 全生命周期、
fileserver 更换后数据仍在、两种家目录后端。证据见 `tools/evidence/vps-deploy-20261227/REPORT.md`。

### 只在彩排里成立

- 活盘模式连的是同机的 S3 替身（MinIO），不是真 R2。
- 隧道走的是本机回环，没有公网延迟和抖动。

### 必须等真 VPS

- **公网与防火墙**：彩排只证明了服务口全绑在 127.0.0.1、对外只有 22。云厂商安全组、公网扫描、SSH 加固都没验。
- **TLS**：没有做，也没有任何公网 HTTP 入口；流量全在 SSH 里。将来要直接对外，得另加带证书的反向代理。
- **x86_64**：彩排机是 arm64。镜像在 VPS 上现场构建，预计可行，未验。
- **云厂商内核**：精简内核可能没有 `nbd` 或 `nfsv4`，脚本会试装，不行就明确报错退出。
- **Debian**、真 Supabase、真 R2、Mac 睡眠或换网络后的隧道、长时间运行。

已知现象：fileserver 重启后，家目录的写入可能停顿约 90 秒（与 NFS 服务的宽限期相符），之后自行恢复。

## 五、重做彩排

```sh
export LIMA_HOME=~/.hatch-vps-rehearsal/lima
limactl start --tty=false --name=fakevps deploy/vps/rehearsal-vm.yaml
deploy/vps/hatch-vps.sh deploy lima-fakevps --name rehearsal --ssh-config $LIMA_HOME/fakevps/ssh.config
```

彩排编排层要用单独的检出目录和端口，并设 `SUBAGENT_BASE_URL` 指向自己，否则子对话会派到生产的 :2024。
