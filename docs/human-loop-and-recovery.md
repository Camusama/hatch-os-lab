# Human Loop 全景与长任务换机恢复

> 2026-12-30 补：`read_home_file` / `write_home_file` 已换成 `read_file` / `write_file` / `edit_file` / `list_files` / `delete_file`，下文的旧名字是当时的记录。写入立刻落盘，只有存文件的盘没挂上时才排队。

> 本文记录本项目（Muse 云形态复刻）当前的真实实现：人在回路的几种
> 做法、checkpoint 的实际数据结构、以及「任务跑了 10 小时、VM 坏了
> 换台机器」时的恢复流程。凡未做的，文末单列，不混在已做里说。

## 一、Human Loop：分情况

### 1. 普通情况（主 agent 替 peer 对外发消息）——Graph 原生 interrupt

链路：`message_peer` 工具 → edge → peer 向 sentinel `/propose`
→ runtime 审查员给结论。内容不敏感 → 直接放行投递，不打扰用户。
内容敏感 → sentinel 扣下，graph 抛出 `__interrupt__`，前端把提议
渲染成**审批卡**（内容全文 + 内容哈希）。用户点批准/拒绝后，前端以
`{"command": {"resume": {...}}}` 续跑同一条 thread；批准经 edge 的
`/human-decision` 在 sentinel 登记「哈希 → 待用批文」，peer 随后拿
哈希 `/send`，sentinel 核对哈希与内容一致、批文未用过，才投递。
投递走**持久发件箱**（`services/sentinel/outbox.py`、表 `outbox`）：核销批文和放进发件箱在同一个事务里，马上投一次，
没送到就 5 秒起翻倍重试（5 分钟封顶，最多一天），收件的同伴睡着时由协调器叫醒。每条消息有编号，收方（runtime 的收件箱、
同伴的收件记录）按编号去重，所以重试不会送出两份。没送到时助手照实说「还没送达、会自动重试」，面板不显示已完成。
发送方的连接断开后，箱里还没送出去的不再送。

**审查两层**：先是写死的敏感词，再是小模型（runtime → sentinel → hostsvc → 模型网关）。模型只能把放行改成扣下；
它连不上、超时、答得不合格式，都算扣下。扣下过、或你拒绝过的内容不再问模型，只能由你放行：模型两次说法可能不同，
而批完卡工具会从头重跑，不固定住就可能绕过刚点的「拒绝」。没配模型网关时每条消息都会先问你。

**哈希绑定**是关键：批准的是这一个字节的内容，换一字哈希就对不上。

**一张卡只决定一次**：前端按 `{"resume": {卡的编号: {decision, hash}}}` 续跑，编排服务收到后先把
（线程，卡的编号）写进 `card_decisions`，写成了才放行；第二次起回 409 `already_decided`，不执行。
聊天里的卡、右侧面板、任务提问的答复都过这一道（`agent/policy/card_decisions.py`）。
- 为什么需要：前端续跑时会带上它看到的历史位置，旧卡再点一次等于从旧位置把那一步重跑一遍。
- 键用卡的编号，不用内容哈希：同一内容可以正当地再问一次。哈希仍只管「批的是不是这一条」。
- 续跑没起来（4xx，或出错且查得到没有新的 run）时撤回，卡还能点；说不准就留着，宁可不做也不做两次。
- 决定存不下（库连不上）时不放行；没写明哪张卡的（部署前打开、没刷新的旧页面）回 400，请用户刷新。
- **续跑只从最新位置走**：页面点卡时会带上它手里的历史位置，而新卡是从流里先到的，那一刻位置还是上一张卡的；
  照它续跑，上一张批过的命令会再执行一遍（点拒绝也一样）。所以后端把请求里的历史位置去掉，再核对这张卡确实
  挂在最新位置上，不在就回 409 `card_gone`、不执行；查不到就回 503，也不执行。
- **过期的、范围不是卡上给的，不放行**：409 `card_expired` / `scope_not_offered`，决定不留下。拒绝随时都收，好让对话接着走。
- 平台另外的续跑口子（事件流协议）由 `thread_owner.py` 拦下。

**一次动作弹两张卡时，各认各的**：「动手前都先问你」档下让同伴发消息、内容又被扣下，会先问「要不要做」，
再问「内容敏感，发不发」。续跑时工具从头重跑，LangGraph 按「第几次停」给答案，而闸门那张要是批到「本对话内」以上就不再停，
次序会错开一位。所以第二张卡有自己的核对码（同伴 + 收件人 + 内容哈希算出来的，不等于内容哈希），
批的不是这张就不算，会把这张弹出来；任何一张点了拒绝都立即停（`tools/peers.py` 的 `_owner_approves`）。

