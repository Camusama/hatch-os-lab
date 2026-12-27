# 双 Colima VM 与 hatch-edge 只读诊断（2026-12-27 13:30 PST）

全程只读，未启停/改动任何容器、VM、文件，未读 kuma.db。文中时间：除注明 UTC 外为太平洋时间（PST）。
下文 **VM-A** = `~/.colima`（2 核/2GiB），**VM-B** = `/Volumes/Homelab/colima`（4 核/3GiB）。两台 profile 都叫 `default`，`colima list` 只显示当前 COLIMA_HOME 那一台。

## 先说两个与派单前提不一致的点
1. **「今天 13:13 启动」不准确**：VM-A 的进程启动于 **昨天 12-26（周六）13:13:42**，已连续跑约 24 小时。13:13 是昨天，不是今天。
2. **hatch-edge 不属于 homelab 栈**：`/Volumes/Homelab/stack/docker-compose.yml` 只有 8 个服务（caddy、wg-easy、homeassistant、uptime-kuma、prometheus、node-exporter、cadvisor、grafana），没有 edge。edge 在 `~/hatch-os-lab/docker-compose.yml`（project `hatch-os-lab`）。所以「旧 hatch-edge 能否从 homelab 自己的 compose 恢复」的答案是：homelab 里根本没有它，要从 hatch-os-lab 恢复。

## 1. 两台 VM 现状
| | VM-A `~/.colima` | VM-B `/Volumes/Homelab/colima` |
|---|---|---|
| hostagent 启动 | 12-26 13:13:42 | 12-27 04:30:37 |
| docker.sock | `~/.colima/default/docker.sock` | `/Volumes/Homelab/colima/default/docker.sock` |
| 当前 docker context | — | `colima` 指向 VM-B（所以默认 `docker` 命令打到 VM-B） |

**VM-A 容器（docker ps -a）**
- hatch-os-lab 项目：
  - Up：fileserver（镜像 `fileserver-livedisk-r2`，127.0.0.1:18083）、sentinel、**edge（18088）**、runtime、egress、hostsvc、authd（127.0.0.1:18081）、loginagent（127.0.0.1:18082）。
  - Exited：sandbox（137，约 12 小时前）、peer-alice、peer-bob（137，约 15 小时前）、postgres（Exited 0）。
- homelab 项目：
  - Up：wg-easy、cadvisor。
  - Exited(1)：uptime-kuma（约 9 小时前）。
  - 仅 Created、从未运行：caddy、grafana、homeassistant、prometheus、node-exporter。

**VM-B 容器**
- hatch-os-lab 项目：
  - Up：**edge（刚重建，18088，运行 24 分钟）**、peer-alice、peer-bob、authd、sentinel、sandbox、egress、hostsvc、loginagent、postgres（hatch-postgres:16，healthy）。
  - 其他：fileserver 为 Created（镜像是 `fileserver:1.0` 非 livedisk 变体），runtime 为 Exited 137（42 小时前），另有一个残留的 `093c9760051d_hatch-runtime`（Created）。
- homelab 项目：全部 Up——uptime-kuma、cadvisor、prometheus、wg-easy、caddy、node-exporter、grafana、homeassistant。

## 2. 端口归属（lsof，宿主机）
| 端口 | 监听进程 | 实际归属 |
|---|---|---|
| 18088 | ssh PID 72160（`*:18088`） | **VM-A** 的 edge |
| 18083 | ssh PID 72160（127.0.0.1） | VM-A 的 fileserver |
| 18082 | ssh PID 64342（127.0.0.1） | VM-B 的 loginagent |
| 18081 | ssh PID 64342（127.0.0.1） | VM-B 的 authd |
| 18080 | 无人监听 | 没人（旧 edge 的老端口，已改 18088） |
| 3009 | ssh PID 64342 | VM-B 的 uptime-kuma |

**要点**：同一套 hatch 服务被拆开。18088/18083 指向 VM-A，18082/18081 指向 VM-B。VM-B 的 hostagent 在 13:05:32 已声明转发 18088，但宿主机端口已被 VM-A 的 ssh 占着，所以**宿主机 :18088 实际仍通到 VM-A 的 edge，不是 VM-B 刚重建的那个**。

