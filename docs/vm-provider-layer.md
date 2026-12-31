# VM provider 层：三层隔离 + 底层可插拔（Sprites / 自研二选一）

> 2026-12-30 补：本地沙箱的 `/workspace`、`/skills` 和留底已搬到 R2（[storage-layer.md](storage-layer.md)）。接口多了 `files_apart(cell)`（文件不在机器里）和 `read_files(cell)`（醒来后真读一次）；建、列、退回留底都不再经过沙箱里的守护进程。下文讲 tar 快照、`services/sandbox/checkpoints.py` 的地方只适用于复制出来的沙箱和旧实现。

> 2026-12-28 补：`graph.py` 已拆开，只剩装配。下文写的 `graph.py` 函数是当时的位置，现在在哪看 `agent-backend/README.md` 的文件表。

> 2026-12-29 补：云端已从 fly 命令行改成官方 HTTP 接口（`sprites_client.py`），凭据只认 `SPRITES_TOKEN`。下文讲命令行、登录态、`FLY_BIN`、`SPRITES_ORG` 的地方是旧做法，耗时数字也是旧实现测的；现状以 [sprites-comparison.md](sprites-comparison.md) 为准。

## 一、三层架构（硬隔离）

```
┌─────────────────────────────────────────────────────────────┐
│ Agent loop 层                                                │
│ LangGraph 图与工具：决定「要做什么」。只经 runtime 层办事，  │
│ 不知道 cell 是本机容器还是云上的机器。                       │
├─────────────────────────────────────────────────────────────┤
│ runtime 层   agent-backend/src/agent/ 的 vmops、cells、forks │
│ 登记（cell_activity / forks 表）、路由、审批门、活动时间、   │
│ 休眠策略、检查点语义编排。只调 provider 接口，代码里不出现   │
│ docker / compose / fly 字样（验收方法见文末）。              │
├─────────────────────────────────────────────────────────────┤
│ provider 层  agent-backend/src/agent/compute/vmprovider.py          │
│ 真正消费 VM 的一层，可插拔、二选一。VM 细节（CLI 语法、      │
│ docker 参数、compose 服务名、检查点编号格式）只许出现在这层，│
│ 不得漏到接口以上：runtime 只拿不透明的 cell 名与检查点 id。  │
│   VM_BACKEND=local   自研 provider（默认）                   │
│   VM_BACKEND=vps     同一套自研实现，机器在远端 VPS          │
│   VM_BACKEND=sprites Fly.io Sprites provider                 │
└─────────────────────────────────────────────────────────────┘
```

> 2026-12-29 补：`VM_BACKEND` 选的是「沙箱」这一端用什么后端。按对话在 E2B、HatchOS VM、Sprites 之间切换是另一层，见 [compute-switch.md](compute-switch.md)。

`vps` 模式的部署与切换见 [vps-deploy.md](vps-deploy.md)。

两个 provider：

- **自研（local）**：Colima 容器 + compose 命名 cell + docker 动态 fork；
  命令与检查点经 edge → sentinel 打到 cell 内的守护进程；检查点是
  /workspace + /skills 的 tar 快照（`services/sandbox/checkpoints.py`）。
  这是拆分前 graph.py 里的原有实现，整体归置进 provider，行为不变。
- **Sprites**：fly CLI 消费 Fly.io Sprites 本尊。整机 FS 检查点、fork、
  冷停/唤醒都是 Sprites 原生能力，provider 只做接口翻译。选 CLI 不选
  REST API 的理由：编排层进程就跑在宿主机上，fly CLI 的登录态现成
  （Sprites 开通与令牌下发都绑在 CLI 登录流程上，见 sprites-demo 的
  401 排查记录），且 CLI 的 `--json` 输出足够稳定；REST API 还要单独
  管一套 token 生命周期。provider 按 FLY_BIN → PATH → ~/.fly/bin →
  /opt/homebrew/bin → ~/.local/bin 的顺序自己找 fly，编排层进程的
  PATH 里没有也能用。令牌只经 fly CLI 自己的登录态（或环境里的
  FLY_API_TOKEN），不进仓库、不经本代码读写。

## 二、provider 接口（vmprovider.VMProvider）

方法集 = runtime 层今天真实用到的动作，不多不少：

