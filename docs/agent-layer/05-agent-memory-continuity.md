# 05 · Agent 记忆与连续性：每个 agent 有自己的地盘和一生

> 2026-12-30 补：`read_home_file` / `write_home_file` 已换成 `read_file` / `write_file` / `edit_file` / `list_files` / `delete_file`，下文的旧名字是当时的记录。写入立刻落盘，只有存文件的盘没挂上时才排队。

> 2026-12-28 补：`graph.py` 已拆开，只剩装配。下文写的 `graph.py` 函数是当时的位置，现在在哪看 `agent-backend/README.md` 的文件表。

## OpenMausBot 是怎么做的

它的每个 bot 在数据根（`~/.openmausbot`）里有一块**自己的
地盘**，bot 的「一生」就长在这块地里：

- **目录结构**：`workspaces/<bot>/` 装这个 bot 的常驻指令
  （`SOUL.md`——它是谁、怎么做事，每轮都读）、**带全部修订
  历史的 skills**、记忆文件、对话文件夹；另外
  `task-workspaces/<bot>/<thread>/` 是它每条对话的工作夹。
  程序本体可以随便升级重装，地盘原样不动。
- **连续性（continuity）**：bot 跨会话、跨重启是同一个 bot，
  靠的就是这块地：新 thread 开起来先读 SOUL 与记忆，知道
  自己是谁、以前干过什么、主人交代过什么。还有专门的记忆
  模型（ACP memory model）规定什么进记忆、怎么组织。
- **与审批的配套**：正因为地盘是它自己的，读自有文件才
  「永不问」（见 04 篇）——目录边界就是信任边界。
- **电脑不在时**：地盘在服务端有副本（lent copies），读走
  副本、写先暂存，电脑回来再对账——地盘的权威性始终在
  服务端一侧定义清楚。

## 我们的现状

家目录里只有一份全局 `memory/notes.md`、一堆全局 skills，
和每个 custom agent 一张 `AGENT.md`。没有 per-agent 的目录：
researcher 没有自己的记忆，它每次被派出去都是「失忆上岗」，
上次查过的东西下次从零开始；skills 覆盖即丢历史；子对话的
产物（查证过程、中间文件）随 thread 结束就散了，只剩登记
表里 2000 字的摘要。

## 按层映射到我们这里

家目录本来就是独立文件服务（NFS + API 双脸），地盘直接
长在家目录里，VM 在不在都能读写——这正是我们形态的优势，
照它的布局落：

```text
~/（家目录根）
├─ agents/<name>/
│   ├─ AGENT.md        常驻指令（= 它的 SOUL.md 位置）
│   ├─ memory/         这个 agent 的长期记忆（notes.md 起步）
│   ├─ skills/         这个 agent 私有的技能（带 revisions/）
│   └─ threads/<child_thread_id>/   每次被派出的工作夹：
│        summary.md（完整回报）+ 产物文件
├─ skills/             全局技能（现有，补 revisions/）
└─ memory/             主 agent（= 用户本人对话）的记忆（现有）
```

| 层 | 做什么 |
|---|---|
| 存储层（家目录服务） | 目录布局如上；save_skill 改为写新修订（`revisions/<时间戳>.md` + 当前版），旧版永不覆盖 |
| 编排层 | 子对话开工前，执行器把该 agent 的 AGENT.md + memory/notes.md 一并注入（现在只注入 AGENT.md）；收工后把完整回报与产物清单写回它自己的 threads/<id>/ |
| agent 层 | 主 agent 的 spawn/check 输出里带上工作夹路径；agent 可以用 read_home_file 翻自己下属以前的工作夹——经验开始复利 |

## 实现步骤

1. 家目录建布局，两个预置 agent 的 AGENT.md 原地不动，
   各补 memory/ 与 skills/ 空目录和一份 memory/notes.md
   种子（写明「暂无记录」）。
2. graph.py：`_load_custom_agent` 扩展为读 AGENT.md +
   memory/notes.md 合并注入；`_run_child` 收尾时把完整
   result（不截断）写 threads/<child_id>/summary.md，
   登记表里只存摘要 + 路径。
3. save_skill 落修订制：家目录 API 的 /write 本来就支持
   任意路径，先在工具层实现「先写 revisions/ 再写当前版」
   两步（VM 关时自动走 staged write，已有机制）。
4. check_subconversations 的回报行尾附工作夹路径。

## 验收

- 派 researcher 查汇率，两小时后再派它查欧元：第二次的
  子对话上下文里能看到它自己 memory 里第一次的汇率记录
  （注入实测——让它在回报里引用上次数字）；
- 改一次 weather 技能，revisions/ 里出现新旧两版，当前版
  是新版；
- 子对话的工作夹里有完整 summary.md，登记表摘要与它是
  同一份内容的截断版；
- runtime cell 停着时，主 agent 照样能读 researcher 的
  memory（编排层直读，不经 VM）。

## 实现状态（2026-12-25 夜，已落地并实测）

- 家目录布局已落：agents/researcher 与 agents/summarizer 各有
  memory/notes.md（种子）、skills/、threads/；子对话开工时
  AGENT.md 与 memory/notes.md 合并注入（上限 1500 字）。
- 连续性实测（全链）：第一个 researcher 子对话查到
  USD/CNY 中间价 6.7004（CFETS，2026-12-25）并写回自己的
  memory/notes.md；随后派出的第二个 researcher 子对话被
  明确要求「只按记忆回答、不许重查」，它答出了 6.7004、
  日期与来源，并注明「直接取自长期记忆」——记忆跨子对话
  复利成立。