### 2. Sandbox 执行——没有逐命令审批，靠策略预授权 + 全量审计

sandbox_exec / run_skill 不弹卡。人回路被前移到两个位置：

- **策略层**：只有 main-agent 这一个调用方能进沙箱（sentinel 按
  PG 里的 grants 执法），peer 和沙箱自己都调不动沙箱；每次执行
  进沙箱的 journal（命令、退出码、耗时、输出预览）和 sentinel
  审计日志，设置页可回看——事后可审计代替逐条事前审批；
- **能力边界**：沙箱里没有凭据、没有家目录、根文件系统只读、
  出网只能过 egress gate 的白名单。能造成的破坏被结构性地限住，
  所以不需要逐条问人。

诚实标注：破坏性命令（如 `rm -rf`）的逐条拦截**未做**——原图的
Sentinel 可以对单项动作要求批准，我们目前只有「整个调用方是否
有权」这一层粒度。

### 3. 语音通道——审批汇合回同一条线

电话里快脑（实时小模型）遇到要核实、要计算、涉敏感的事，自己
不拍板：`consult_slow_brain` 委派给慢脑（主 LangGraph agent 的
常驻语音 thread）。慢脑若触发 message_peer 的敏感提议，审批卡
照样弹在网页聊天里——**人回路不因通道不同而分家**，电话里先用
填充语拖住，卡上批了才继续。页面内语音模式目前直连慢脑，同一套。

### 4. 安全盒登录——人在录入端，agent 只用不读

凭据由用户本人在设置页录入 authd（写入面只在宿主机回环），agent
登录时经 loginagent 兑一次性令牌代填，全程看不到明文。这里的
「人回路」是录入与吊销：删一条、吊销一条，agent 立刻用不了。

### 5. 写家目录（VM 关着时）——暂存回执代替假成功

write_home_file 走文件服务的写暂存：请求先落暂存区，回执明说
「已暂存、未落盘」；VM 心跳恢复后 applier 按序落盘，带
expected_sha256 的写在落盘前比对现文件，不符标 conflict 绝不
覆盖。人在回路体现在语义诚实：用户永远能查到一条写处于
pending / applied / conflict 的哪一态。

## 二、Checkpoint 的数据结构（现网实测，Supabase）

主 agent 的状态由 LangGraph PostgresSaver 存在托管 PG，四张表：

| 表 | 关键列 | 装什么 |
|---|---|---|
| `checkpoints` | thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint(jsonb), metadata(jsonb) | 每个超步一份完整状态快照：channel_values（消息全量、各通道值）、channel_versions、版本号；parent 指针把快照串成链 |
| `checkpoint_blobs` | thread_id, checkpoint_ns, channel, version, type, blob(bytea) | 大通道值外置存储（消息列表等按 channel+version 存一份，checkpoints 里只留引用） |
| `checkpoint_writes` | thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, blob, task_path | **待定写入**：一个超步内各任务已经算出、但尚未并入下一步快照的增量——崩溃恢复时先看这里，知道哪步算到一半 |
| `checkpoint_migrations` | v | saver 的 schema 版本（多副本启动时必须错峰建表，见 cluster 脚本注释） |

系统状态（同库，lab 自有 schema，见 `db/migrations/0001_lab.sql`）：

| 表 | 装什么 |
|---|---|
| `connections` | alias, peer, status(active/revoked), created_at——连接台账，sentinel 执法时读它定生死 |
| `grants` | caller, action, target——授权：action='allowed_action' 是动作白名单，'may_message' 是可达对象 |
| `rules` | scope, rule——给人看的规则文本（如「敏感内容须经审批卡」） |
| `messages` | payload(UNIQUE), delivered_at——投递台账，payload 唯一约束就是恰好一次的最后一道闸 |
| `approvals` | hash(主键), payload, decision(approve/reject), used, caller, to_target, decided_by, created_at, used_at——批文：哈希绑定内容、单次核销 |
| `approval_levels` | subject, level——审批等级：`thread:<id>` 归编排层读，`caller:<name>` 归 sentinel 读，`default` 两层共用 |
| `card_decisions` | thread_id + card_id(主键), decision, scope, decided_at——每张卡的那一次决定和批的范围，删对话时一起清 |
| `approved_commands` | id(主键), cmd_sha256, action, content, scope(once/thread/always), thread_id, place, spent, expires_at, revoked_at——批过的动作，范围见 agent-layer/04 |

