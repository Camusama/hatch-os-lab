# Skill 是怎么执行的：要进 Box 吗？要先启动 VM 吗？

> 2026-12-30 补：脚本型技能的文件也搬到了 R2：沙箱睡着时能看、能改、能新建，**跑**的时候才叫醒它。工具 `read_home_file` / `write_home_file` 换成了 `read_file` / `write_file` / `edit_file` / `list_files` / `delete_file`，写入立刻落盘。检查点见 [storage-layer.md](storage-layer.md)。

> **「/」菜单分两组（2026-12-30）**：说明书的开头写了 `machine: none` 的，进「不唤醒 VM」那组。这不只是标签：那一轮后台只给助手读存储的几个工具（`agent/nodes/quiet_turn.py`），没有跑命令的，所以机器一定不醒。脚本型的在「会唤醒 VM」那组。实测：整台计算 VM 睡着时跑 `/progress-check`，读完 12 个文件的进度，VM 没醒。例子在 `examples/home-skills/`。

> 结论先行：**两种 skill、两条执行路，都不需要「先启动 VM」。**
> 指令型 skill 由编排层（VM 外）直接读进上下文执行；脚本型 skill
> 在独立的 sandbox box 里执行。VM（runtime cell）不是 skill 的
> 执行场所——它是 peer 侧的可信端点（审查员住在里面）。下文均为
> 本项目现网实现，JSON 都是实测抓的原文。

## 先厘清：sandbox 和 runtime cell 是平级邻居，谁也不在谁里面

容易误会的地方在「VM」这个词。原图里，一台用户 VM 内部按信任
切成多个 cell：runtime cell（可信）、peer cell（低信任）、以及
跑不可信代码的执行环境——它们是同一层级的隔离舱，sandbox 不是
runtime 的组成部分，就像 peer cell 不是 runtime 的一部分。

本项目的实现把这排 cell 摊平成了 Colima 里一排平级容器：
runtime-cell、sandbox、fileserver、sentinel、edge、peer 各是
一个独立容器、各自的网络区。所以本文说的「VM 关」准确讲是
**runtime-cell 这一个容器停了**，sandbox 作为邻居当然不受影响。
真正的「整台 VM 没了」对应把整排容器（或 Colima 本身）停掉——
那时 sandbox 也停，但编排层、Supabase、家目录都在外面，VM
重建后接着跑（M7 演练验的就是这一档）。

## 一、指令型 skill（SKILL.md）：编排层直读，不进 box、不启 VM

家目录里放一份 SKILL.md，主 agent 用 `load_skill` 工具经文件
服务的只读 API 把它读进上下文，然后**照着指令做**——执行者是
编排层的 agent 本人，没有任何代码在任何容器里跑。这正是真
Muse 加载 skill 的方式（指令注入），也是 OpenMausBot 里 bot
读自己 memory/skills 的形态。

> 2026-12-28 起，家目录里的 `weather-brief` 已改成取真实天气：由后端进程用 `fetch_url` 直接取，
> 仍然不进 box、不启 VM。现在的原文见 `tools/evidence/battery-v5-20261228/b16-SKILL-after.md`；
> 下面是 2026-12-25 的旧版，留作当时实测的记录。

家目录里的真实实例（`skills/weather-brief/SKILL.md`）：

```markdown
# 天气简报（指令型技能示例）

被要求做天气简报时，严格按这个格式回答，不要调用任何工具取数；
若没有真实数据，就用示例数据并明确标注「示例」：

- 第一行必须以「天气简报：」开头
- 第二行给出地点与体感温度
- 最后一行固定为「洗车指数请结合降雨概率判断。」
```

实测（2026-12-25，runtime-cell 停机状态下）：agent 经
`load_skill("weather-brief")` 读到上文，按它的格式作答；
又经 `read_home_file("memory/notes.md")` 读出备忘原文：

```text
# 备忘

演练暗号词是：蓝色月亮。
```

## 二、脚本型 skill（.py）：在 box 里执行，同样不启 VM

`save_skill` 把脚本存进沙箱的技能库，`run_skill` / 斜杠命令
（/weather、/fx 等）经 edge → sentinel（PG 策略授权）→ sandbox
守护进程，在隔离 box 里跑：能用 apt、pip 装软件，自带工具在只读的工具盘上，无凭据、家目录不在里面、
出网只能过 egress gate。sandbox 是与 VM 平级的独立服务，
runtime cell 关着它照样工作。

技能库的真实列表（GET /sandbox/skills 的原文节选）：

```json
{"skills": [{"name": "fetch", "bytes": 1536}, {"name": "fx", "bytes": 820},
            {"name": "hf_info", "bytes": 874}, {"name": "hf_tokenize", "bytes": 887},
            {"name": "sha256", "bytes": 254}, {"name": "uuid", "bytes": 100},
            {"name": "weather", "bytes": 1180}]}
```

执行日志的真实一条（sandbox journal；当时 runtime-cell 停机，
agent 先试 curl 发现 box 里没有、改用 wget，经出口门拿到天气）：

```json
{"ts": 1798260565.68, "label": "if command -v wget … wttr.in/Bellevue?format=3 …",
 "session": "main", "exit": 0, "ms": 846, "out_len": 27,
 "preview": "[wget]\nBellevue: 🌤️  +37°F\n"}
```

