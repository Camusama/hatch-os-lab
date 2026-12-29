# hatch-os-lab 分层审计

- 日期：2026-12-28；基线：`b072057`；只审不改，本单只新增这份报告。
- 路径简写：`agent/x.py` = `agent-backend/src/agent/x.py`；`voice/`、`tests/` 在 `agent-backend/` 下；`ui/` = `agent-chat-ui/src/`；仓库根目录那个同名的早期 `agent/` 一律写成 `<根>/agent/`。
- 方法：通读后端、前端路由与 provider、语音、边车的代码；用 AST 算 import 环和闸门覆盖；对容器只做了 `docker ps / inspect`（钉 `~/.colima-hatch`）。
- 标「实验」的结论，是在仓库外的临时目录里加载真实源码跑出来的，不连库、不碰容器。其余是读代码得出的。
- 没覆盖：`livedisk/` 是禁区，没有打开，只当作 FS 层下面的黑盒。没跑现有测试，没做线上点验。前端展示组件只查了依赖方向和取数点，没有逐行审。

## 总评

**进程之间的分层是科学的，后端进程内部的分层不科学。**

- 进程边界清楚：浏览器不直查业务库；沙箱只认 sentinel；凭证明文只到登录代理；R2 只有文件服务碰。
- 问题集中在 `agent/graph.py` 和 `agent/hub.py`。前者把工具、审批、派单、定时任务、协调器放在一个 2338 行的文件里；后者把 HTTP 接口、业务和 SQL 放在一起，还被更底层的模块反过来引用。

| | 哪层 | 理由 |
|---|---|---|
| 最干净 | 凭证边车 `authd` + `loginagent` | 加密、存储、规则、HTTP 四块分开；使用面和写入面是两个端口、两套口令；判定函数不碰 HTTP。 |
| 最乱 | 后端编排与工具层（`graph.py`） | 28 个工具、76 处 SQL 执行、审批裁决、子对话状态机和常驻协调器同处一个文件，import 它就会起后台线程。 |

用户问的三点：

1. **agent 那条线干净吗？** 一半。循环与引擎（`loop_omb.py`、`engines.py`）干净，换引擎不用动业务；工具层不干净。
2. **纯逻辑都归在一起吗？** 没有。`dispatch`、`deny_ledger`、`fold_point`、`pace.decide`、`vm_state` 已经抽成纯函数或近似纯函数；最要紧的审批裁决、fork 限额、子对话终态判定还和读写库揉在一起。
3. **API 层和下面分得清吗？** `/hub/*` 的处理函数大多很薄，但和业务同住一个文件。前端的 `/api/system` 和 `/api/approval-levels` 越了层，直接跑 docker 和 Python 脚本。

结构性问题 13 个，小瑕疵 12 个，风格 4 个。

## 1. 实际的层

```
浏览器  ui/components + ui/providers
  │  只连本站 /api/*；登录页另连 Supabase Auth
  ▼
前端服务端  ui/proxy.ts（登录门）→ ui/app/api/*
  ├─ /api/hub/*、/api/[..._path] ───────────► 编排服务 :2024
  ├─ /api/system、/api/skills ──────────────► edge；system 另连控制面、docker、/tmp 日志、账本文件
  ├─ /api/system、/api/approval-levels ─────► 起 Python 脚本 ──► Supabase        （越层，S4）
  ├─ /api/vault ────────────────────────────► authd 写入面
  └─ /api/voice ────────────────────────────► 语音服务 :8091
  ▼
编排服务（Caddy → 4 个副本，每个副本都含下面全部）
  ├─ 接入     auth.py、thread_owner.py、hub.py 的 _build_app
  ├─ 业务     hub.py（对话 / 任务）、debug_view.py、archinfo.py
  ├─ 循环     engines.py → loop_omb.py → loop_events.py
  ├─ 工具     graph.py 的 28 个 @tool、mcp_tools.py、fetch.py
  ├─ 策略     graph._exec_gate、deny_ledger.py、dispatch.py、decide.py
  ├─ 协调器   graph._warden_*、pace.py、warden_lease.py
  ├─ cell     cells.py（睡 / 醒）
  ├─ provider vmprovider.py（local / vps / sprites）
  └─ 库       db.py（短连接 + RLS）、checkpointer.py
  │                                   │
  │ 命令、peer、检查点                 │ 家目录读写（不经 edge）
  ▼                                   ▼
edge ─► sentinel ─► sandbox / fork   fileserver（homeapi.py）─► livedisk 卷 ─► R2
  │         ├─► hostsvc、authd              └─ r2snap.py ─► R2 快照
  │         └─► runtime-cell（审查）
  ├─► peer-bob / peer-alice ─► sentinel
  └─► authd（签名）；sandbox ─► egress-gate ─► 外网

语音子 agent  voice/bot.py（快脑）─► 编排服务 HTTP（慢脑）；voice/callserver.py（STT / TTS / 外呼）
存储          Supabase：编排服务、sentinel、authd 三方直连；R2：只有文件层；本地：事件 JSONL、authd 卷、sentinel 审计
```

