# agent-backend

LangGraph 后端：agent-chat-ui 的另一半，兼安全盒（hatch-os-lab）的 E2E 试验台。

先读 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：三层模型
（图 / Agent Server / API 契约）、官方留的二开扩展点、四阶段路线。
动手顺序以那份文档为准，不跳级。


---

**本仓库已合并入单仓库 [Camusama/hatch-os-lab](https://github.com/Camusama/hatch-os-lab)，后续开发都在那边进行；本仓库冻结，仅作历史记录。**

## 本地运行备忘

- `langgraph` CLI 不在 pyproject 依赖里，是单独装的：新环境先 `uv pip install --python .venv/bin/python "langgraph-cli[inmem]==0.5.2" "langgraph-api==0.20.7"`，再 `uv sync --inexact`（把被升到 2.x 的 mcp 换回锁定版本，原因见 docs/mcp-support.md），只 `uv sync` 起不来副本。
- 副本要逐个间隔启动（同时启动会静默死），LB 的 Caddy 用 lb_policy first（原因见 docs/agent-layer/README.md 的运维注记）。

## 代码在哪（src/）

分两个包，只能单向依赖，`tests/layers_tests.py` 守着：

- `agent/`：Agent 自己的事。想什么、准不准做、记在哪、派给谁。
- `integrations/`：外部的东西怎么用。E2B、Sprites、R2、HatchOS VM 各一处，不知道是谁在用。加一家新服务，在这里加一个文件夹，再到 `agent/compute/providers.py` 登记。

### agent/

最外层照 LangGraph 官方推荐的分法：`graph.py` 装图、`state.py` 状态、`nodes/` 节点、`tools/` 工具，`langgraph.json` 指向 `server.py`。官方没有规定的部分按用途分文件夹。

```
你发一句话 → server.py → api/auth.py 登录 → threads/message_queue.py 正忙就排队
  → graph.py 装好的图 → nodes/loop_omb.py 想一步、做一步
      → tools/ 要用的工具 → policy/gate.py 审批
          → compute/vmops.py 授权和记账 → compute/providers.py → integrations/ 里选中的那台机器
              → 断了：compute/recovery.py 接上
          → integrations/r2/ 只动文件时直接走这里，不开机器
```

| 位置 | 管什么 | 文件 |
|---|---|---|
| 最外层 | 入口和装配 | `server.py` 进程入口，唯一会起后台值守的地方；`graph.py` 只装配；`state.py` 图里带着走的状态；`prompts.py` 系统提示词 |
| `nodes/` | 模型和工具之间的循环 | `engines.py` 选循环 → `loop_omb.py`（现用）/ `toolcall_loop.py`（对照）；`loop_settings.py` 开关与上限、`call_order.py` 一次调好几个工具时的先后、`compaction.py` 历史压缩、`attachments.py` 上传的图片和 PDF 转成模型认得的内容、`loop_callbacks.py` 事件采集、`profile.py` 每次把人设和记忆带给模型、`recall.py` 说话前自动翻一翻笔记、`quiet_turn.py` 让「不唤醒机器」的技能说到做到；`loop.spec.yaml` 循环的契约 |
| `tools/` | 助手能用的工具，只管说明和措辞，不写库 | `dispatching.py`、`sandbox.py`、`forks.py`、`home.py`、`files.py`、`peers.py`、`orders.py`、`voice.py`、`control.py`；性质用 `spec.py` 的 `@spec.declare` 声明，`registry.py` 统一套闸门，`mcp_tools.py` 接外部工具 |
| `policy/` | 准不准做 | 纯函数：`approval.py`（与 sentinel 同一份）、`decisions.py`、`card_rules.py`（卡能批到什么范围、收不收）；`gate.py` 查库与弹卡，`approval_cards.py` 卡上的在哪跑 / 谁发起 / 期限，`approval_levels.py` 审批等级，`grants.py` 批文的范围、核销与撤销，`card_decisions.py` 一张卡只决定一次，`handover.py` 把等级和批准交给装在别处的那套 HatchOS，`deny_ledger.py` 拒收账本 |
| `subagents/` | 派出去的任务 | `dispatch.py` 派单护栏；`spawning.py` 派出 → `subconversations.py` 登记 → `runner.py` 跑和盯 → `child_questions.py` 提问与答复、`child_reports.py` 送回并唤醒；`mailbox.py` 两边的信箱；`teammates.py` 常驻队友、`custom_agents.py` 人格、`decide.py` 选帮手 |
| `threads/` | 对话和任务记录 | `conversations.py` 对话、`message_queue.py` 忙时发的消息排队、`stopping.py` 停下正在跑的一轮、`tasks.py` 任务登记、`task_tracking.py` 工具自动登记、`task_progress.py` 进度时间线、`maintenance.py` 孤儿清理 |
| `compute/` | 命令在哪跑 | `computes.py` 按对话选哪一端 → `vmops.py`（授权 + 审计，必经）→ `providers.py` 把端名翻成那一家的实现；`live.py` 正在跑的命令：边跑边给页面看、点停止时停下；`recovery.py` 机器中途断了怎么接着做、`forks.py` 复制与上限、`hatch.py` 同伴和代登录用哪一套 HatchOS、`cells.py` 沙箱与同伴的睡与醒、`machine.py` 整台 VM 的睡与醒、`lifecycle.py` 记开关机各花多久 |
| `files/` | 文件上的规矩 | `areas.py` 哪一处的文件找谁要、`file_points.py` 每轮动文件之前记一版、`home_skills.py` 认技能的说明书、`memory.py` 按意思找记过的，用哪一份索引 |
| `background/` | 后台值守 | `warden.py`、`warden_lease.py` 多个副本里只有一个在做、`pace.py` 多久看一次、`routines.py` 例行任务 |
| `api/` | 给页面用的接口 | `hub.py` 只做 HTTP 转换，接口表是文件末尾的 `ROUTES`；`files_api.py` 文件页面的 `/hub/files/*`；`auth.py` 登录门、`thread_owner.py` 线程归属；各面板的现状：`system_view.py` 设置页、`arch_status.py` 架构面板与休眠、唤醒按钮、`arch_info.py` 架构弹窗、`storage_info.py` 工作文件夹存在哪的弹窗、`debug_view.py` 单条消息、`dispatch_info.py` 通信说明弹窗 |
| `common/` | 各处都用的底座 | `db.py`、`lg_store.py`（LangGraph 内部表只在这里碰）、`schema.py` 版本核对、`checkpointer.py` 检查点存哪、`loop_events.py` 事件日志、`runctx.py` 当前 run、`env.py` |

### integrations/

| 位置 | 管什么 | 文件 |
|---|---|---|
| 最外层 | 共用的约定，和各一个文件就够的 | `provider.py` 一台机器要会做什么（三家都照它实现）、`rented.py` E2B 和 Sprites 共用的一半（跑命令、技能）、`machine_files.py` 看和改机器盘上的文件、`home_disk.py` 机器的家目录 ~：R2 上的一块盘，挂到哪台由它管（E2B 和 HatchOS VM 用）、`heard.py` 听它们那里的命令说话，断了接着听；`lg_client.py` 编排服务、`voice_client.py` 语音、`fetch.py` 取网址 |
| `e2b/` | E2B | `vm.py` 机器，随用随换 |
| `sprites/` | Sprites | `vm.py` 机器、`hatchos.py` 装着整套 HatchOS 的另一台：命令交给里面的入口，不直接跑；`shell.py` 在里面跑一条和放一个文件、`sprites_client.py` 官方接口 |
| `hatchos/` | 这台 Mac 上的 HatchOS VM 和里面的服务 | `vm.py` 机器、`listening.py` 发一条命令、接着听到它结束（两处 HatchOS 共用）、`vm_disk.py` 它的家目录什么时候挂、沙箱什么时候跟着重启、`vm_copy.py` 复制一台、`vps.py` 装在远端 VPS 上的那套；`docker_cli.py`、`containers.py` 容器，`edge_client.py` 进沙箱和找同伴的门，`platform_client.py` 平台层的控制口（要办事的先叫醒整台，只看的走观察口），`memory_client.py` 记忆索引（只看，不叫醒 VM）、`loginagent_client.py`、`controlplane_client.py`，`rules.py` 带给装在别处那套的规矩 |
| `r2/` | R2 里的文件，不开机器也能读写 | `home_client.py` 你的文件、`files_client.py` 它的增删改查和历史版本、`disk_client.py` 哪块盘归哪台机器用 |

文件之间不许绕圈引用，新文件要放进上面某个文件夹并写进表里，每张表只有固定几个文件能写；这些连同函数长度、不许吞异常等规矩都由 `tests/layers_tests.py` 守着。测试：`tests/run_all.sh`（离线，约 12 秒）、`tests/run_db.sh`（一次性本地库）。
