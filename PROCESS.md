# 构建过程记录

## 2026-12-23 夜：从架构图到能跑的镜像

### 起点
解读《How we built Muse Network》架构图后，决定把图做成实物：
在用户本机（MacBook Air 的 Colima/Docker 环境）里，按原图的结构
搭一套教学实现，Agent 层用 Python 标准库随便写，隔离要做真的。

### 关键设计决定
1. **不用 K8s、不用 nspawn，用 Docker Compose 翻译**：Mac 上现成的是
   Colima + Docker；且 compose 的 network/volume 分区正好能表达原图
   “没有路”这一核心。nspawn 路线记在 README 的开源拼装表里（systemd + mkosi）。
2. **所有服务零第三方依赖**（只用 Python 标准库 http.server），
   保证镜像小、构建快、代码能当教材读。
3. **编排层不进 compose**：`teaching-orchestrator/agent.py` 跑在宿主机上，
   用来证明“agent 是服务，sandbox 是它用的工具”。
4. **简化要明说**：Sentinel 的 caller 身份在真系统里靠 cgroup/内核打戳，
   本实现靠自报字段 + scope 策略，已在 README 的对照表里标注为最大简化点。

### 实施步骤与实测结果（均在用户本机实测）
1. 六个服务写完：edge / authd / sentinel / runtime / peer / hostsvc，
   各自独立 Dockerfile（`python:3.12-alpine` 为基础镜像层）。
2. `docker compose up -d --build`：6 个容器全部起来
   （hatch-edge / hatch-authd / hatch-sentinel / hatch-runtime /
   hatch-peer-bob / hatch-hostsvc）。
3. 跑 `teaching-orchestrator/agent.py` 五步全通：
   - 主 agent 经 sentinel 调推理 ✔
   - 问 Bob，Bob 经 sentinel 调推理 ✔
   - Bob 提议 -> 审查通过 -> 凭哈希发送 -> authd 证明投递 -> 收件箱落盘 ✔
   - 带“密钥”字样的提议被 reviewer 扣下（held）✔
4. 跑 `demo.sh` 六个负面对照实验全过：
   - peer 直连 authd / hostsvc / runtime 全部连不上（网络无路）✔
   - peer 越权调 safety 被 sentinel 403 ✔
   - 篡改已审批内容发送，最初被 edge 包装成 502（审计日志里其实是
     DENY-hash-mismatch），已修复为原样透传 403 并复测通过；
     正常内容凭原哈希发送成功 ✔
   - authd 无 /secret 接口，404 ✔
   - sentinel 审计日志完整记录每次裁决 ✔
5. GitHub 仓库：Muse 的 GitHub App 无建仓权限（403 Resource not
   accessible by integration），本机 gh 也未登录。仓库待用户在
   github.com 手动建空仓后推送；本地已 git init 并提交，随时可推。

### 后续可做（未做）
- peer 改成“一个 conversation 一个容器”的动态创建（原图形态）
- Sentinel 的 caller 身份改用容器身份校验，缩小最大简化点
- 密钥层换 Vault Transit、隔离层试 microsandbox，各写一页对照笔记

## 2026-12-24：补上真正的编排层

`teaching-orchestrator/agent.py` 只是顺序执行的演示脚本，这次新增 `teaching-orchestrator/orchestrator.py`
作为真正的编排层（仍只用标准库，仍只走 edge 的 :18088，`services/` 未改动）。

1. **Agent loop**：规则版 planner 把任务拆成 `chat` / `ask_bob` / `bob_say` 三种
   工具步骤，每步结果喂回上下文。
2. **Checkpoint**：账本在宿主机的 `teaching-orchestrator/state.json`，每完成一步原子落盘；
   重启后自动续跑，做完的步骤不重跑。它只存当前（最近）一个任务。
3. **等 VM**：调用前先探 edge `/health`，不可用（含 502/503/504）就每 2 秒重试，
   最长 180 秒；仍不行则退出，账本保留未完成状态。
4. **发送幂等**：续跑或发送途中断线时，先查 `/inbox` 再决定发不发。
   已知局限：收件箱只有内容、没有任务号，若更早的任务发过一模一样的话，
   重试时会被误判为已投递。

### 实测结果
- `--demo` 对真容器跑通三个任务：正常消息投递成功，带“密钥”的提议被扣下（held）✔
- 故障路径用本地假 edge 验证（没有停真容器）：VM 晚到后继续、502 重试、
  投递后回包丢失不重发、投递后落盘前崩溃再续跑不重发、等待超时后保留进度 ✔
  （超时用例把上限临时调成 4 秒，没有实等 180 秒）