与仓库自述不一致的地方：`agent/vmprovider.py:3-23` 写着三层「硬隔离」，runtime 层「不出现 docker / compose / fly 字样」。实际上 runtime 层就是 `graph.py`，它和 agent 工具是同一个文件，并且知道后端名、容器名和卷名（见 S6）。

## 2. 结构性问题

### S1. `graph.py` 是上帝模块
**证据：** `agent/graph.py` 2338 行，至少装了 8 件事：

| 职责 | 行 |
|---|---|
| edge / 登录代理 / 语音的 HTTP 客户端 | 33-50、81-94、293-304 |
| 沙箱、技能、检查点工具 | 242-490 |
| fork 限额、登记、清理 | 493-730 |
| 家目录客户端与技能说明书解析 | 733-956 |
| 子对话状态机（`_run_child` 一个函数 130 行） | 960-1567 |
| 审批等级与闸门 | 1677-1811 |
| 定时简报 + 协调器 | 1847-2132 |
| 约 75 行系统提示词 + 装配 | 2205-2335 |

函数内的延迟 import 占了 `graph.py` 对内 import 的大半，这是在绕开循环依赖。

**建议：** 按上表拆成 `tools/`、`policy/`、`subagents.py`、`routines.py`、`warden.py`、`prompts.py`，`graph.py` 只留装配。先拆协调器和审批，这两块收益最大。

### S2. import `graph.py` 就会启动协调器
**证据：** `agent/graph.py:2129-2132` 在模块顶层起 `_warden_loop` 线程；`:2338` 在顶层建图并拉 MCP 工具。实验：不带数据库配置 import，日志立刻出现「warden 租约表建不了」。
已有的代价：
- 三个测试和一个演练脚本要先把抢租约的函数换掉才敢 import（`tests/fetch_tests.py:16`、`tests/home_skills_tests.py:58`、`tests/honest_status_tests.py:51`、`tools/cell_sleep_drill.py:13`）。
- `tools/fork_cap_drill.py:7` 没有换掉，跑它就可能抢到线上协调权。
- `agent/cells.py:3` 写明 hub 不能 import graph，「会再起一份协调器」。

**建议：** 把启动移到服务的 lifespan 钩子里，import 不产生副作用。

### S3. 七个模块互相成环，底层反调上层
**证据：** AST 算出一个强连通分量：`hub、cells、pace、archinfo、debug_view、engines、loop_omb`。反向边：
- `agent/cells.py:218,223` → `hub._http`（cell 层调 API 层）
- `agent/pace.py:178-179` → `hub._http`（节奏层调 API 层）
- `agent/debug_view.py:34,112,171` → `hub._http / _pg`
- `agent/loop_omb.py:331` ↔ `agent/engines.py:71,88`
- `agent/graph.py:66,107,125,596,2071`：工具层依赖 API 模块的装饰器和私有函数 `_interrupted`

**建议：** 把 `hub._http`、`_pg`、`ensure_schema` 抽成独立的底层模块（如 `lg_client.py`、`schema.py`）。按依赖图推算，光这一步就能让环只剩 `engines ↔ loop_omb`；再把当前引擎名作为参数传给事件采集器，环就没了。