## 3. VM-A 的启动线索
- 进程：limactl usernet PID 72144、hostagent PID 72146、ssh mux PID 72160。启动时间 12-26 13:13:42～13:13:48。三者的父进程都是 PID 1（launchd），说明是由已退出的壳/脚本拉起后脱离。**看不出具体是谁启动的**。
- LaunchAgent `com.marcus.homelab`（RunAtLoad，跑 `~/homelab-start.sh`）：`runs = 1`、`last exit code = 1`，其日志 `homelab-autostart.log` 最后改于 12-23 19:32，内容停在旧的 adguard/immich 容器名冲突。**它不是 12-26 13:13 那次启动的来源**。我没打开 homelab-start.sh 内容（属用户文件）。
- `com.marcus.homelab-backup`（每日 04:30）：对应 VM-B 的 04:30:37 启动，以及 VM-A 与 VM-B 里 uptime-kuma/wg-easy 在 12:30 UTC（=04:30 PST）同时被停。
- brew services 中 colima 为 none，没有 brew 托管的自启。`~/.zshrc` 等没有设置 COLIMA_HOME/DOCKER_HOST。
- VM-A 的磁盘创建于 12-24 22:29，是更早有人用默认 COLIMA_HOME 起过它。12-26 13:13 那次是手动或某 agent 执行了不带 COLIMA_HOME 的 `colima start`，**系统状态里没有更多证据**，需要用户回忆当时在做什么。
- docker context 在 12-27 04:30:54 被改成指向 VM-B。

## 4. 旧 hatch-edge 原来干什么、能否恢复
- 定义（hatch-os-lab/docker-compose.yml:157）：build `./services/edge`，镜像 `hatchos/edge:1.0`，container_name `hatch-edge`，restart unless-stopped，环境变量 `EDGE_TRANSPORT=1`，网络 trusted、peerzone、peerzone2，端口 **18088:8006**（注释：唯一对外端口，对应原图的「唯一海关」）。override 文件另注入 `MAIN_AGENT_TOKEN`（值取自 .env，48 位，这里不写值）。
- 角色：Edge + Peer Transport。peer-alice、peer-bob 出网只能经它；sentinel 与它之间有八个动作（环境检查点/回滚等）。
- 依赖它的：后端 `EDGE_URL`、sentinel、peer-alice/peer-bob，均在 peerzone/peerzone2 网络里。
- 端口历史：commit 17f70ca 把 18080 改成 18088，原因是「Colima 转发失效」。VM-B 的转发日志显示它在 04:30 时发布的还是 **18080**，所以 VM-B 里的 edge 是 13:05 之前的旧版，13:05:21 被重建成 18088。
- **结论：能恢复，且不缺配置**。compose、override、`services/edge` 源码、镜像 `hatchos/edge:1.0` 都在，MAIN_AGENT_TOKEN 在 `.env` 里有。仅需注意：VM-A 与 VM-B 里 `hatchos/edge:1.0` 的镜像 ID 不同（8744d7ea… vs 03fc8558…）。VM-B 里 13:05 的重建很可能用了新构建，旧容器本体已被替换，无法找回，只能按 compose 再起。

## 5. homelab 受影响面（只做 GET 状态码）
| 探测 | 结果 |
|---|---|
| uptime-kuma `:3009` | 302（登录跳转）。VM-B 里 Up，healthy |
| homeassistant `:8123` | 200 |
| grafana `:3002` | 302；`/api/health` 200 |
| prometheus `:9090/-/healthy` | 200 |

- 这些服务现在全部由 **VM-B** 提供，homelab 本身目前可用。
- **风险**：两台 VM 都用 virtiofs 挂载 `~`，而 homelab 项目在两台里都定义了容器，绑定的是同一个目录（`/Volumes/Homelab/data/uptime-kuma`、`homeassistant`、`wg-easy`）。VM-A 的 uptime-kuma 在 12-26 21:13 UTC 启动时日志是 `SETUP-DATABASE … Waiting for user action`，然后 12-27 12:30 UTC 以 exit 1 退出。若 VM-A 的 homelab 容器被启动，会与 VM-B 争用同一份数据。我没读 kuma.db，**不能确认数据是否受损**。
- VM-B 的 uptime-kuma 日志每 30 秒有一条 `invalid API Key`：有外部客户端在用错误的 key 轮询 kuma，可能是某个监控/agent，与本事件无直接关系。

## 6. 被重建的新 hatch-edge
- 在 **VM-B**，创建/启动于 12-27 13:05:21～13:05:32，运行 24 分钟。
- 发布 `0.0.0.0:18088->8006`，用的是 `~/hatch-os-lab/docker-compose.yml` + `docker-compose.override.yml`（project `hatch-os-lab`）。网络 peerzone、peerzone2、trusted。
- 但宿主机 :18088 被 VM-A 的 ssh 抢先占用，所以**这个新 edge 在宿主机上够不到**。
- VM-A 的 edge（12-27 06:05 启动）仍是宿主机 :18088 实际背后的那个。

