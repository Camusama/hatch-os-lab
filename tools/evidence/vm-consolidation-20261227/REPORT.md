# hatch 专用 Colima VM 整合报告（2026-12-27）

**状态**：步骤 1–5 已执行，B1/B3/B7 截图见下，**回滚未触发**。结论交派单方定论，本文不自报通过。
落点声明记号：【新】= `DOCKER_HOST=unix://~/.colima-hatch/default/docker.sock`；【A】= `~/.colima/default/docker.sock`；【B】= `/Volumes/Homelab/colima/default/docker.sock`。本任务所有 docker/colima 命令都显式带了 COLIMA_HOME 或 DOCKER_HOST，没有一条裸跑。

## 规格
宿主机 `hw.memsize`=17179869184（16 GiB）≥16GB → 2 核 / 4 GiB / 30 GB，未降配。`COLIMA_HOME=~/.colima-hatch`，vz+virtiofs，`autoActivate:false`、`sshConfig:false`（docker context 未变，仍指向 VM-B），provision 加载 nbd。

## 步骤与落点
1. **盘点**【A】【B】`docker ps -a` / `docker volume ls`（只读）。VM-A 独有：fileserver-livedisk-r2（:18083 提供方）、home_checkpoints、home_staged、checkpoints_data、state_data。VM-B 的 fileserver 只是 Created（旧镜像），postgres 为旧本地库，**未迁移其数据**（新库为空）。
2. **建 VM** `COLIMA_HOME=~/.colima-hatch colima start --activate=false --ssh-config=false`。
3. **搬镜像**【A】`docker save` → 【新】`docker load`，11 个 hatch 镜像，ID 与 VM-A 现役一致（含 `fileserver-livedisk-r2:1.0`=09b9e844c23d，原样搬运，未改任何 livedisk 代码/配置）。
4. **搬卷**（`tar` 流式，源端只读挂载；各用一个一次性 alpine 容器【A】【B】，用完即删）：【A】→【新】home_checkpoints、home_staged、checkpoints_data、state_data；【B】→【新】authd_secrets、sandbox_skills、sandbox_ws、alice_mail（B 的 authd/sandbox 是此前后端实际使用的）。
5. **起栈**【新】`docker compose up -d --no-build`：authd loginagent sentinel hostsvc peer-bob peer-alice sandbox edge egress postgres，之后 fileserver、runtime。
6. **fileserver 对照**：R2 活盘有 90 秒租约，不能双挂，所以顺序是：先在 VM-A 现役 fileserver 上导出清单 → 【A】`docker stop -t 40 hatch-fileserver`（40 秒内没响应被 SIGKILL，退出码 137，租约靠过期而非主动释放）→ 【新】起 fileserver（等租约过期后第 3 次重试挂上）。**与派单「先在新 VM 验健康再切」顺序有偏差**：fileserver 这一项只能先停旧再起新。
   - 清单：`fileserver-old-vmA.txt` 与 `fileserver-new-vmHatch.txt`，各 111 项（目录+文件，文件附 size 与 sha256 前 16 位），`diff` 完全一致。
7. **新 VM 内健康**【新】：11+1 容器全 Up（postgres healthy）；edge `/health` → `{"service":"edge","ok":true}`；sentinel 解析 sandbox/hostsvc/edge 全部成功；runtime 日志「/home mounted from hatch-fileserver (NFSv4)」。
8. **切换**：只 `docker stop`，不删容器/卷。停的容器清单见 `running-before-A.txt`（7 个）、`running-before-B.txt`（10 个）。homelab 容器未动（停后核对：【A】wg-easy、cadvisor 仍 Up；【B】8 个 homelab 容器仍 Up）。
   - 新 VM 起栈时 18088/81/82 的转发因被占用没建上；释放后对【新】的 edge/authd/loginagent `docker restart` 触发转发（VM 本体没重启）。
   - 宿主机端口：18088/18083/18082/18081 全部由 PID 99913（`ssh: ~/.colima-hatch/_lima/colima/ssh.sock [mux]`）监听。`:18088/health` → 200。新 edge 容器 id `f525237b00b8`（hostname 同），StartedAt 2026-12-27T21:40:39Z；VM-A/VM-B 的 hatch-edge 均为 Exited(137)，故 200 只可能来自新 VM。
9. **验收**（:3080 临时侧聊，已删除；主对话与另 4 条既有侧聊未碰）：
   - **B1** 回复含 1048576，有 sandbox_exec 工具调用行，`[exit=0 … session=main]`：`B1-1048576.png`
   - **B3** 子对话已完成并回报 42，右侧任务面板有子任务，主线有结果卡：`B3-child-42.png`
   - **B7** 写 A → 存检查点 `20261227-214324-cbbb53` → 改 B（`B7-step3-changed-to-B.png`）→ 回滚（恢复 34 个文件）→ 读回 `A`：`B7-final-readback-A.png`
   - 测完在【新】sandbox 里删了 probe.txt；检查点 `20261227-214324-cbbb53` 仍留在 checkpoints_data（未删）。

## 回滚是否触发
未触发。VM-A/VM-B 的 hatch 容器与卷原样保留，按 running-before-*.txt `docker start` 即可回去（注意 fileserver 租约，见 docs/vm-topology.md）。

## 需要定论/跟进的发现
- **后端有裸 docker 调用**：`agent-backend/src/agent/vmprovider.py` 的 `docker`/`docker compose` 子进程没有 DOCKER_HOST，会打到默认 context（VM-B）。验收期间 21:41:25Z 它把【B】的 hatch-sandbox 启动了一次（我用 `docker stop` 又停了，此时【B】无 hatch 容器在跑）。B1/B3/B7 的实际执行落点是否全在新 VM（edge 检查点接口按设计走 edge），我从日志里没抓到直接证据：新 sentinel 日志只有启动行；VM-B 的 sandbox 工作区没有 probe.txt（说明测试文件不在它里面）。建议派单方让后端环境带上 DOCKER_HOST 并重启后端——我没改代码、没动后端进程。
- 本任务中【A】【B】上各跑过一次性 alpine 容器：一次读 `/var/lib/docker/volumes` 大小（只读），一次导出卷数据。未改任何卷内容；这两台里有 homelab 容器，我没碰它们。
- 迁入的 sentinel 审计/state_data 来自 VM-A；authd 密钥卷来自 VM-B。若后端实际用的是另一边的，需回看。
- 禁区：kuma.db、livedisk/、cf-fs、公司电脑未碰；homelab 容器与 VM-A/VM-B 本体未停。
- 附：`walkhome.py` 为只读清单脚本（经 fileserver HTTP API，不写入）。

## 文档
`docs/vm-topology.md`（新）、`docs/runbook.md`（加指引）。
