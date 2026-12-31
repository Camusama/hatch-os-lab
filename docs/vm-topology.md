# hatch 专用 Colima VM：拓扑与运维约定（2026-12-27 起）

## 规格
| 项 | 值 |
|---|---|
| COLIMA_HOME | `~/.colima-hatch`（profile `default`） |
| docker.sock | `~/.colima-hatch/default/docker.sock` |
| 规格 | 2 核 / 4 GiB / 30 GB（宿主机 16 GB；VM-A 的 2 GiB 曾把 sandbox/peer/runtime 压出 137） |
| 类型 | vz + virtiofs + ssh 端口转发；`autoActivate: false`、`sshConfig: false`（不改 docker context、不写 ~/.ssh） |
| 开机准备 | provision 里 `modprobe nbd`（fileserver 的 R2 活盘需要 NBD） |
| 配置文件 | `~/.colima-hatch/default/colima.yaml` |

`~/.colima-hatch` 里还有一台 profile `fs`（存储 VM），2026-12-30 起停用，等主人同意再删。

## 三台 VM 的分工
| VM | COLIMA_HOME | 承载 |
|---|---|---|
| **hatch（新）** | `~/.colima-hatch` | **hatch-os-lab 全部服务，独占** |
| VM-A | `~/.colima` | **已退役（2026-12-27 colima stop）**：homelab 影子容器已清，仅剩已停的 hatch 容器；磁盘保留，待用户决定是否删 |
| VM-B | `/Volumes/Homelab/colima` | homelab 全套；hatch 容器已停（保留，可回滚） |

## 宿主机端口归属
| 端口 | 绑定 | 容器（新 VM） |
|---|---|---|
| 18088 | 127.0.0.1 | 平台层 → 17088 → hatch-edge:8006（命令入口） |
| 5002 | 127.0.0.1 | 平台层 → 17002 → dockge-hatch:5001（只看状态和启停，见 `deploy/dockge/README.md`） |
| 18083、18084、18085、18086 | 127.0.0.1 | Mac 上的文件服务进程，直接读写 R2，不进 VM（见 `docs/storage-layer.md`） |
| 18082 | 127.0.0.1 | 平台层 → 17082 → hatch-loginagent:8008 |
| 18081 | 127.0.0.1 | 平台层 → 17081 → hatch-authd:8007 |
| 19188、19181 | 127.0.0.1 | 平台层的观察口：edge、authd。只看，不叫醒 VM |

### 平台层（2026-12-29 启用）
整台 VM 会睡：闲够了自己停，有连接进 180xx 就叫醒。它跑在宿主机上，由 launchd 的 `com.marcus.hatch-platform` 看着。在浏览器里打开 5002 也会叫醒它。见 `docs/platform-layer.md`。

**停启 hatch 这台走平台层**（面板按钮，或 `curl -X POST --unix-socket ~/.hatch-platform/control.sock 'http://p/sleep?idle_s=0'`、`…/wake`）。直接 `colima stop` 会跳过「等改动传到 R2」这一步。

`COLIMA_HOME` 指向的目录必须已经存在：不存在时 colima 不报错，会改用 `~/.colima` 另起一台空 VM（2026-12-29 演练时撞上）。

## 约定：所有 hatch 命令必须显式指向 ~/.colima-hatch
裸 `docker` / `colima` 命令作用于「当前 docker context / 默认 COLIMA_HOME」，默认 docker context 现为 `homelab`（指向 VM-B），裸 `colima start` 会拉起 VM-A——这就是 2026-12-26/27 撕裂事故的根源。因此：

```sh
export DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock   # docker / docker compose
COLIMA_HOME=$HOME/.colima-hatch colima status                        # colima 自身
```

- 不要把 `~/.colima-hatch` 的 context 设成全局默认，也不要 `docker context use`（会影响 homelab 脚本）。
- 不要对 hatch 栈在 VM-A / VM-B 上执行 `up` / `start`（两边的 hatch 容器仅作回滚备份）。
- **后端落点约定（2026-12-27 已落实）**：`agent-backend/src/agent/compute/vmprovider.py` 的所有 docker / docker compose 子进程经唯一配置点 `_docker_env()` 显式带 `DOCKER_HOST`（读环境变量，无则默认 `unix://~/.colima-hatch/default/docker.sock`）；启动路径 `agent-backend/cluster/run-cluster.sh` 与 `agent-backend/.env`（gitignored，本机）同样导出该值，双保险。证据见 `tools/evidence/vmprovider-pin-20261227/REPORT.md`。
- **前端与脚本落点约定（2026-12-28 已落实）**：`agent-chat-ui/src/app/api/system/route.ts` 的 docker 子进程一律带 `DOCKER_ENV`，根目录的 demo / drill 脚本和 `tools/` 下的演练工具在开头导出 `DOCKER_HOST`，默认值同上。`livedisk/` 下的脚本仍是裸调用，手动跑之前必须先导出 `DOCKER_HOST`（用到 `colima ssh` 的还要导出 `COLIMA_HOME`）。证据见 `tools/evidence/battery-v5-20261228/REPORT.md` 第八节。

## 回滚
停新 VM 里的 hatch 容器（`docker stop`，别删），再在 VM-A / VM-B 按 `tools/evidence/vm-consolidation-20261227/running-before-{A,B}.txt` 的清单 `docker start`。fileserver 的 R2 活盘租约 90 秒内不能双挂：先停一边，等租约过期再起另一边。

## 迁入的数据（来源）
VM-A：home_checkpoints、home_staged、checkpoints_data、state_data；VM-B：authd_secrets、sandbox_skills、sandbox_ws、alice_mail。postgres 为空库（后端用 Supabase）。详见 `tools/evidence/vm-consolidation-20261227/REPORT.md`。

## 镜像约定：homelab 一律指向 VM-B（2026-12-27）
- 默认 docker context = `homelab` → `/Volumes/Homelab/colima/default/docker.sock`（独立命名，不再用会被任一 colima 实例覆盖/删除的共享名 `colima`）。
- `~/homelab-start.sh`、`~/homelab-backup.sh` 同时导出 `COLIMA_HOME=/Volumes/Homelab/colima` 与 `DOCKER_HOST=unix:///Volumes/Homelab/colima/default/docker.sock`，04:30 备份只作用于 VM-B。
- 与上文互为镜像：hatch 的一切 docker/colima 操作显式指向 `~/.colima-hatch`；homelab 的一切操作显式指向 `/Volumes/Homelab/colima`。两边都不依赖「当前 context」。