### S4. 前端 API 路由直接跑命令、间接直查库
**证据：**
- `ui/app/api/system/route.ts:87-95,148-162,200-201`：前端进程执行 `docker compose ps / logs / volume ls`，绕过编排服务和 provider。换到 VPS 或 Sprites 后端时，它有自己的一套落点判断（`:25-31`）。
- `ui/app/api/system/route.ts:117-135`、`ui/app/api/approval-levels/route.ts:16-24`：起后端 venv 的 Python 跑 `tools/*.py`，脚本直连 Supabase。
- `tools/approval_levels.py:13-19`、`tools/pg_thread_stats.py:7-15` 各自解析后端 `.env` 取库连接串，不走 `agent/db.py`，所以也不经过那里的登录者归属隔离（`agent/db.py:10-13`）。
- `tools/approval_levels.py:21-24` 用正则从 `graph.py` 源码里抠 `LEVELS`；S1 一拆它就会坏。
- `ui/app/api/system/route.ts:172-272`：一个 GET 汇总 18 个来源并做业务合并。

**建议：** 在编排服务加 `/hub/system`、`/hub/approval-levels`、`/hub/logs`，前端路由只转发；两个脚本改为调同一套后端函数。

### S5. 「删除对话」有两套，设置页那套漏了规则
**证据：**
- 正规路径 `agent/hub.py:234-280`：保护主对话、先叫停在跑的子任务、级联清任务和线程记录。
- 设置页路径 `ui/app/api/system/route.ts:282-295`（按钮在 `ui/components/settings-panel.tsx:1268-1280`）：直接删编排服务的线程，再起脚本清一行审批等级。它不查是不是主对话，不清 `conversations`、`agent_tasks`、`subconversations`。
- 留下的对话行还会在下次列表时被 `agent/hub.py:150-160,184-185` 重新登记，表现为删掉的对话以空壳回来（读代码推得，没在线上试）。
- 根因是同一资源有两个公开入口：`ui/app/api/[..._path]/route.ts:15-34` 把 LangGraph 原生接口的所有方法都转发，hub 的规则拦不住。

**建议：** 设置页改调 `DELETE /hub/conversations/{id}`；通配转发收成白名单，只放聊天真正用到的路径和方法。

### S6. provider 接口只接了一半，上层仍在按后端名分支
**证据：**
- `agent/graph.py:200,343,393,437,605` 五处判断 `name == "sprites"`；`:208,570,689` 解析或拼 `sprite:` 标记。
- `agent/graph.py:630-631` 自己拼容器名和卷名，注释 `:653-654` 要求与 `agent/vmprovider.py:419-420` 一致，全靠人记。
- 本地执行不走 `provider.exec`，而是 `agent/graph.py:260` 直接调 edge；`agent/vmprovider.py:315-321` 的同名实现只有演练脚本在用，`write_file / read_file / create / list_cells` 也一样。
- 基类有 `fork`，本地实现直接抛错（`agent/vmprovider.py:435-436`），真正用的是接口外的 `fork_machine / destroy_fork`；`containers / read_live / docker_host`（`:106-115`）又把 docker 概念放进了通用接口。

**建议：** 让 `exec / fork / destroy_fork / skills` 都成为接口方法，由 provider 返回不透明句柄；缺的能力用能力声明表达，上层不看后端名。容器查看单独放一个只读接口。

### S7. Sprites 路径绕过 sentinel
**证据：** `agent/graph.py:214-229` 直接 `prov.exec`，不经 edge → sentinel；`docs/vm-provider-layer.md:134` 也承认没有等价审计。于是换一个后端，scope 检查、调用方审批等级、审计三样一起消失，只剩编排层闸门。当前默认是 local，暂不触发。

**建议：** 把「授权 + 审计」做成 provider 之上的固定一步，所有后端都过；sentinel 负责执行面，但不能是唯一实现。