## 2026-12-24：安全盒 v2（Pi 按规格第 11 节实现，Muse 验收）

- authd 条目化：每条一个 DEK、KEK 包裹，entries.json 只存密文；内置 peer-link 条目兼容原 sign/verify。
- 使用面加 /entries（只出标签与打码账号）、/request-use（origin 精确匹配）、/redeem（一次性令牌、只认登录代理令牌）。
- 新增 loginagent 服务：全系统唯一能接触明文的环节，填充后只回 filled 与打码提示。
- 写入面分离：authd 管理口 8007 只映射宿主机回环 18081，宿主机 tools/vault_admin.py 模拟客户端直写。
- 审计哈希链 + 撤销即时生效（含已发令牌作废）。
- 验收（Muse 复跑）：demo-vault.sh 八步全过——含错误 origin 三种变体被拒、令牌二次兑换被拒、runtime 自行兑换被拒、撤销后全拒、明文 grep 零命中（带对照组）；原 demo.sh 与 agent.py 回归全过。
- 已声明的简化不变：教学版 AEAD 替代构造、调用方身份靠令牌而非 cgroup/mTLS，均已写进代码注释与 README。

### 实现方补充记录（Pi）

- **真实卷的迁移**：升级前后密钥指纹都是 `dc88e6b810a9`；v1 的明文 `peer.key` 迁移后已删除。
- **任务书没写明、实现时定的几处**：
  - `/request-use` 的入参里没有会话，所以会话标识由 authd 生成，随令牌返回。
  - `list` 子命令需要接口，写入面多了一个 `GET /admin/entries`，只出明文区。
  - 内置的 `peer-link` 不允许撤销，否则投递会永久中断。
  - CLI 的条目密码只能交互输入或走标准输入，不做成参数，以免进 shell 历史和进程列表。
- **`demo-vault.sh` 的顺序**：第 8 项回归排在第 7 项之前，好让明文搜索覆盖整个流程的日志。
- **脚本之外另测的边界，全部通过**（一次性容器，不碰真实卷）：令牌过期（拨快时钟，没有实等
  120 秒）、会话不符即焚、30 个线程并发兑换只成功一次、密文搬到别的条目或改 origin 后解不开、
  审计删行或改行能查出、KEK 丢失时拒绝启动、令牌没配置时一律拒绝。
- **真容器上另测**：peer 连不上 8001 / 8007 / 8008；局域网 IP 连不上 18081；重启 authd 后条目和
  指纹不变、审计链完整。
- sentinel、runtime、peer、edge、hostsvc、agent 的代码均未改动。
- 没有单独重跑 `teaching-orchestrator/orchestrator.py`。

## 2026-12-24：回执哈希 + 按标签兑换

- authd：AuditLog.append 返回本行哈希；/redeem 响应带 receipt（use_redeemed 的审计哈希），兑换从此可对账。
- loginagent：/fill 支持按 label 解析条目（只读使用面公开列表），响应透传 receipt。
- 回归：demo-vault.sh 全过。

## 2026-12-24：复刻 M1（主 agent 上岗）

- sentinel 新增 /human-decision：只认 edge 注入的 caller=main-agent，哈希对不上拒；批准即登记审批（与 reviewer 批准同表），拒绝记审计。
- edge 新增 /human-decision 入口：验主 agent 口令才注入 caller（peer 与 edge 同网，网络层够得着，故必须验口令；真系统靠进程身份）。
- agent-backend 的 LangGraph 图成为主 agent：ask_peer / message_peer 两件工具；被扣下时 interrupt 弹审批卡，resume 的决定经主 agent 通道执行。
- 验收：正常消息直达投递（proof_ok）；敏感消息中断、收件箱不变；批准后投递 +1；拒绝后不变且模型明确不重发。demo.sh 回归全过。

## 2026-12-24：复刻 M2（VM 换代演练）

- m2-drill.sh：四步任务跑到第一条投递落地时 docker compose down 拆掉整套 VM，8 秒后 up 重建；orchestrator 在步内重试等待（日志有 [等待] 记录），VM 回来后续跑。
- 结果：账本 4/4 done；inbox.log 与接口复核三条演练消息各恰好 1 次，零重复投递。家目录卷（inbox/chat 日志）跨重建完好。
- 已知测量瑕疵：演练脚本结尾的即时计数曾误报 0（重建刚完成时读到瞬时空表），脚本计数已加重试；结论以文件+接口复核为准。

## 2026-12-24：M2 复验补记（决定性版）

