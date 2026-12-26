# 05 · Agent 记忆与连续性：每个 agent 有自己的地盘和一生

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

## 附：真实 JSON 实例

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