### S8. 审批闸门靠每个工具自己记得调，覆盖不全
**证据：** AST 统计 28 个工具里有 7 个调用 `_exec_gate`：`message_peer、sandbox_exec、run_skill、restore_checkpoint、fork_sandbox、drop_fork、fetch_url`。`agent/graph.py:1776-1778` 对用户的承诺是 `sealed`「一切执行/对外动作一律拒绝」，但下面这些没有过闸：
- `voice_agent`（`:274`）：会对外拨电话
- `write_home_file`（`:937`）、`save_skill`（`:340`）：会写数据。后者经 sentinel 时仍受 `default` 或调用方等级约束，但不认单条对话的等级
- `set_thread_level`（`:1774`）：**被管的一方能改管它的规则**。实验：等级为 `sealed` 时调它设成 `full`，闸门一次都没被问到。现在只靠提示词劝阻（`agent/deny_ledger.py:73`）

`agent/engines.py:48` 却声明 `shared_exec_gate: True`「工具内部都走」。

**建议：** 闸门挪到工具装配处统一套上（`dispatch.guard_tools` 已经是这个做法），每个工具必须声明「只读 / 写 / 对外」，没声明的默认过闸。放宽等级只允许界面操作。

### S9. 审批裁决两处实现，出错时方向相反
**证据：**

| | 编排层 `agent/graph.py` | sentinel `services/sentinel/app.py` |
|---|---|---|
| 库连不上 | 回落 `approve-for-me`，放行（`:1705-1706`） | 等级沿用快照；要现查批文时拒绝（`:419-425`） |
| 不认识的等级 | 放行（`:1743-1770` 只拦 `sealed` 和 `ask`） | 按 `sealed` 处理（`:128-133`） |
| 等级枚举 | `:1677` | `:57` |
| 批文哈希的原文格式 | `:251,368,484` | `:136-149`，注释要求「逐字一致」 |

前两行的编排层行为已用实验确认。两边算哈希的格式没有契约测试（全仓库只有 sentinel 自己引用 `action_content`）。

**建议：** 抽一个无 I/O 的 `policy` 模块：输入「等级、动作、是否已批」，输出裁决；两边共用或共用一份契约测试。统一成查不到就拒绝。

### S10. sentinel 相信请求体里自报的身份
**证据：** `services/sentinel/app.py:459` 从 JSON 里取 `caller`，权限和 `/human-decision`（`:583-590`）都据此判断。唯一的来源检查是排除沙箱网段（`:211-223`）。而 `docker-compose.yml:49` 让 sentinel 与两个 peer 同网，所以 `:585-586` 注释里「peer 自己报这个名字不算数」并不成立。实验：来自非沙箱网段的请求自报主 agent，被接受。
目前 peer 只跑固定代码、不执行模型写的命令，所以这是边界缺陷，不是已发生的问题。`services/edge/app.py:254-261` 已经意识到同类风险并加了口令，但只挡住了 edge 这一个门。

**建议：** 由 sentinel 按来源决定 caller，或让 edge、runtime、各 peer 各持一把口令，忽略请求体里的自报值。

### S11. 纯决策与读写库揉在一起
**证据：**
- `agent/graph.py:1428-1461` `_spawn_refusal`：去重、回环、深度、并发四条规则和 SQL 交织，函数名是「判断」，却会改 `wake_parent`（`:1436-1438`）。
- `agent/graph.py:1296-1425` `_run_child`：终态判定夹在轮询、HTTP、SQL、写文件中间。
- `agent/graph.py:619-644`：fork 限额判定写了两遍，`:539` 还有一处同类判断。
- `agent/hub.py:489-539` 状态推导、`:671-756` 进度推导都在开着的数据库连接里做。
- `services/sentinel/app.py:452-655`：一个 `do_POST` 包了协议、裁决、核销、转发。

仓库里已有好样板：`agent/dispatch.py:120-127` `batch_ready`、`agent/pace.py:101-111` `decide`、`agent/cells.py:131-139` `vm_state`、`agent/loop_omb.py:126-165`。

**建议：** 照样板改成「先查出事实 → 纯函数裁决 → 再写」。优先四个：审批、派单拒绝、fork 限额、子对话终态。