## 三、那 VM（runtime cell）在 skill 里扮演什么？

不扮演执行者。它是**可信端点**：审查员（reviewer）住在里面，
peer 对外发消息的 propose 审查链要过它。所以能力随 VM 开关的
变化只发生在一个地方：

| 能力 | runtime cell 停 | runtime cell 开 |
|---|---|---|
| load_skill 读指令型 skill | ✓ | ✓ |
| read_home_file 读家目录 | ✓ | ✓ |
| write_home_file 写家目录 | ✓（暂存，VM 回来落盘） | ✓（随即落盘） |
| sandbox 脚本型 skill / 斜杠命令 | ✓ | ✓ |
| ask_peer 问答（edge↔peer 加密通道） | ✓ | ✓ |
| message_peer 发消息（需审查员审查） | ✗ 审查链断 | ✓ |

## 四、和 OpenMausBot 的对应

它的 skill 是 bot 数据根里的一份文件，harness 读了之后在
bubblewrap box 里跑 bot 的 CLI——单机形态下「读」和「跑」挤在
一个进程域里。映射成云形态后自然分开：**读**归编排层（指令型，
直读存储服务），**跑**归执行面（脚本型，进 box），VM 只管它
那份可信端点的事。这也是原图的分工：编排层永远在线，执行端
按需在场。

## 五、检查点与回滚（2026-12-26，Sprites 对照）

「状态在外面 + 黄金镜像重建」保证的是环境丢了能重来，不能让环境
**回到某个时间点**。学 Sprites 的 checkpoint create / restore，给两个
环境各加了一套版本化检查点：

| | sandbox | home（家目录） |
|---|---|---|
| 打包范围 | `/workspace` + `/skills`（含 `.outputs`、HF 缓存） | `/export/home`，只排除 VM 心跳 `.vm-alive` |
| 存放 | 卷 `checkpoints_data`，沙箱内 `/checkpoints` | 卷 `home_checkpoints`，挂 `/export/.checkpoints`，在 NFS 导出根之外，VM 看不见 |
| 恢复时停什么 | 杀掉守护进程以外的所有进程、清空会话表；期间新请求回 409 | 冻结 NFS 服务进程，VM 的读写原地等待（hard 挂载）；暂存 applier 同时让位 |
| 不受影响 | 其他 cell、家目录 | 其他 cell、沙箱；暂存区里已落盘的记录不动，还在排队的作废（见下） |

- 路由：edge 的 `/sandbox/checkpoints*`、`/home/checkpoints*`（要主 agent
  口令）→ sentinel 的 `{sandbox,home}_checkpoint_{create,list,restore,delete}`
  八个动作（只授给 main-agent）→ 沙箱守护进程 / 家目录 API。
- 主 agent 工具：`create_checkpoint`、`list_checkpoints`、`restore_checkpoint`。
  恢复是破坏性操作，走审批闸门：ask 档弹卡，approve-for-me 直接执行。
  删除只有 API，没有给 agent 工具。
- 恢复前先把归档从头到尾读一遍（含 gzip 校验），坏归档在清空目录
  之前就会被拒绝。清空之后若解包失败（如磁盘写满），环境会停在不完整
  状态，要重新恢复一次：恢复不是原子的。

- 家目录检查点与写暂存队列的竞态（2026-12-26 验收发现，已修）：原先 create
  会漏掉已回 202 但未落盘的写，restore 之前排队的写又会在恢复之后落盘、
  把回滚改回去。现在 create 先排空队列再打包，最多等 30 秒，排不空（如 VM
  离线）回 409、不建检查点；restore 先把所有 pending 标成 `superseded`
  （永不落盘，`GET /staged` 可见）再换内容；恢复进行中到达的写排到恢复
  完成之后入队，按新内容落盘。编号不存在或归档损坏时恢复不会开始，
  排队的写也不作废。

真实元数据（2026-12-26 验收时建的两份）：

```json
{"id": "20261226-202102-3672bb", "target": "sandbox", "name": "acceptance-sandbox",
 "created_at": "2026-12-26T20:21:02Z", "size_bytes": 3442, "files": 11}
{"id": "20261226-202108-0a782d", "target": "home", "name": "acceptance-home",
 "created_at": "2026-12-26T20:21:08Z", "size_bytes": 11810, "files": 43}
```

`files` 是归档里的非目录条目数（符号链接也算）。

**和 Sprites 块级快照的差别**（这里是容器形态下的等价物，不冒充）：

- 每次都是全量 tar，耗时与占用随文件量增长；没有写时复制，也不去重。
- 只覆盖上面列出的目录，不是整个文件系统；镜像里的内容靠黄金镜像。
- 不含内存和进程；沙箱恢复后会话要重开。
- 建检查点时不停机，正在写的文件可能只存进一半；要严格一致就先停活动。
- 沙箱的检查点卷挂在沙箱自己里面，沙箱里的代码能改、能删它：
  它防的是误操作，不防恶意代码。家目录的检查点沙箱和 VM 都够不着。
- 没有自动过期和数量上限，用 DELETE 手动清。

运维注意：重建 fileserver 容器会换 IP，runtime-cell 的 NFS 硬挂载会卡死，
要跟着 `docker compose up -d --no-deps --force-recreate runtime-cell`。
