# Super Agent 派子对话：这一要素我们有没有

> 2026-12-30 补：`read_home_file` / `write_home_file` 已换成 `read_file` / `write_file` / `edit_file` / `list_files` / `delete_file`，下文的旧名字是当时的记录。写入立刻落盘，只有存文件的盘没挂上时才排队。

> **状态更新（2026-12-25 晚）：已按本文第三节的设计实现并实测
> 通过**——主对话可并行派多个子对话、可用 Custom Agent 人格、
> 子对话独立多步执行后回报登记表、主对话收回报汇总。实测记录
> 见文末。下文保留盘点与设计原文，读时以本节为准。
>
> 背景：这是 OpenMausBot / Grok bot 那一层的 agent 产品要素，
> 不在原图 15 要素里（原图的 peer 是「别人的 agent」，不是
> 「我的子对话」）。

> 2026-12-28 补：`graph.py` 已拆开，只剩装配。下文写的 `graph.py` 函数是当时的位置，现在在哪看 `agent-backend/README.md` 的文件表。

## 一、这一要素是什么

主对话（Super Agent）在对话进行中，能把子任务**派给子对话**：

- 子对话有自己独立的上下文（thread），不污染主对话的上下文；
- 子对话是完整的 agent：能多步调工具、自己往下推进，不是一问
  一答的函数调用；
- 异步：主对话派完可以继续聊别的，子对话跑完把结果**回报**
  主对话；可以同时派多个、可以中途追问进度、可以取消；
- OpenMausBot 的形态是多 bot：每个 bot 有自己的工作区与进程，
  主 bot 把活分给其他 bot 并行干、各自跑完回报——单机上是
  多进程，映射到云形态就是多 thread / 多副本。

## 二、我们现状（2026-12-25 实测盘点）

| 擦边能力 | 实情 |
|---|---|
| `ask_peer` 问 peer cell | **同步一问一答**，且对端不是完整 agent：peer 经 sentinel 调 hostsvc 的模拟推理作答，没有自己的工具循环与上下文连续性。这是「问邻居」，不是「派子对话」 |
| 语音快脑 `consult_slow_brain` | **真实的异步委派**：派活 → 先垫话 → 结果回来主动播报。但方向是快脑**向上**委派给主 agent，不是主 agent 向下派子对话 |
| 编排层 thread 机制 | 基础设施齐了：PG checkpoint 支持任意多 thread 并行存在、任意副本接手——缺的只是「派」这个动作本身 |
| 主 agent 的工具表（实测） | check_order / ask_peer / message_peer / sandbox_exec / save_skill / run_skill / list_skills / voice_agent / load_skill / read_home_file / write_home_file——**没有 spawn 类工具** |

所以缺口很具体：主 agent 不能在对话中新建一条子 thread、
给它一个多步任务、让它异步跑完再把结果送回主对话。

## 三、按云形态补齐的设计

复用现成件（checkpoint、sentinel 审批、PG 状态库都在），
只需三件新东西：

**① 一个工具**：`spawn_subconversation(task, brief)`——主 agent
调用后立即返回子对话 id，不阻塞主对话；另配
`check_subconversations()` 让主 agent（和用户在设置页）看
每个子对话的状态与结果摘要。

**② 一张登记表**（放同一个托管 PG，结构示意）：

```json
{"id": "sub-01a2b0c1", "parent_thread_id": "01a2af87-…",
 "child_thread_id": "01a2b0c1-…", "task": "把这三家店的退货政策查清并对比",
 "status": "running | done | failed | cancelled",
 "result_summary": null, "created_at": "…", "finished_at": null}
```

**③ 一条回报通道**：子 thread 跑完，把结果摘要写入登记表；
主对话在下一轮开始时先收一遍已完成的回报（有新回报就注入
上下文，像收到下属汇报）；急件可走 interrupt 唤醒。子对话
的权限边界：工具集继承主 agent，但一切对外动作照样过
sentinel 与审批卡；**子派子默认禁止**（深度 = 1），防失控
扇出；并发上限（如同时 ≤ 4 条）写进登记表的准入检查。

```text
主对话 ──spawn──→ 登记表（PG）──→ 任一编排副本拉起子 thread
  ↑                                    │ 多步执行（工具/checkpoint 照常）
  └──下一轮注入回报摘要 ←── 子 thread 写回 status=done + result_summary
```

与 OpenMausBot 的对应：它的「bot 工作区」= 我们的子 thread
（独立上下文 + 可选的家目录子目录），它的「bot 间消息」=
我们的登记表 + 回报注入，它的「主 bot」= 主对话。单机多进程
换成云端多 thread 多副本，语义一一对应。

## 四、实现与实测（2026-12-25 晚）

落地件（agent-backend `graph.py` + Supabase）：

- 工具 ×3：`spawn_subconversation(task, agent="")`（立即返回、
  后台线程经 LB 拉起子 thread，任一副本执行）、
  `check_subconversations()`、`list_custom_agents()`；
- 登记表 `subconversations` 已建，深度 = 1 与并行 ≤ 4 都在
  工具里查表执法；
- Custom Agent = 家目录 `agents/<name>/AGENT.md`（name /
  description / `---` / 人格指令），派出时注入子对话开头。
  已预置两个：`researcher`（查证型）、`summarizer`（摘要型）。

