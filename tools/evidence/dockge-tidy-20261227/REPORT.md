# Dockge 收尾三件 — 2026-12-27

## 一、首页加卡 ✅
- /Volumes/Homelab/stack/site/index.html 在 Dockge 卡后加了「Dockge（hatch）」→ http://localhost:5002（描述：复刻那套 hatch 的 compose 栈管理面板）。备份 `index.html.bak-20261227b`。
- 点穿：从 http://localhost/ 点卡片进到 :5002（200，登录页；管理员账号未碰，未登录）。
- 截图：`1-homepage-with-hatch-card.png`、`2-dockge-hatch-5002-login.png`

## 二、:5001 侧栏清净 ✅（重建后需用户目视侧栏）
- compose.yaml（备份 `.bak-20261227b`）：去掉 `/Volumes/Homelab:/Volumes/Homelab` 与别名挂载；改为
  `/Volumes/Homelab/stack:/dockge-stacks/homelab`、`/Volumes/Homelab/dockge:/dockge-stacks/dockge`，`DOCKGE_STACKS_DIR=/dockge-stacks`；docker.sock、`./data` 保留。
- 只重建 dockge（DOCKER_HOST=unix:///Volumes/Homelab/colima/default/docker.sock，compose up -d dockge）。
- 验证：容器内 `ls /dockge-stacks` = dockge、homelab 两项；homelab/{Caddyfile,docker-compose.yml,prometheus.yml,site}、dockge/compose.yaml 均可读；homelab 的 compose 里 `name: homelab`，与在跑的 8 容器 project 标签 `homelab` 一致，所以栈应显示为 active。dockge Up (healthy)；:5001 → 200；重建后日志 ERROR 计数 0（上一版每 6 秒一条的 `spawn docker ENOENT` 在重建后 40+ 秒内未再出现）。
- homelab 8 容器（caddy cadvisor grafana homeassistant node-exporter prometheus uptime-kuma wg-easy）运行时长仍 10 小时，未重启。
- **仍会留着**：「hatch-os-lab」幽灵条目（来自 VM-B 里停着的旧 hatch 容器），不在本单范围，删它需用户单独批准。
- 副作用：宿主机 /Volumes/Homelab/homelab 空目录（上一单遗留）未清理。

## 三、:5002 的 exited 查清 ✅ 结论：显示没坏，是 Dockge 不懂休眠
DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock。13 个容器（12 个 hatch + dockge-hatch）：
dockge-hatch、hatch-authd、edge、egress、fileserver、hostsvc、loginagent、peer-alice、peer-bob、postgres(healthy)、runtime、sentinel 均 Up；**唯一 Exited 的是 hatch-sandbox (137)**，见 hatch-containers-after.txt（验后快照，此时 sandbox 已被唤醒）。

hatch-sandbox 是复刻设计的休眠，证据：
- 容器 OOMKilled=false，ExitCode=137，FinishedAt 22:07:53Z；restart=unless-stopped（手动 stop 后不自启，符合 docker stop 语义）。
- 编排层登记（cell_activity，只读查）：sandbox `state=sleeping`，last_activity 21:52:41Z，updated 22:07:42Z —— 闲置满 15 分钟（CELL_IDLE_SLEEP_MINUTES 默认 15）被 warden 停机，比容器 FinishedAt 早 11 秒，吻合。设计文档 docs/architecture-by-placement.md 明写 sandbox/peer 会睡、runtime 不睡。
- 无害唤醒验证：调用复刻自己的 `graph.sandbox_exec("echo wake-test-ok; date -u")`（含 `_ensure_cell_awake` 唤醒路径，用 agent-backend 的 .env 与 venv；**不是经 :3080 的 LLM 聊天**，聊天会引入模型调用与审批闸，故直接走工具函数）。日志「cell sandbox 已唤醒，用时 1.4 秒」，命令返回 wake-test-ok，exit=0。
- 未改任何生命周期配置。验完 sandbox 现为 Up，闲置 15 分钟后 warden 会自然让它睡回去（我没有手动停；到时 :5002 又会显示 exited，属正常）。

附带发现（未处理）：cell_activity 里 peer-alice / peer-bob 登记为 sleeping（06:50Z），但这两个容器此刻在跑（VM 迁移后被整体拉起），登记与实际不一致；下次工具调用它们时会走幂等唤醒，无害。

## 约束遵守
docker 命令均显式带 DOCKER_HOST（VM-B 与 colima-hatch 分开）；未动 kuma.db、/Volumes/Homelab/data、仓库文件（仅新增本证据目录）、两个 Dockge 的管理员账号。