| 方法 | 契约 |
|---|---|
| `start(cell) / stop(cell)` | 返回 None = 成功，字符串 = 失败原因（沿用旧 `_compose` 约定，warden/唤醒路径零改动） |
| `probe(cell)` | dict 里没有 `"error"` 键 = 已就绪 |
| `create(cell)` | 机器不存在就建出来并启动；已存在返回现状 `{name, status, ...}` |
| `destroy(cell)` | 幂等：不存在也算成功；返回 None 或失败原因 |
| `exec(cell, cmd, session=None, timeout=15)` | 返回 `{"exit", "output", "ms"}`，output 是 stdout+stderr 合流（对齐本地守护进程的既有契约）。`session` 是可选会话标识：本地有持久 shell；Sprites 的 exec 无状态，不保证 cwd/环境跨调用保留，命令须自包含——这是接口明示的差异 |
| `write_file(cell, path, bytes) / read_file(cell, path)` | 经各 provider 自己的 exec 通道分块 base64 进出（本地守护进程有 8000 字输出截断，分块绕开），两 provider 共用基类实现 |
| `checkpoint(cell, name) -> meta` | `meta["id"]` 是不透明 id：本地是时间戳格式、Sprites 是 `v1` 这类版本号，runtime 不解释 |
| `list_checkpoints(cell) -> [meta]` | 形状与守护进程的检查点 meta 一致 |
| `restore(cell, id) -> {"restored": id, "files": int\|None}` | 与本地检查点恢复的返回形状一致 |
| `fork(cell, new_name, from_checkpoint="")` | 机器级克隆，返回新 cell 名。登记 forks 表与路由是 runtime 的事，不在这层 |
| `manages(cell)` | 这个 provider 管不管这个 cell。Sprites 只管执行 VM（sandbox 与 sprite fork）；peer cell 不是 Sprites 形态（自定义镜像 + 加密 transport + 本地网络），`provider_for()` 对它落回本地 provider |

runtime 层的接线（graph.py，全部只经接口）：

- 启停：`_cell_lifecycle` → `provider_for(cell).start/stop`（warden 休眠与
  `_ensure_cell_awake` 唤醒都走这里）；
- 探测：`_cell_probe` → `provider_for(cell).probe`；
- 执行：`sandbox_exec` 先过审批门，再按 env 分流——main 在 sprites 模式
  或 env 指向登记了 `sprite:<name>` 的 fork 时走 `_exec_via_provider`，
  其余走原来的 edge → sentinel 路；
- 检查点：`_checkpoint_api` 对 sandbox 目标在 sprites 模式下翻成
  provider 的 checkpoint/list/restore，返回形状与守护进程一致，
  上层工具（create/list/restore_checkpoint）不感知；home 目标仍走
  fileserver，与后端无关；
- fork：`fork_sandbox` 在 sprites 模式下登记 forks 表
  （container 字段记 `sprite:<name>` 标记）后调 `provider.fork`；
  本地模式下登记后调 `local_provider().fork_machine`（原 _fork_* 机器
  活整体下沉）。`drop_fork` 按登记标记分流销毁。切回 local 后，存量
  sprites fork 仍按登记被认出来 exec/销毁。

## 三、开关方法

默认 `local`，默认配置与行为不变。切 Sprites：

1. Mac 上 fly CLI 已登录且 org 已开通 Sprites（见 sprites-demo）；
2. 给编排层进程加环境变量 `VM_BACKEND=sprites`：写进
   `agent-backend/.env`（langgraph 启动时加载），或启动集群前 export；
3. 重启编排层集群（`agent-backend/cluster/run-cluster.sh`）加载新代码
   与新配置；
4. 可选：`SPRITES_MAIN_CELL`（主 sprite 名，默认 `hatch-sbx-main`）、
   `SPRITES_ORG`（多 org 时指定）、`FLY_BIN`（fly 路径）。

主 sprite 不存在时，第一次 fork/exec 不会自动建：先经 provider
`create("sandbox")` 建出来（drill 里就是这么做的），或在 Mac 上
`fly sprites create hatch-sbx-main`。

## 四、动作对照（本地 vs Sprites，含实测耗时）

实测来源：2026-12-26 本机 `tools/vm_provider_drill.py` 三段验收
（日志在 `tools/evidence/vm-provider-*.log`）；Sprites 数字是经
provider 接口的端到端耗时（含 fly CLI 与网络往返），与 sprites-demo
里 CLI 自报的净耗时口径不同。

| 动作 | 本地（自研） | Sprites | 实测（Sprites，经 provider） |
|---|---|---|---|
| 建机 | compose 服务随部署存在；`create` = `compose up -d` | `fly sprites create` 一台新云端机器 | 6.2s（CLI 自报净建机 2.2–2.7s） |
| exec | edge → sentinel → 守护进程，持久 shell 会话 | `fly sprites exec`，无状态，冷停自动唤醒 | 0.7–2.5s/次 |
| 写/读文件 | 经 exec 分块进出守护进程 | 经 exec 分块进出 | 写 100KB ≈ 19.7s、读 100KB ≈ 15.9s（分块往返所致，见边界） |
| 检查点 | tar 全量快照 /workspace + /skills，秒级（本次 drill 建+列 <0.1s，归档 3.3KB） | 整机 FS 原生版本 | 建 1.0s |
| 恢复 | 停进程、清目录、解 tar | 原生 restore；**冷停状态下可直接 restore**（实测） | 3.5s（热） |
| 休眠 | `compose stop`（warden 闲置 15 分钟） | `fly sprites stop --cold` | 5.2s |
| 唤醒 | `compose start` + edge 探活 | `fly sprites start`（或 exec 自动唤醒） | 冷启 4.9s；经 runtime 唤醒路径全程 2.4s（热态幂等 start + 探活） |
| fork | 建两卷 + 灌数据 + docker run（机器活 0.6s，不含登记后探活） | 原生 fork（可指定检查点；不指定则先打检查点再 fork） | 3.0s |
| 销毁 | 删容器 + 两卷 | `fly sprites destroy --wait` | 2–5s |
| 隔离 | 容器：独立网络（sandboxzone）、只读根、cap 全丢、限内存/CPU | Fly 的 microVM 级沙箱（官方口径，未独立验） | — |