- 前两版演练的测量教训：orchestrator 每步约 9ms，优雅停机（down 的排空期）追不上它，步骤总在容器停完前做完，故没有 [等待] 日志；且重建完成同一秒的即时计数会读到瞬时空表（后复核均为各 1 次）。结论方向没错，但证据不够硬。
- m2-drill3.sh 改为先拆 VM 再启动任务：orchestrator 第一步即撞故障，日志 6 行 [等待]（Connection refused，2 秒重试）；10 秒后重建 VM，它随即续跑，3/3 done，三条消息各恰好 1 次。证据 /tmp/m2-evidence3.log。
- 仍未单独命中的子情形：某次 send 已发出、回执未回时 VM 恰好死掉（SendUnknown 后靠收件箱对账）。orchestrator 代码里有这条路径且 Pi 的假故障测试覆盖过，本轮未在真容器上构造出来，如实标注。

## 2026-12-24：复刻 M3（多 peer cell）

- peer 代码参数化（PEER_NAME），新增 peer-alice：独立网络 peerzone2、独立 share/mail 卷、独立连接钥匙 alice-link（authd 内置第二条 connection_secret；bob-link 是 peer-link 的别名）。
- sentinel scope 分化：may_message 名单制——bob 可发 user+alice，alice 只能发 user；审批记录绑定 caller 与 to，换人/换目标发送被拒。
- 投递按发送方连接签名：edge /deliver 带 from/to，收方（runtime 或 peer）向 authd 按连接验签；peer 收中转消息落盘到自己的 mail 卷。
- 验收：问 Alice 正常；Bob→Alice 投递成功且 Alice 信箱 proof_ok；Alice→Bob 被 scope 403；Bob 容器内直连 Alice/authd/runtime/hostsvc 全部连不上；demo.sh 6/6 回归。

## 2026-12-24：复刻 M4（传输与凭证对齐原图）

- authd：连接按名取钥（bob-link=peer-link 别名、alice-link 独立）；准入票 mint/verify（HMAC 绑连接+到期+nonce，TTL 300 秒）；连接撤销/恢复走管理面，撤销后 sign/verify/ticket 一律拒绝，即刻生效。
- Peer Transport（services/{edge,peer}/transport.py，两边同份）：RFC 3526 MODP DH 握手 + 转录哈希 + HKDF 会话密钥 + 教学 AEAD 密文帧 + 序号防重放。握手先验票再验 authd 转录证明；未知连接、假证明、未知会话一律静默（关连接、零字节）。peer 开 PEER_REQUIRE_TRANSPORT 后明文 /ask 直接 403。
- 已声明的简化照旧标注：DH/AEAD 是教学等价（非 X25519+ML-KEM、非 AES-GCM）；撤销在各检查点实时查 authd（强于原图 2.5 分钟节奏，节奏值保留在路线图对照里）。
- 验收：ask-bob/alice 经 transport 成功（via 字段为证）；明文 ask 403；三种静默场景均为 RemoteDisconnected；撤销 bob-link 后投递 403、恢复后正常；demo.sh 6/6、demo-vault 全过。注意：改 compose environment 后 up --build 不重建容器，要 --force-recreate。

## 2026-12-24：复刻 M5（控制面）与全量联调

- controlplane/server.py（宿主机，127.0.0.1:19090）：连接注册表（只有元数据）、经 authd 管理面领票/隔离/恢复。注册表只记 tickets_issued 计数，票面值不落盘；日志只记方法+路径。
- 验收：注册 bob-link/alice-link、领票成功；隔离 alice-link 后她的发送在 authd 签名一步被拒（链断），恢复后正常；注册表与控制面日志 grep 已知消息明文 0 命中。
- LangGraph 工具已支持 peer/to 参数；但真模型联调被 magpie 挡住：Claude Code 登录过期（magpie 502 "no longer signed in"），gemini 路由组也已下线。用户在 Mac 上重新登录 magpie 的 Claude 后即可用，后端无需改动。edge 层面的 alice 全链路已在 M3/M4 独立验过。

## 2026-12-24：M6 Sandbox 执行面 + 设置页修复与自查优化