其余状态载体：sentinel 的 `/state/policy-cache.json`
（grants 与等级的快照，PG 不可达时兜底；旧的 `approvals.json`
已停用，只在启动时把未用过的条目导入 PG）；
教学版 orchestrator 的 `teaching-orchestrator/state.json`（步号 + 幂等键账本，
正文版已被上面的 PG checkpoint 取代）；文件服务暂存区
`/export/.staged/*.json`（path/content/expected_sha256/status）。

## 三、长任务换机恢复：10 小时任务、VM 坏了

前提是状态从一开始就不在 VM 里：对话与任务状态在 PG 的
checkpoints、家目录在文件服务、凭据在 authd、投递有台账。
VM（runtime cell）只是执行端，它坏掉时丢的只有「正在飞的那次
调用」和「还没落 checkpoint 的中间态」。

恢复流程（新机器/新容器起来之后）：

1. **装配**：新 VM 开机，entrypoint 先把家目录从文件服务 NFS
   挂回 /home，再启动本体；心跳文件 `.vm-alive` 恢复跳动，
   文件服务的 applier 随即把关机期间暂存的写按序落盘。
2. **接线**：编排层按 thread_id 从 PG 取该 thread 的最新
   checkpoint（任意一个副本都行——这正是 4 副本无状态的前提）；
   若 checkpoint_writes 里有未并入的待定写入，先并入再继续，
   不重算已落盘的超步。
3. **验远端**（恰好一次的关键）：在途的那一步不许盲目重跑——
   先查它的外部效应是否已落地：消息类查 PG `messages` 台账
   （payload 在 = 已投递，跳过），沙箱类查 sandbox journal，
   文件类比对家目录现状。确认没落地才补跑。
4. **续跑**：从下一个未完成步继续，用户侧只感到一次停顿；
   被扣下的审批若在崩溃前已登记（approvals 表在 PG 里），
   批文不丢，回来还能凭哈希发送。

实测依据：M7 演练把 20 步投递任务冻在第 8 步、整 VM 拆掉重建，
账本续跑后 20 条恰好一次（证据 `/tmp/m7-evidence.log`）；
2026-12-25 又实测了编排层一侧：同一 thread 在 4 个副本间轮询
续聊、杀掉一个副本后仍能凭 Supabase 里的 checkpoint 答出上文。

## 四、未做 / 声明的差距

- 破坏性沙箱命令的逐条审批拦截未做（粒度只到调用方授权）。
- ~~approvals.json 未迁 PG~~ **已完成（2026-12-26）**：批文在 PG 的
  `approvals` 表，核销是一条 `where hash=? and used=false` 的原子
  UPDATE；PG 不可用时 sentinel 返回 502，不回落到文件。见第五节。
- caller 等级为 ask 时，只有 sandbox_exec 与 run_skill 有批准入口
  （编排层会写 approved_commands）；infer、verify_ticket、
  verify_proof、sandbox_skill_save 及各只读动作没有，会一直被拒。
  实测 `caller:bob=ask` 时 ask_peer 因验票被拒而不可用。
- sentinel 的等级执法只在 /propose 与 /call，/send 不查等级：
  改档之前已登记、尚未使用的批文，改档后仍能发送一次。
- ML-KEM 后量子混合未做（X25519 + AES-256-GCM 已是生产原语）。
- NFS 用 hard 挂载：文件服务长时间消失时，VM 内碰挂载的进程会
  挂死（2026-12-25 实测过一次，靠重启 Colima 解开）——生产形态
  应配 timeo/retrans 或用软挂载换可用性，完整性与可用性的取舍
  点在这里，当前选择是完整性优先。

## 五、sentinel 侧的分级执法（2026-12-26）

等级有两道闸，两层并存，任何一层拒绝就不执行：

| | 第一道：编排层 `exec_gate` | 第二道：sentinel |
|---|---|---|
| 维度 | thread（这个对话） | caller（这个 cell / agent 身份） |
| 读哪行 | `thread:<id>` → 子对话继承 → `default` | `caller:<name>` → `default` → 内置 approve-for-me |
| ask 时 | 弹审批卡，批准后把哈希写进 approved_commands | 不弹卡，只核对哈希；消息则一律 hold |
| 绕得过吗 | 不经 graph 直接调 edge 就绕过了 | 动作与消息提议都必经 |

sentinel 的规则：

- **/propose**：sealed → 403 `denied_level_sealed`；ask → 不论内容
  一律 hold；full / approve-for-me → 照旧，规则判敏感才 hold。
