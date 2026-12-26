# Skill 是怎么执行的：要进 Box 吗？要先启动 VM 吗？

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
守护进程，在隔离 box 里跑：只读根、无凭据、家目录不在里面、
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
