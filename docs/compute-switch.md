# 算力可切换：E2B / Sprites / HatchOS（Sprites）/ HatchOS VM（2026-12-29，2027-01-01 起四个）

同一条对话，状态不动，命令在哪跑可以换。「本地电脑」那一端 2026-12-31 按主人的意思去掉了，做法在 git 历史里（`5bb4738`）。

| 面板上的名字 | 代码里 | 是什么 | 文件在哪 |
|---|---|---|---|
| E2B | `microvm` | 外部服务 E2B 上用完就停的微型虚拟机（[microvm-sandbox.md](microvm-sandbox.md)） | 整个 `~` 在 R2，换了机器接着用 |
| HatchOS VM | `sandbox` | 这台 Mac 上的完整 Linux。探索怎么复现 Muse 用，平时不用选。下文写的「沙箱」都指它 | 整个 `~` 在 R2，换了机器接着用 |
| Sprites | `cloud` | Fly.io 的完整 Linux。下文写的「云端」都指它 | 文件和软件都在它自己的盘上 |
| HatchOS（Sprites） | `hatch_cloud` | 整套 HatchOS 装在一台 Sprites 里，复现 Muse 的主线（[muse-in-hatchos.md](muse-in-hatchos.md) 第六节）。命令先过里面的审批再进里面的沙箱 | 都在那台机器自己的盘上 |

## 一、对标来源

Atlas Han（MiniMax）2026-12-29 的帖子 <https://x.com/atlashan01/status/2137824092724023434>，正文里和这里有关的原话：

> 会话状态和 Harness 独立常驻，等用户交互时直接释放执行槽位；不造模拟 Shell，文件操作走原生接口，真要跑程序再按需拉起 Linux 沙箱。
>
> 现在同一个云端 Agent 会话，既能挂云上沙箱跑，也能随时切到用户自己的本地电脑上跑——云端管状态和调度，算力在云端和本机之间按需切换。

「两边是独立环境、不做工作区同步」「经算力连接器操作两边」「云沙箱挂 NAS 做 workspace、本地用本地文件系统」这几条来自任务说明里对他评论区补充的转述。做的时候只读到正文，评论没有读到，没有逐字核对。

## 二、映射

| MiniMax Code | 这里 | 差别（教学简化） |
|---|---|---|
| 会话状态、Harness 常驻云端 | 对话在托管 Postgres，家目录在文件服务，编排后端常驻 | 编排后端跑在用户的 Mac 上，不在云上 |
| 云上 Linux 沙箱 | 「沙箱」端：主沙箱 cell | **不是真云**：就是这台 Mac 上 Colima 里的一个容器 |
| 云沙箱挂 NAS 做 workspace | `~` 是 R2 上的一块盘，`/workspace` 在里面（2026-12-31 起，见 [storage-layer.md](storage-layer.md)） | 断网就读写不了。沙箱**看不到**助手的备忘和记忆，只有助手的读写文件工具能碰 |
| 用户的本地电脑、算力连接器 | 没有 | 做过，2026-12-31 去掉 |
| — | provider 接口（`integrations/provider.py`） | E2B 和 Sprites 共用 `rented.py`，见 [rented-machines.md](rented-machines.md) |
| — | 「云端」端：Fly.io Sprites（[对照](sprites-comparison.md)） | 后端 `.env` 填了 `SPRITES_TOKEN`、云端认它才可选；没填标「未配置」，连不上标「连不上」。机器在跑第一条命令时才建。2026-12-29 在真机和真页面上跑通 |

## 三、规矩

- **按对话选**，存在 `thread_compute`，没有行就是 E2B。面板上点，或让主对话用 `switch_compute` 切。正在回复、停在审批卡上时，面板不许切。没有全局的那份：切这一条，别的对话不变；新对话从 E2B 开始，不沿用别处的选择。
- **面板上的最近命令也按对话**：只列这条对话和它派出去的任务跑过的，别的对话在跑什么不会混进来。VM 睡没睡、文件层连没连是大家共用的实况，不分对话。
- **派出去的任务在登记时定死**（`provenance.compute`），主对话之后再切不影响它。任务自己不能切。
- **互相独立，不同步。** 各端都从 `/workspace` 开始，各是各的家目录。切换不搬文件，提示词也不许助手替用户搬或凭聊天内容重建。
- **脚本型技能、存档、复制**：沙箱和云端各在自己那台机器上做；E2B 能跑脚本型技能、能存档，不能复制；复制出来的机器跟着原来那一端，换端之后用不了。云端的这些动作单独审批，沙箱里批过的不算数。HatchOS（Sprites）能存档、能退回，不能复制。
- **找记忆**：选了 HatchOS（Sprites）就叫醒那台，用它里面的索引；选别的端用 HatchOS VM 的索引，它睡着就不叫醒，改为直接翻文件。
- **没配好的端**不能选；已经选了又失效，就报错，不换到别的端。
- **家目录不属于任何一端**，在哪一端都由后台直接读写。

## 四、审批与审计

都走同一条链：等级 → 审批卡 → 审计。批文按「端 + 命令」认，在一端批过的，到另一端要重新批。

`vm_audit` 的 `backend` 和 `env` 写明在哪一端；拦在闸门那步的没有进执行层，记在 `loop_events` 的 `tool_gated`，同样带 `env`。

## 五、测试

`agent-backend/tests/compute_tests.py`、`cloud_tests.py`、`microvm_tests.py`（离线）、`db_tests.py` 的「算力端」一段（真库）；界面上是电池 B23、B25、B28。
四个端同一套真机检查：`agent-backend/.venv/bin/python tools/machine_check.py`，约一分钟。改了任何一家的实现都要跑；会让机器睡一次、留底再退回，别在有任务跑着时用。