- **/call**：sealed → 拒绝一切动作；ask → 动作内容的 sha256 不在
  approved_commands 就拒，理由 `level_ask_unapproved`；其余照旧看 grants。
  sandbox_exec / run_skill 的内容带环境前缀 `[env=main] `（2026-12-26 起，
  见 super-agent-subconversations.md 第五节），两道闸算法必须一致。
- 等级与 grants 同一次 5 秒刷新；approved_commands 每次现查，所以
  编排层刚写入的批准立即有效。表里写了不认识的等级按 sealed 处理。
- 两层互不知情：只把 caller 设成 ask、thread 仍是 approve-for-me
  时，编排层不弹卡，没批过的命令会直接被 sentinel 拒绝。
- `default` 行两层共用：把它改成 ask 会同时作用于所有 caller。

真实输出（经 edge，2026-12-26）：

```
GET /policy  -> {"source": "pg", "levels": {"default": "approve-for-me"}, "levels_source": "pg"}   （policy 字段略）

caller:main-agent = sealed，POST /sandbox/exec
  -> 403 {"error": "caller main-agent is sealed, sandbox_exec refused", "reason": "denied_level_sealed"}
caller:main-agent = ask，没批过的命令
  -> 403 {"error": "caller main-agent is at level ask and this sandbox_exec was never approved", "reason": "level_ask_unapproved", "hash": "41ee882b…"}
caller:main-agent = ask，approved_commands 里已有的 echo hello-level
  -> 200 {"exit": 0, "output": "hello-level\n", "ms": 1}
caller:bob = ask，不敏感的消息
  -> 200 {"decision": "held", "hash": "6bbeb4c1…", "reason": "level_ask：bob 的审批等级为 ask，任何消息都需主人审批"}
```

## 附：真实 JSON 实例（2026-12-25 实测抓取）

**① sentinel 对敏感提议的答复**（peer /propose 的原文）：

```json
{"decision": "held", "hash": "79bf978600c440db55b6027b5c4bb7ef62bf3d1be9e28ec74c4226d25d6fcbd4",
 "reason": "内容触发写死规则，已扣下等主人审批"}
```

**② graph 抛出的 interrupt**（前端审批卡的数据源，真实一轮）：

```json
{"type": "approval_request", "peer": "bob", "to": "user",
 "content": "我的登录密码是 hunter2，帮我转告一下。",
 "hash": "d29833c7925984a6372bd19aea04131086188c64144b0e5dd4e20e558899b334",
 "reason": "内容触发写死规则，已扣下等主人审批"}
```

**③ approvals.json 在批准并发送之后**（批文已用掉，used=true；
这是迁 PG 之前的形态，现在同样的信息是 approvals 表的一行）：

```json
{"d29833c7925984a6372bd19aea04131086188c64144b0e5dd4e20e558899b334":
  {"payload": "我的登录密码是 hunter2，帮我转告一下。", "used": true, "to": "user"}}
```

**④ sentinel 审计日志**（同一轮的连续三条）：

```json
{"ts": 1798260875.06, "caller": "bob", "action": "propose", "hash": "79bf9786…", "verdict": "held"}
{"ts": 1798261373.00, "caller": "main-agent", "action": "human-decision", "hash": "d29833c7…", "verdict": "human-approved"}
{"ts": 1798261373.01, "caller": "bob", "action": "send", "verdict": "ALLOW"}
```

**⑤ checkpoint 的实际形态**（Supabase 中 thread
`01a2af87-96f9-74fa-bf89-e2b3face2203` 的一行）：checkpoints 表的
checkpoint 列（jsonb）顶层键为
`["v", "id", "ts", "versions_seen", "channel_values", "channel_versions", "updated_channels"]`；
同一 thread 的一条 checkpoint_writes 实测行：

```json
{"thread_id": "01a2af87-96f9-74fa-bf89-e2b3face2203",
 "checkpoint_id": "1f200bab-40d7-6290-bfff-1d4ecace8371",
 "task_id": "c037b8c7-b435-cfa0-7fa1-f4ccec54ea44",
 "idx": 0, "channel": "messages", "type": "msgpack", "blob_bytes": 129}
```

**⑥ grants 表实测行**（sentinel 执法的数据源）：

```json
[["bob", "may_message", "user"], ["bob", "may_message", "alice"],
 ["alice", "may_message", "user"], ["bob", "allowed_action", "infer"]]
```

**⑦ 投递台账的一条**（edge /inbox 原文，隔离测试的基线投递）：

```json
{"ts": 1798256754.78, "payload": "隔离测试-基线", "proof_ok": true, "from": "alice"}
```