### S12. `hub.py` 把接口、业务、SQL、建表和运维清理放在一起，读接口还会写库
**证据：** `agent/hub.py` 944 行、67 处 SQL 执行：建表 `:52-88`，对话 `:125-323`，任务 `:328-539`，孤儿清理 `:544-624`，进度 `:629-756`，HTTP `:794-944`。
- 处理函数大多只做转换，但 `pace_state`（`:860-884`）直接写 SQL 和业务文案。
- `GET /hub/tasks` → `list_tasks` → `sync_subconversations` 会写库（`:770-771`）；SSE 每个连接每秒跑一遍（`:899-921`），还会对每个在跑的子对话发一次 HTTP（`:507`）。开的页面越多，写得越多。

**建议：** 拆成 `conversations.py`、`tasks.py`、`maintenance.py`、`api.py`；同步改由子对话状态变化时触发，或交给协调器一处做，GET 只读。

### S13. 建表语句分散在四处，靠人保持一致
**证据：** `agent-backend/db/schema.sql`、`services/postgres/10-init.sql`、运行时建表（`agent/hub.py:52-88`、`agent/pace.py:54-64`、`agent/loop_events.py:51-63`、`agent/warden_lease.py:29-39`）、`agent-backend/db/auth-rls.sql`。
- `warden_lease` 有三份；`cell_activity`、`forks`、`approval_levels`、`approved_commands`、`pace_state`、`conversations`、`agent_tasks`、`agent_task_events` 各两份。
- `loop_events` 只在运行时建，`schema.sql` 里没有。
- 运行时建表还逼着 `agent/db.py:27,39-40` 给 DDL 开了「不切角色」的例外。

**建议：** 改成单一迁移目录按序号执行；运行时只检查版本，不建表。

## 3. 跨层直连清单

| # | 谁 → 谁 | 位置 | 判定 |
|---|---|---|---|
| 1 | 前端路由 → docker | `ui/app/api/system/route.ts:87-95,148-162` | 结构性（S4） |
| 2 | 前端路由 → Python 脚本 → Supabase | `ui/app/api/system/route.ts:125-131,290-291`、`ui/app/api/approval-levels/route.ts:18-22` | 结构性（S4） |
| 3 | 前端路由 → LangGraph 原生删除，绕过 hub | `ui/app/api/system/route.ts:283` | 结构性（S5） |
| 4 | 工具 → edge，绕过 provider | `agent/graph.py:260,349,378,401-405,442,666` | 结构性（S6） |
| 5 | 工具 → Sprites，绕过 sentinel | `agent/graph.py:222` | 结构性（S7） |
| 6 | cell / 节奏层 → API 模块 | `agent/cells.py:223`、`agent/pace.py:179` | 结构性（S3） |
| 7 | 工具 → 语音目录的 `.env` 文件 | `agent/graph.py:287` | 小瑕疵（M1） |
| 8 | 后端 → 读 sentinel 容器里的源码找端口 | `agent/archinfo.py:65` | 小瑕疵（M4） |
| 9 | 后端、脚本 → LangGraph 内部检查点表 | `agent/debug_view.py:50-58,76-86,126-129`、`agent/hub.py:297-313`、`tools/pg_thread_stats.py:19-21` | 小瑕疵（M5） |
| 10 | 前端路由 → 账本文件与 `/tmp` 日志 | `ui/app/api/system/route.ts:73-85,214-216` | 小瑕疵（M2） |
| 11 | 编排层 → 文件服务，不经 edge | `agent/graph.py:733-749` | **合理**：设计如此，VM 睡着也能读写 |
| 12 | 协调器 → 库里的 LISTEN 长连接 | `agent/pace.py:136-142` | **合理**：事务池不支持 LISTEN，`agent/db.py:3-8` 有说明 |

没有发现：浏览器直查业务表（前端只用 Supabase 做登录）；工具直接执行 docker；文件层以外的服务碰 R2。

## 4. 小瑕疵

