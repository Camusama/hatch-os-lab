# Homelab 复原报告（2026-12-27）
结论交派单方定论，本文不自报通过。截图：`B1-1048576.png`；脚本 diff：`backup.diff`、`start.diff`。

## 前置自查
- hatch 新 VM `~/.colima-hatch` Running，12 个 hatch 容器全 Up；VM-A、VM-B 里的 hatch 容器均 Exited/Created。B1/B3/B7 此前验收记录见 `tools/evidence/vm-consolidation-20261227/REPORT.md`。满足，开工。

## 1. kuma 数据完好性（VM-B 在线，只读）
- 方法：`docker exec uptime-kuma sqlite3 -readonly /app/data/kuma.db "VACUUM INTO '/tmp/snap.db'"`（容器内 /tmp，未 cp 活库，未写数据目录），随后删除该快照。kuma 容器全程未停。
- `PRAGMA integrity_check` = **ok**，`quick_check` = ok。monitor **9** 条（active 9），heartbeat **24998** 条。
- 旁注：数据目录里有 `backup-20261224-corrupt`、`backup-20261225-corrupt` 两个历史目录（12-24/12-25 的损坏备份，未触碰）。

## 2. VM-A homelab 影子逐个处置
全部是 bind 挂载，无匿名卷；删除命令均不带 -v。
| 容器 | 删前状态 | 绑定 | 处置 |
|---|---|---|---|
| wg-easy | running | /Volumes/Homelab/data/wg-easy | stop + rm |
| cadvisor | running | 仅 /、/sys、/var/lib/docker、/var/run（VM-A 内部） | stop + rm |
| uptime-kuma | exited(1) | data/uptime-kuma | rm |
| caddy | created | data/caddy/{config,data}、stack/Caddyfile、stack/site | rm |
| grafana | created | data/grafana | rm |
| homeassistant | created | data/homeassistant | rm |
| prometheus | created | data/prometheus、stack/prometheus.yml | rm |
| node-exporter | created | / | rm |
- 宿主机 `/Volumes/Homelab/data` 前后 `find -maxdepth 2` 条目数均 87；wg-easy 目录 ls 前后一致。
- 从 VM-B 验证：wg-easy `Up 9 hours (healthy)`，`wg show` 返回 wg0。清的是影子，本体未受影响。

## 3. VM-A 退役
`COLIMA_HOME=~/.colima colima stop` 完成，`colima list` 显示 Stopped。磁盘未删。**待用户确认：是否删除 ~/.colima（磁盘 20GiB 级；list 显示 100GiB 上限）**。VM-A 里残留 12 个已停的 hatch 容器（可回滚用）。

## 4. 自启与作用域
- **exit code 1 原因**：`com.marcus.homelab` 唯一一次旧运行（日志 12-23 19:32）里 `docker compose up -d` 报容器名冲突（/immich-redis 等，当时的旧栈遗留），脚本最后一条命令失败 → 退出 1。launchd 只保留最近一次退出码，所以一直显示 1。现 compose 只有 8 个服务且均 Running，`up -d --dry-run` 无冲突；手动 `launchctl kickstart` 后 **runs=2、last exit code = 0**，日志末尾全部 Running（无变更）。
- **04:30 误停 VM-A 的根因**：脚本虽设了 COLIMA_HOME，但 `docker compose` 用的是 docker context（共享名 `colima`，谁最后 start 谁拥有）。VM-A 12-26 被裸 `colima start` 拉起后 context 指向 VM-A，04:30 的 `compose stop` 就打到 VM-A。
- **改动（最小化）**：
  - `homelab-start.sh`：+1 行 `export DOCKER_HOST=unix:///Volumes/Homelab/colima/default/docker.sock`
  - `homelab-backup.sh`：+1 行同上；+1 行 `[ -S …/docker.sock ] || { echo …; exit 1; }`（VM-B socket 不在就中止，不会去停别的）
  - 完整 diff 见 `start.diff`、`backup.diff`。语法检查 `zsh -n` 通过。周日分支的 `colima stop` 由 COLIMA_HOME 已限定在 VM-B。

## 5. context 约定
- `colima stop` VM-A 时共享 context `colima` 被删，默认 docker 一度无落点（/var/run/docker.sock 不存在）。已新建 context `homelab` → VM-B socket 并 `docker context use homelab`。现 `docker ps` 默认看到 VM-B 的 8 个 homelab 容器。
- `docs/vm-topology.md` 更新：VM-A 已退役；新增「镜像约定」一节（homelab 钉 VM-B ↔ hatch 钉 ~/.colima-hatch）。hatch 侧显式 DOCKER_HOST 约定原文已存在。

## 6. 终态探测
| 探测 | 结果 |
|---|---|
| uptime-kuma :3009 | 302 |
| HomeAssistant :8123 | 200 |
| Grafana /api/health :3002 | 200 |
| Prometheus /-/healthy :9090 | 200 |
| wg-easy | Up 9 hours (healthy) |
| hatch edge :18088/health | 200 |
| B1（:3080 临时侧聊，已删） | 回复 1048576，有 sandbox_exec 工具调用行，`[exit=0 · 16ms · session=main]`：`B1-1048576.png` |

B1 只读验证，未动 hatch 容器；临时侧聊（侧聊 5）已删，侧聊 1–4 与主对话未碰。

### 三台 VM 容器终态
- **VM-A `~/.colima`**：Stopped。内含 12 个 hatch-* 容器均 Exited(137/0)；homelab 0 个。
- **VM-B `/Volumes/Homelab/colima`**：homelab 8 个全 Up（caddy、cadvisor、grafana、homeassistant、node-exporter、prometheus、uptime-kuma、wg-easy）；hatch-* 均 Exited/Created（含残留 `093c9760051d_hatch-runtime` Created），未动。
- **hatch `~/.colima-hatch`**：12 个 hatch 容器全 Up（postgres healthy）。

## 遗留/待用户
1. 是否删除 `~/.colima`（VM-A 磁盘）。
2. VM-B kuma 日志每 30 秒 `invalid API Key`（诊断已记，外部客户端用错 key，未处理）。
3. 周日整镜像快照 `cp /Volumes/Raid2TB/Homelab.sparseimage` 报 `Operation not permitted`（12-27 备份日志），与本次无关，未改。