## 五、能力边界（如实标注）

Sprites provider：

- **exec 无状态**：没有本地守护进程那样的持久会话，cwd/环境变量/后台
  进程不跨 exec 保留。runtime 层依赖会话的只有技能与交互式 shell
  习惯；命令自包含时无差别。
- **技能**：`skills / save_skill / run_skill` 是接口方法（2026-12-28）。没有守护进程的后端用
  `vm_base.py` 的通用实现，脚本存在 VM 家目录的 `.hatch-skills/`。云端这条只用假 fly 测过，没在真 sprite 上跑。
- **文件传输慢**：write/read 经 exec 分块 base64，100KB 要十几秒；
  只适合小文件与验收级数据量。大文件应走对象存储（R2/livedisk 那条
  线），不要经 provider 搬。本地 provider 同理受守护进程输出截断
  约束，分块后可用但同样不是为大文件设计的。
- **授权与审计**：每次动 VM 都先过 `agent/compute/vmops.py`：范围 → 等级 → 批文 → 写 `vm_audit` → 交给 provider，
  查不到或记不下就不执行，换哪个后端都一样（2026-12-28）。本地 exec 之后还会再过一次 sentinel，
  那是执行面自己的一道；云端不经 sentinel，但上面那步不会少。
- **网络**：sprite 自带公网 URL（info 实测：url_settings 为
  auth=sprite、private_access=admins）；出网不经本地 egress-gate
  白名单。Sprites 之间另有 services / service grants 体系（info 的
  JSON 里可见），本项目未深入验。
- **检查点范围**：整机 FS（连 $HOME 与系统目录一起），比本地只包
  /workspace + /skills 大；同样只存文件、不存进程。
- **费用口径**：醒着按运行时计费、盘留着按月计费（官方口径
  $0.50/GB·月，来自 sprites-demo 调研，未独立验账单）；drill 与
  demo 的机器都已销毁零残留。并发上限/配额：未验。
- **fork_sandbox / drop_fork 的工具函数本身未在 drill 里直调**：
  它们先过审批门，门里用 LangGraph 的 interrupt，脱离图运行上下文
  调不了；drill 验的是门之后的同一条路（provider.fork 实测 +
  graph 的 _checkpoint_api/_exec_via_provider 实测）。这两个工具的
  sprites 分支要在集群重启加载新代码后，在真实对话里再验一次。

本地 provider：

- 检查点是全量 tar，数据量大了慢；fork 的路由依赖 forks 表登记，
  未登记的 fork 机器存在也会被 sentinel 以 denied_env 拒绝（drill
  实测）——这正是分层：机器归 provider，登记/路由归 runtime。
- 命名 cell（sandbox/peer）是 compose 部署的一部分，provider 不提供
  destroy；能销毁的只有动态 fork。

现网状态：代码已进主链路（graph.py），**现网集群副本仍跑旧代码，
下次重启集群时生效**；本次没有为此重启现网（多条线并行施工中）。
drill 过程中有一次 SSH 断连把 local drill 杀在 fork 半途，残留的
fork 容器与卷已手动清干净（`docker rm -f` + `volume rm`），之后所有
drill 都改用 nohup 脱离会话运行。

## 六、分层验收证据

- `grep -n "docker\|fly sprites\|compose" agent-backend/src/agent/graph.py`
  只剩注释，无一处调用（provider 细节未漏到 runtime 层以上）；
- `tools/vm_provider_drill.py local`：默认后端全过（probe/exec/文件/
  检查点/fork 机器活），证明拆分后本地行为不变；
- `tools/vm_provider_drill.py sprites`：VM_BACKEND=sprites 全流程
  全过（建机→exec→写文件→冷停/启验→检查点/恢复验→冷停恢复→
  fork 验独立→销毁零残留），日志
  `tools/evidence/vm-provider-sprites-20261226-221214.log`；
- `tools/vm_provider_drill.py graph-sprites`：经 graph.py 的
  `_sprites_target / _exec_via_provider / _checkpoint_api` 走主链路
  分发全过，日志含 runtime 唤醒路径实测（「cell sandbox 已唤醒，
  用时 2.4 秒」），日志
  `tools/evidence/vm-provider-graph-20261226-221457.log`。