- **M1 语音工具读的是旧路径。** `agent/graph.py:287` 读 `~/agent-backend/voice/.env`，本机已无此目录，异常被 `:290` 吞掉，令牌为空。`voice/callserver.py:47-51,159` 设了令牌就会拒绝，所以外呼会得到「bad token」。地址 8091、7860 也写死（`:308,313,328`）。改为环境变量。
- **M2 设置页「助手后台」日志是旧文件。** `ui/app/api/system/route.ts:74` 读 `/tmp/langgraph-dev.log`（本机最后写入 12-25），集群实际写 `/tmp/langgraph-rep0..3.log`（`agent-backend/cluster/run-cluster.sh`）。
- **M3 edge 端口默认值过期。** compose 发布 18088（`docker-compose.yml:166`），代码默认仍是 18080：`agent/graph.py:29`、`agent/vmprovider.py:202`、`agent/archinfo.py:63`、`ui/app/api/system/route.ts:15`、`ui/app/api/skills/route.ts:8`。`<根>/agent/orchestrator.py:28`、`<根>/agent/agent.py:14`、`demo.sh:53-58`、`m2-drill*.sh`、`m7-drill.sh` 是写死的，直接跑会连不上。
- **M4 用正则从 sentinel 源码里找端口。** `agent/archinfo.py:65`；sentinel 改个写法，弹窗就查不到。应由 sentinel 的状态接口给出。
- **M5 直接读框架内部表。** 位置见清单第 9 条，LangGraph 升级时会受影响。收进一个适配模块。
- **M6 口令缺失时有的放行、有的拒绝。** 放行：`services/fileserver/homeapi.py:303,308,357`、`voice/callserver.py:49-50`、`services/edge/app.py:183,195,266`（环境变量完全没设时；实验确认）。拒绝：`services/edge/app.py:149-150,258-259`、`services/authd/app.py` 的 `token_matches`、`agent/auth.py:67-69`。应统一为拒绝。
- **M7 HTTP 客户端重复。** 家目录 4 份（`agent/graph.py:733,937,1662`、`agent/cells.py:180`）；edge 后端 3 份（`agent/graph.py:33,401`、`agent/vmprovider.py:196`）、前端 3 份（`ui/app/api/system/route.ts:59,102`、`ui/app/api/skills/route.ts:11`）；编排服务 3 份（`agent/graph.py:981,1656`、`agent/hub.py:113`）。
- **M8 内部令牌靠改全局网络库注入。** `agent/auth.py:121-132` 替换了整个进程的 `urllib` opener（实验确认）。调用处看不出自己带了令牌，独立脚本不 import `auth` 就没有。随 M7 收成一个显式客户端。
- **M9 小规则多处实现。** 「有没有挂着的审批卡」3 处（`agent/graph.py:1185`、`agent/hub.py:448,480`）；「停在审批上」2 处（`agent/hub.py:717-731`、`agent/debug_view.py:191-198`）；「哪些线程不能清」2 处（`agent/hub.py:283-294,553-561`）；「侧聊 N」前后端各一份（`agent/hub.py:203`、`ui/providers/Hub.tsx:133-141`）；闲置分钟数读 3 遍（`agent/graph.py:2018,2109`、`agent/cells.py:164`）。
- **M10 服务间拷贝文件。** `services/edge/transport.py` 与 `services/peer/transport.py`、`services/sandbox/checkpoints.py` 与 `services/fileserver/checkpoints.py` 目前逐字相同，没有检查保证以后也相同。加一条 CI 比对即可。
- **M11 设置面板过大。** `ui/components/settings-panel.tsx` 1453 行，十几个分区与各自的取数放在一起；全前端组件与 provider 里有 24 处 `fetch` / `EventSource`，没有统一的 API 客户端。按分区拆文件，取数收进 `ui/lib/api/`。
- **M12 前端两处反向依赖。** `ui/lib/agent-inbox-interrupt.ts:2` 从 components 引类型；`ui/providers/Stream.tsx:19-25` 在 provider 里画了一整张配置表单（`:210-328`）。

## 5. 只是风格