实测一：主对话并行派两个子对话——默认 agent 查 Bellevue 天气
（回报 37°F、wttr.in，还如实标注第二来源被出口门 403）、
researcher 查汇率。实测二（修复后重派 researcher）：登记表
真实行节选：

```json
{"id": "sub-2aaac1a4", "parent_thread_id": "01a2b0ee-…",
 "child_thread_id": "01a2b0ef-…", "agent_name": "researcher",
 "status": "done",
 "result_summary": "**1 美元 = 6.6791 人民币**，这是接口目前给出的最新值，但汇率日期是 2026-12-24……来源是沙箱技能 fx.py，它调用 Frankfurter 公开接口（api.frankfurter.dev），数据为欧洲央行参考汇率。"}
```

实测中修掉的三个真问题：① 模型偶发给 run_skill 传冗余参数
（v__args）会打死整个 run——执行类工具已加吸收参数；
② 子对话无文字回报时原先会标 done + 空——已改为如实标
failed 并带回中断点；③ fx 技能的数据源域名换代
（frankfurter.app → .dev）而出口门白名单没跟上、且技能以
无扩展名存入时会被当 shell 执行——白名单已补、技能已按
`.py` 名重存。

已知限制（如实）：子对话的执行线程挂在某个副本进程里，
该副本中途死亡会让登记行停在 running（生产形态应改成
队列 + 独立 worker）；Custom Agent 的工具子集目前是人格
指令层面的约定（软约束），硬隔离要给每个 agent 编译独立
graph 变体，未做。

## 五、Fork 独立沙箱（2026-12-26）

子对话原先都在同一个主沙箱里干活，会互相踩文件。现在可以从一个
sandbox 检查点（或主沙箱当前的文件）克隆出一套独立环境，让子对话
在里面执行。

**用法**：`fork_sandbox(name, from_checkpoint="")` 返回 fork id →
`sandbox_exec` / `run_skill` 传 `env="fork-<id>"`，或派子对话时传
`sandbox_env="fork-<id>"` → 用完 `drop_fork(fork_id)`。`list_forks()` 看清单。

**一个 fork 有什么**：容器 `hatch-sandbox-<id>`（网络别名
`sandbox-<id>`）+ 两个卷 `fork-<id>-ws`、`fork-<id>-skills`。

**边界：compose 只管常驻 fleet，fork 不进 compose。** 它是动态资源，
由编排层在宿主机上用 docker CLI 起停，登记在 `forks` 表。容器参数在
建的时候从 `docker compose config sandbox` 读出来翻译，不另存一份；
compose 里加了翻译不了的字段，fork 会报错，不会悄悄少一条隔离设置。
两个后果：`docker compose down` 不会带走 fork，还会因为它占着
sandboxzone 而删不掉这张网，先 drop；重建 sandbox 镜像不影响已有的 fork。

**流量与治理不变**：

```text
工具 → edge /sandbox/exec?env=fork-<id> → sentinel 查 forks 表 → sandbox-<id>:8009
```

- 不带 env = main，原有调用方不用改。
- sentinel 每次现查 forks 表，只放行 `status='running'`；其余 403
  `denied_env`，审计记 `DENY-env`。库连不上则 502，不放行。
- `sandbox_*` 的审计行都带 `env` 字段。
- 审批内容带环境前缀，如 `[env=main] echo hi`：在主沙箱批过的命令，
  换到 fork 要重新批。**加前缀之前批过的命令会再弹一次卡。**
- 检查点动作只对主沙箱有效；fork 也不挂检查点卷。

**fork 与主沙箱同在一张网上**，所以隔离还靠两处来源检查：沙箱守护
进程只接受 sentinel 的连接；sentinel 拒绝整个 sandboxzone 网段发起的
请求（以前只认主沙箱一个 IP，fork 会漏过去）。

**与 Sprites Fork 的对应**：

| | Sprites | 这里 |
|---|---|---|
| 复制什么 | 磁盘 + 配置 | 两个卷的文件 + compose 里的容器定义 |
| 内存与进程 | 不复制 | 不复制 |
| 怎么复制 | 块级 | 逐文件全量拷贝，耗时随文件量增长 |
| 隔离 | 独立 microVM | 独立容器，共用宿主机内核与 sandboxzone 网络 |

**已知限制**：

- fork 不休眠、没有数量上限，忘了 drop 就一直占资源（每个上限 512 MiB 内存）。
- 子对话用哪个环境是写进它第一条消息的指令，不是硬约束：它漏传 env
  就会落到主沙箱。
- 来源检查只保护守护进程。沙箱里的代码自己监听的端口，同网的其他沙箱连得到。
- 从「当前状态」克隆时主沙箱可能正在写文件，要一致的内容请先停下手头的活，
  或从检查点 fork。

真实 forks 行（验收时抓取，先 running 后 dropped，此处为终态）：

```json
{"id":"fork-6e3c07c2","name":"accept-c","from_checkpoint":"20261227-042828-18624f","container":"hatch-sandbox-6e3c07c2","ws_volume":"fork-6e3c07c2-ws","skills_volume":"fork-6e3c07c2-skills","status":"dropped","created_by_thread":"01a2b5c1-b8da-75c5-825e-5a3b1dcf25f0","created_at":"2026-12-27T04:28:35.811319+00:00","dropped_at":"2026-12-27T04:29:18.959429+00:00"}
```