- 新增 sandbox cell（第 9 个容器）：独立 sandboxzone 网络，只对 sentinel 开门；只读根、cap 全丢、限 512MB/1CPU。守护进程提供持久 shell 会话（cwd/变量跨调用）、一次性执行、技能库（存/列/跑，卷持久）、超时杀会话重建、长输出截断存档。主 agent 经 edge 的 token 通道 + sentinel 的 sandbox_* scope 调用，每次执行进审计。LangGraph 新增 sandbox_exec/save_skill/run_skill/list_skills 四个工具。
- 安全加固：sentinel 按容器 IP 拒绝 sandbox 发起的一切请求——沙箱里跑的是任意代码，伪造 caller 字段冒充别的 cell 是最真实的攻击面（验收脚本 demo-sandbox.py 7 项全过，含伪造被拒、超时重建）。
- 顺手修的真 bug：edge 的 /human-decision 分支里有一句局部 import os，让整个 do_POST 的 os 成了局部变量，新路由一碰就 UnboundLocalError；sandbox 会话读循环改 select，sleep 类无输出命令不再绕过超时。
- 设置页修复（用户截图反馈）：Sheet 宽度被模板的 sm:max-w-sm 压住（twMerge 不跨 variant 合并），内容被挤成竖排——改成 sm:max-w-[920px]；外观设置不再在打开设置页时按系统主题自动翻黑全站，只有用户明确选了才应用。
- 设置页数据优化：数据控制的线程列表改为后端搜索 ∪ SQLite 检查点库（重启不丢的那份）；电脑使用页加 Sandbox 卡与技能库，连接器健康加 sandbox。
- E2B 结论：不接。E2B 的核心（隔离执行面 + 守护进程 API + 持久会话 + 文件/技能存储 + 审计）本地 sandbox 已等价实现；它多出来的是 Firecracker microVM、模板快照/pause-resume 与云端规模，属已声明的教学简化，且接入需要 API key 与外部依赖，与本地复刻目标相悖。

## 2026-12-24：Sandbox 接 Hugging Face（示例技能，用户点选）

- sandbox 镜像新增 /opt/pylibs 工具层（transformers 5.27 + tokenizers，pip 装进镜像），PYTHONPATH 注入，HF_HOME 指向工作区卷（下载缓存持久）。
- 两个示例技能（源码在 skills-examples/，已存入技能库）：hf_info.py 查 Hub 公开 API 的模型信息（stdlib 零依赖）；hf_tokenize.py 用从 Hub 下载的 gpt2 真分词器分词。实测：bert-base-uncased 元数据实时返回；"Bellevue is a city in Washington." 分出 9 个真 BPE token。
- 边界如实标注：alpine 没有 PyTorch 的 musl 轮子，所以沙箱里跑的是分词/配置/Hub 数据这类真活，不做模型前向推理；要真推理需换 glibc 镜像或走 HF 推理 API（要 token）。沙箱出网目前通畅（Colima NAT），egress 白名单是原图有而实验未做的部分，照旧记在案。

## 2026-12-24：斜杠技能 + 前端 Muse 风格化

- 技能库新增 weather（wttr.in 实时）、fx（Frankfurter 实时汇率）、fetch（网页正文摘要）、uuid、sha256，源码在 skills-examples/。
- 前端 agent-chat-ui：输入框打 / 弹技能菜单（方向键+回车选），回车执行：/api/skills 持主 agent 口令经 edge→sentinel→sandbox 跑技能，结果以 human+ai 消息写回线程状态（新线程创建时须带 metadata.graph_id，否则 updateState 被拒——实测踩过）。全程不经大模型，magpie 没恢复也能用。
- 主题对照 Muse 本体：默认深色、炭灰面板、Meta 蓝主色、圆角 1rem、浅色为暖纸色；标题改「Muse · 复刻版」。
- 网上技能生态的实情：anthropics/skills 那 19 个是 SKILL.md 指令型（给模型读的提示词文件夹），不是可执行脚本；本复刻的斜杠技能是沙箱可执行版，机制不同，已在菜单脚注与文档里如实标注。

## 侧聊修正（空白开局 + 可删除）
- 缺陷1根因：`hub.create_side` 默认 `branch=true`，把主对话已落定消息复制进新线程的 state；前端 + 又固定传 `branch:true`。现已改为侧聊永远是全新空白对话（branch 参数被忽略）；需要背景时由用户在里面自己说。旧的侧聊里已复制进去的消息不会回溯清除，删掉重建即可。
- 缺陷2根因：后端无删除接口、前端无入口。新增 `DELETE /hub/conversations/{tid}`：删 conversations 行 + 编排线程；名下任务登记（agent_tasks + events）一并删除；已派出子对话本体不动不强杀，只是不再出现在任务面板；主对话返回 409 拒绝；不存在返回 404。前端侧聊条目右侧垃圾桶 → 行内「删除？/取消」确认；删完列表立即更新，删的是当前打开的那条则回到主对话。