- **T1 残留代码。** `agent/graph.py:17,27-28,63` 的 `subprocess`、`VAULT_ENTRY_ID`、`VAULT_ORIGIN`、`_COMPOSE_DIR` 没有使用；`ui/app/api/system/route.ts:19` `BACKEND_DIR`、`ui/components/thread/slash-skills.ts:34` `runSlashSkill` 也没有调用方。
- **T2 `run-cluster.sh` 的端口防呆是坏的。** 脚本里变量已被展开成固定值（`for pid in 20698`、`case ""`、`kill` 没带参数），等于没有这一步。
- **T3 名字撞车。** `<根>/agent/`（早期教学版）和 `agent-backend/src/agent/`（现役）同名，且 `/api/system` 仍在读前者的账本。建议前者移入 `examples/`。
- **T4 同一模块 import 多次、别名不一。** 如 `agent/graph.py` 中 `urllib.parse` 反复在函数内 import，`json` 在 `:12`、`:400`、`:941`、`:967` 各一次。

## 6. 配置与密钥

**来源共 6 处：** 根 `.env`（给 compose）、`agent-backend/.env`、`agent-backend/voice/.env`、`agent-chat-ui/.env.local`、`docker-compose*.yml` 里的字面值、库里的运行时配置（`approval_levels`、`grants`、`routines`）。
代码里能静态识别到 82 个环境变量名，分布在 47 个文件；`agent/graph.py` 有 22 处、`agent/vmprovider.py` 有 23 行直接读环境。没有统一的配置模块，默认值散落各处，M3 就是这么来的。

| 密钥 | 谁持有 | 评价 |
|---|---|---|
| 登录凭证明文 | authd，兑换时只给 loginagent | 好 |
| R2 | 根 `.env` → 只给 fileserver | 好（`livedisk/` 未审） |
| 模型 key | 编排服务、语音快脑 | 合理 |
| 库连接串 | 编排服务、sentinel、authd、两个 `tools` 脚本 | 偏散。sentinel 与 authd 都取同一个 `LAB_PG_DSN`（`docker-compose.yml:26,47`），没按服务分角色。authd 只需改 `connections` 一列，应给最小权限角色 |
| 主 agent 口令 | 编排服务、edge、**前端服务端** | 前端持有它是因为 S4 的越层；S4 修完可从前端拿掉 |
| 安全盒管理口令 | authd、控制面、前端服务端 | 分工合理，但 `docker-compose.yml:24-25,39` 把两个口令的字面值写进了仓库。`deploy/vps` 已改为生成随机值，本机这份也应改成从 `.env` 注入，缺失就拒绝启动 |

前端没有把服务端密钥加 `NEXT_PUBLIC_` 前缀。仓库只跟踪了 `.env.example` 类模板，没有跟踪真实 `.env`。
另外，`docker-compose.yml:166` 把 edge 发布到所有网卡，而它的 `/audit`、`/policy`、`/inbox`、`/ask-*`、`/propose-*`、`/send-*` 不要口令（`services/edge/app.py:177-181,212-221,240-252`）。`deploy/vps/compose.vps.yml:17` 已收到回环，本机也应一致。

## 7. 做得对、别改坏的

- `agent/engines.py` 的引擎接口：两个引擎拿同一份工具，业务代码不感知。
- `agent/db.py`：登录者归属在连接层统一加，业务查询不用写归属条件。
- `services/sandbox/app.py:88` 只认 sentinel 来源；`agent/fetch.py` 白名单、公网地址检查和固定 IP 都在一个小模块里。
- `services/fileserver`：HTTP、打包（`checkpoints.py`）、R2 搬运（`r2snap.py`）三块分开，写入有排队和冲突检查。
- 语音子 agent 只经 HTTP 找慢脑，不 import 编排层代码，是真正独立的一层。

## 8. 建议的先后

1. **先补边界，改动小：** S8 放宽等级收归界面、外呼和写文件过闸；S9 统一为查不到就拒绝；S10 身份不看自报；edge 收到回环；M6。
2. **再断环：** S3 抽底层客户端（顺带解决 M7、M8），S2 去掉 import 副作用。
3. **然后收口：** S4、S5 让前端只连编排服务的业务接口。
4. **最后拆大文件：** S1、S11、S12，每次只搬一块，靠现有测试兜底。S6、S7 在真要启用 Sprites 之前做完即可；S13 可单独排。