- 工作夹实测：每次子对话收尾把完整回报写到
  agents/<agent>/threads/<child_thread_id>/summary.md，
  agents/researcher/threads/ 下已有多个实测目录；默认 agent
  的工作夹落在 agents/_default/（系统目录，名册已跳过它）。
- save_skill 已改修订制：实测存 hello.py 后，家目录
  skills/hello/revisions/20261225-230418-hello.py 与
  current 各一份，沙箱里的执行副本照旧。
- 已知简化：记忆注入是整份 notes 截断注入，没有做检索或
  分层；agent 自己写记忆靠任务里交代（write_home_file），
  还没有「收尾自动沉淀记忆」的固定动作。

## 常驻队友名册（2026-12-26，已落地并实测）

具名 agent 现在是常驻队友：每次派发都发进它自己的同一条 thread，
名册在 PG 的 `teammates` 表（agent_name / thread_id / task_count /
updated_at）。默认 agent（agent=""）仍是一次性 thread，不进名册。
每次派发照旧在 subconversations 里单独记一行，child_thread_id 是
那条常驻 thread。

**两条连续性通道**：

| | 常驻 thread | 记忆文件 memory/notes.md |
|---|---|---|
| 存什么 | 以前任务的完整轮次，自动带上 | agent 主动写下的结论 |
| 活多久 | 到轮换或 reset 为止 | 一直在，跨 thread |
| 适合 | 接着上一个任务往下做 | 值得长期留的事实与方法 |

thread 会被换掉，所以要长期留的东西仍须写进记忆文件。每次派发
都会重新注入 AGENT.md 与最新的 notes.md。

**规则**：

- 轮换：派发时常驻 thread 超过 80 条消息，就换新 thread、更新
  名册，并在该行 provenance 记 `"rotated": true`。
- 排队：同一队友的多个任务按登记顺序一个个跑，等待时 progress
  显示「排队中：等 sub-… 完成」。要并行请派给不同的队友或默认
  agent。
- 叫停：只停当前 run，不删 thread。停在工具调用中途时，下次派发
  前会给没有结果的调用补一条说明，否则消息历史不合法、续不上。
  排队中被叫停的任务不会开跑，该行 child_thread_id 置空。
- 待批卡：thread 上有未处理的审批卡时，新派发会失败并说明原因，
  不会把卡冲掉；处理掉卡或 reset 之后再派。
- 审批等级按派发隔离：run 只认自己那行登记的等级；它在任务里调
  set_thread_level 也只改这一次，不会留给下一个父对话的任务。
- 回报存档改为 threads/<thread_id>/summary-<sub_id>.md，免得同一
  thread 的多次回报互相覆盖（一次性 thread 仍是 summary.md）。
- 工具：`list_teammates()` 看名册；`reset_teammate(name)` 清掉
  映射，老 thread 不删，累计任务数保留。

**实测**：

- 派 researcher 记「紫色河马 42」并要求不写文件；第二次派发在同一
  thread（01a2b184-ae0a-…）答出暗号，并说明依据是对话上文。
  notes.md 前后逐字节相同。
- reset 后再问，新 thread（01a2b186-0eec-…）答「我不知道这个暗号」。
- 重启整个集群后再派 researcher，仍在同一 thread 答出重启前任务的
  输出（par）。
- 把 summarizer 的 thread 填到 81 条再派：换了新 thread，
  provenance 带 rotated（sub-bd3c35c1）。
- 对正在跑工具的任务叫停（sub-85453b07），排在它后面的任务
  （sub-90c74178）随后在同一 thread 正常完成，并答出被停任务里
  给的暗号。
- wake 在常驻 thread 上照常注入父对话（sub-1ec39f3e）；它的父对话
  是 sealed，同一 thread 上一次派发是 approve-for-me，它读到的
  等级是 sealed。

## 附：真实 JSON 实例

发生轮换的那行的 provenance（sub-bd3c35c1）：

```json
{"rotated": true, "agent_name": "summarizer", "decided_by": "user", "task_sha256": "3cbf11322e18d156f92652fcc68827016cbf90caacf02f821b5aa7b275c3eece", "parent_thread_id": "01a2b189-5f71-717e-9cb6-c648ce4b36dc"}
```

家目录 API 列 researcher 的工作夹（原样返回）：

```json
{"path": "agents/researcher/threads", "entries": [".keep", "01a2b11a-3282-764a-bef6-e2158630556a/", "01a2b11a-7042-75a9-844d-58f0ccc1fc19/", "01a2b11a-a2f7-75e7-a440-d0a85a6d11e1/", "01a2b11a-d9a5-715f-a7be-8a76e308ac7f/", "01a2b11a-f8de-724b-91f6-b31104a17258/", "01a2b11b-3e59-7068-87cd-c7bafd1c143e/", "01a2b11e-e02e-73ea-9bc1-1304a64c7a8d/", "01a2b11f-3873-71e2-b046-a7afce4027b7/", "01a2b11f-a8b6-7459-887b-cd2ef605b4f3/"]}
```

其中一个工作夹里的 summary.md（节选，是文件原文不是 JSON）：
这是最早一次汇率子对话的回报——当时出口白名单还没放行
frankfurter.dev，它如实报了失败，后来放行后才查成（见实现
状态里的 6.7004）。失败的回报也照样归档，这正是工作夹的意义：

```text
# 子对话回报 sub-111ca0ba
- agent：researcher
- 状态：done
- 任务：查今天（2026-12-25）美元兑人民币（USD/CNY）汇率。……

**结论：没查到。今天（2026-12-25）和最近一个交易日的 USD/CNY 报价都没拿到，所以我不给数值。**
依据：沙箱的出口代理对 7 个来源全部返回 403 Forbidden，包括 Frankfurter……
建议在沙箱出口放行 api.frankfurter.dev 后重跑 fx.py USD CNY……
```
