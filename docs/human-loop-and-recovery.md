# Human Loop 全景与长任务换机恢复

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
**哈希绑定**是关键：批准的是这一个字节的内容，换一字哈希就对不上。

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

系统状态（同库，lab 自有 schema，见 `services/postgres/10-init.sql`）：

| 表 | 装什么 |
|---|---|
| `connections` | alias, peer, status(active/revoked), created_at——连接台账，sentinel 执法时读它定生死 |
| `grants` | caller, action, target——授权：action='allowed_action' 是动作白名单，'may_message' 是可达对象 |
| `rules` | scope, rule——给人看的规则文本（如「敏感内容须经审批卡」） |
| `messages` | payload(UNIQUE), delivered_at——投递台账，payload 唯一约束就是恰好一次的最后一道闸 |

其余状态载体：sentinel 的 `/state/approvals.json`
`{sha256: {payload, used, caller, to}}`（批文登记，原子写）；
教学版 orchestrator 的 `agent/state.json`（步号 + 幂等键账本，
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
   被扣下的审批若在崩溃前已登记（approvals.json 在持久卷上），
   批文不丢，回来还能凭哈希发送。

实测依据：M7 演练把 20 步投递任务冻在第 8 步、整 VM 拆掉重建，
账本续跑后 20 条恰好一次（证据 `/tmp/m7-evidence.log`）；
2026-12-25 又实测了编排层一侧：同一 thread 在 4 个副本间轮询
续聊、杀掉一个副本后仍能凭 Supabase 里的 checkpoint 答出上文。

## 四、未做 / 声明的差距

- 破坏性沙箱命令的逐条审批拦截未做（粒度只到调用方授权）。
- approvals.json 还在 sentinel 的本地卷上，未迁 PG——它是唯一
  还没进系统状态库的执法状态，下一步可并入。
- ML-KEM 后量子混合未做（X25519 + AES-256-GCM 已是生产原语）。
- NFS 用 hard 挂载：文件服务长时间消失时，VM 内碰挂载的进程会
  挂死（2026-12-25 实测过一次，靠重启 Colima 解开）——生产形态
  应配 timeo/retrans 或用软挂载换可用性，完整性与可用性的取舍
  点在这里，当前选择是完整性优先。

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

**③ approvals.json 在批准并发送之后**（批文已用掉，used=true）：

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