## 7. 复刻项目后端现状
- `agent-backend/.env`：`EDGE_URL=http://localhost:18088`，`HOME_API_URL=http://localhost:18083`，`LOGINAGENT_URL=http://localhost:18082`。
- 实测 :18088：`/` 返回 404，`/health` 返回 **200**，即宿主机 18088 有响应，来自 VM-A 的 edge。
- 因此 EDGE_URL(18088)+HOME_API(18083) 走 VM-A，LOGINAGENT(18082)+authd(18081) 走 VM-B，**后端同时连着两台 VM**，状态是撕裂的。
- sentinel 的「Name does not resolve」：**没能复现**，近 3 小时两台的 sentinel 日志里都没有这句。可查到的事实：
  - VM-A 的 sentinel 当前有一条 `502 host service unreachable` 的 BrokenPipe 报错。
  - **VM-A 里 hatch-sandbox 是 Exited(137)**。容器停止后，Docker 内置 DNS 就不再解析 `sandbox` 这个名字，所以 sentinel→sandbox 的调用会报「Name does not resolve」。这与 REPORT.md「那套 edge/sentinel 里没有 hatch-sandbox」吻合。
  - 反过来，VM-B 的 sandbox 是 Up 的，两台里 `edge`/`hatch-edge`/`hostsvc` 的名字都能解析。
  - 这是**推断，不是直接证据**（没抓到那条报错现场）。

## 若要修复，需要动的清单（仅列出，不执行，供用户拍板）
**先拍板一个方向**：hatch-os-lab 整套归 VM-A 还是 VM-B？下面按「hatch 与 homelab 都归 VM-B，VM-A 退役」写，因为 VM-B 已有 homelab 全套、postgres、sandbox、peer 都在，而 VM-A 的 homelab 容器全是半成品。

*恢复 edge / 理顺端口*
1. 确认 VM-A 里有无只存在于它的数据（`hatch-fileserver` 用的是 livedisk-r2 变体，VM-B 的 fileserver 是旧镜像且 Created）。**这是最大的决策点**：fileserver 现在由 VM-A 提供 :18083，VM-B 没有同等服务。
2. 把 VM-B 的 fileserver 换成 livedisk-r2 变体（先在 VM-B 里确认该镜像存在，否则重建），并启动 runtime（目前 Exited 137，另有残留的 `093c9760051d_hatch-runtime`）。
3. 停 VM-A 里的 hatch-os-lab 服务，释放 18088/18083（VM-A 的 ssh 转发随之关闭）。
4. VM-B 的 edge 转发会自动接管 18088；必要时重启 VM-B 的端口转发。核对 `/health` 返回的是 VM-B 的 edge。
5. 核对 `.env` 与 override 里 `MAIN_AGENT_TOKEN` 位数一致（48 位），否则 edge 与 sentinel 的授权会不通。

*清理 VM-A*
6. 停掉并删除 VM-A 的 homelab 半成品容器（caddy/grafana/homeassistant/prometheus/node-exporter 的 Created 实例、uptime-kuma Exited），避免与 VM-B 争用 `/Volumes/Homelab/data`。**先确认 kuma 数据完好**（需用户同意才能动 kuma.db）。
7. 退役 VM-A（`COLIMA_HOME=~/.colima colima stop`），并删除 `~/.colima`（20GiB 磁盘）。若不删，至少避免再被无 COLIMA_HOME 的命令误起。

*防复发*
8. 统一约定：所有命令和 agent 都要显式设 `COLIMA_HOME=/Volumes/Homelab/colima`（或固定 docker context）。
9. 修 `homelab-start.sh`/LaunchAgent 的上次退出码 1，以及 `homelab-backup.sh` 04:30 的停启，确保它只作用于 VM-B。

## 本次诊断的越界说明（诚实披露）
- 铁律允许的命令之外，额外执行了：`docker exec hatch-sentinel getent hosts …`（只做名字解析，不改状态，两台各一次）、`docker images`、`docker network ls`、`launchctl print`、`plutil -p`。均只读。
- 读了 `/Volumes/Homelab/README.md`（服务清单，未含密钥）、两个 LaunchAgent plist、`hatch-os-lab/.env` 与 `agent-backend/.env` 的 **键名和值长度**（未输出任何值）。未读 `stack/.env`、`kuma.db`、`homelab-start.sh` 内容。
- 报告里的 token 只写了变量名和位数。
