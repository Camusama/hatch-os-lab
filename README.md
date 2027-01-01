# Hatch OS Lab

## 仓库布局（2026-12-25 起单仓库）

本仓库是这个复刻项目的唯一仓库，三个部分都在里面：

- 仓库根目录：hatch-os-lab 本体——`services/`（VM/cell 阵列的镜像源码）、`docs/`（全部架构与实现文档）、演练脚本；
- `agent-backend/`：编排层（LangGraph 主 agent + Super Agent 层 + 语音管道），经 git subtree 并入，保留其全部提交历史；
- `agent-chat-ui/`：前端（agent-chat-ui 的 fork），经 git subtree --squash 并入（上游 400+ 提交不带入，只带当前树）。

原来的 Camusama/agent-backend、Camusama/agent-chat-ui 两个仓库已冻结，README 里留了指路牌，只作历史记录。Mac 上的运行目录就是本仓库的这三个位置，旧目录改名为 ~/agent-backend.old、~/agent-chat-ui.old 作备份。
从零启动见下面「快速开始」；还差什么见「五、差距清单与升级路径」。

把《How we built Muse Network》那张架构图做成一个能在本机跑起来、能动手拆的教学实现。

- **服务代码尽量小**：`services/` 基本只用 Python 标准库（例外：psycopg 连库、cryptography 做加密通道、boto3 传快照），一个文件只管一类事，重点不在 agent 聪不聪明，在架构的骨架。
- **隔离是真的**：网络分区、卷分区、只读 root、capabilities 全 drop，都是 Docker 层面真实生效的，不是画在注释里的假隔离。`examples/isolation/network.sh` 里有六个负面对照实验，逐项验证“没有路”。
- **编排层在沙箱外**：主 agent（`agent-backend/`）跑在宿主机上，不在 compose 里；`examples/teaching-orchestrator/` 是它最早的标准库教学版，演练脚本还在用。教学版只通过 edge 的 :18088 跟整套系统打交道，证明“agent 是服务、sandbox 是它用的工具”。

---

# 架构全图：原图要素 × 本仓库实现（新项目参考）

> 这一节是整个复刻工程的总账：原文章的图里到底有哪些要素、本仓库把每个要素
> 做成了什么、差在哪。目的是让任何一个新项目拿着这一页，就能对照着把
> 「当前的镜像/系统」往原图的要素上优化。细节文档：`docs/replication-roadmap.md`
> （里程碑）、`docs/secure-vault-spec.md`（安全盒规格）、文末的组件仓库链接。

## 一、原文与原图

- 原文：Meta《How We Built Muse Network》 — https://muse.ai/blog/how-we-built-muse-network
- 一句话读法：**每用户一台 VM；编排层（agent 本人）不住在 VM 里，VM 只是它调用的
  工具后端；VM 内部再按信任切成宿主进程、一个 Runtime cell、每对话一个 Peer cell；
  密钥只许用不许读；盒子出门只有一条路且全程被审。**

### 原图要素清单（图上明确画出/写明的）

**部署与隔离**
1. 每用户一台完整 VM（自己的 guest 内核），用户之间靠 VM 隔
2. 宿主级进程（不在任何 cell 里）：`ingress-rev-proxy`（Edge）、`hatch-authd`、Sentinel、postgres、host services（inference / Safety / cron 的本地入口）
3. Runtime cell（systemd-nspawn 系统容器，全机一个）：hatch daemon、main agent 的本地执行端、reviewer、outbox + mailbox（带回执、恰好送一次）
4. Peer cell（nspawn，每 conversation 一个）：worker + executor（子进程跑在自己的 user namespace 里，root 是假的）、自己的 init（盒内 PID 1）、只读根 + 一次性 overlay
5. Peer cell 只有两条单行道：经 SEQPACKET socketpair 向 Runtime cell「提议」；对外一切请求只许过 Sentinel（图注 `only way out`）
6. Peer → authd 在图上是红叉 + `no route`：网络层根本没有这条路

**通道与密钥**
7. Edge + Peer Transport：外层 TLS + 内层 hybrid Noise；密钥交换 ML-KEM-768（后量子）+ P-521 混合；AES-GCM；每次连接的 HMAC 证明绑定会话 transcript（防重放、防搬运）
8. Edge 对未知 key ID 保持沉默（`silence to strangers`），探不到这台机器上有谁
9. Edge 出网被 BPF 锁死：只许 443 连公网 IP
10. hatch-authd：按连接（per-connection）保管密钥；只有「用」（验签/兑换）接口、没有「读」接口；撤销状态每 2.5 分钟查一次
11. 准入票据：Muse 后端签发、5 分钟有效、`refuse only, never grant`（票据只能用来拒绝，不能用来授予）

**审查**
12. Sentinel：每 conversation 一份 scope；审批卡与内容哈希绑定（内容改一个字即失效）；调用方身份由 cgroup 位置钉死、连接由内核打戳（`kernel-stamped connections`）；每个请求先解码再审查

**控制面与状态**
13. Muse 后端（VM 之外）：只存连接元数据（永不见消息内容）、签票、唤醒目标 VM、撤销/隔离；负载均衡按 VM ID 路由
14. 存储三隔间：用户数据（家目录）/ 系统状态（postgres：连接、授权、规则、消息）/ 凭据（authd 独占）
15. 可恢复性靠「状态外置的账本」（上下文、计划、已完成的工具调用、家目录文件），不是 VM 快照；机器换掉后按账本重建 cell 并续跑，恢复前先核对远端真实状态（幂等）

## 二、要素对照总表：原图 → 本仓库实现

状态记号：● 已实现且实测过 ｜ ◐ 教学等价（形状与行为契约对齐，实现深度从简） ｜ ○ 已声明的简化/未做

| # | 原图要素 | 本仓库对应物 | 状态 | 机制要点与差距 |
|---|---|---|---|---|
| 1 | 每用户一台 VM | Colima/Docker 宿主 + 一份 compose 工程当「一台 VM」 | ◐ | 单机单用户；用户间隔离靠真 VM 这一层未复刻（无第二台「机器」） |
| 2 | 宿主级进程在 cell 之外 | edge / authd / sentinel / hostsvc 都是独立容器，不在 runtime/peer 容器内 | ● | 狱警不住牢房这条结构成立；差别是它们与 cell 同在一个 compose 网络命名空间体系里，靠网络分区而不是同机不同信任域 |
| 3 | Runtime cell | `hatch-runtime` 容器：主 agent 本地端 + reviewer + mailbox | ● | mailbox 带回执、按消息编号去重；持久发件箱在 sentinel 那边（`outbox` 表，送到为止、最多一天）；主 agent 本人（编排）在宿主机 LangGraph 后端，runtime 只是它的本地执行端，与原图三层划分一致 |
| 4 | Peer cell（每对话一个） | `hatch-peer-bob`、`hatch-peer-alice` 两个容器 | ● | 各自独立网络（peerzone / peerzone2）、独立 share/mail 卷、只读根等硬化；原图是「来一个对话现造一个」，这里是预置两个（控制器现造未做） |
| 5 | Peer 的两条单行道 | peer 只能经 edge/sentinel 转发提议与发信，无直连 runtime 的路由 | ◐ | 用 HTTP 经 sentinel 转发近似 SEQPACKET socketpair 的「提议→审查→放行」语义，通道技术不同 |
| 6 | Peer → authd 无路 | 网络分区：peer 所在网络到不了 authd，探针实测 unreachable | ● | `examples/isolation/network.sh` 六个负面对照实验逐项验证「没有路」 |
| 7 | 混合 Noise + ML-KEM + AES-GCM | edge/peer 的 `transport.py`：X25519 + HKDF-SHA256（问、答各派生一把密钥）+ AES-256-GCM（cryptography 库） | ◐ | 标准原语、握手形状（票据+证明+序列）都在；没有混入 ML-KEM 后量子那一半 |
| 8 | 对陌生人沉默 | 未知 connection / 坏证明 / 未知会话 → 零字节回应 | ● | M4 实测 |
| 9 | BPF 只许 :443 | 对外只发布 edge 一个端口（:18088） | ◐ | 效果近似（对外面只有一个海关），没有真 BPF 程序 |
| 10 | authd 按连接密钥、无读出接口 | `hatch-authd`：连接密钥按连接分开（bob-link / alice-link）；只有验签/兑换面，无任何返回明文的 API | ● | 撤销是**即时查**（比原图 2.5 分钟节奏更严，故意的不同，已在此注明） |
| 11 | 5 分钟准入票（只拒不授） | authd 签发 HMAC 票据，TTL 300 秒，握手必须出示 | ● | M4 落地；票据校验失败即沉默（见 #8） |
| 12 | Sentinel 审查（scope/哈希绑定/内核身份） | `hatch-sentinel`：每 caller 一份 scope（读托管 PG，`policy.json` 只作引导）；`POST /human-decision` 审批绑内容哈希；全量审计链；沙箱伪造 caller 被拒 | ◐ | scope、哈希绑定、审计都是真的；**调用方身份靠各自的口令（`X-Caller-Token`）+ 网络位置，不是 cgroup 钉死 + 内核打戳——这是全工程最大的简化** |
| 13 | 控制面只存元数据 | 宿主机 `controlplane/server.py`（:19090）：注册表只有连接元数据；同伴关系走「邀请 → 双方核对确认 → 激活 → 结束」，每段有代次（[docs/peer-lifecycle.md](docs/peer-lifecycle.md)） | ● | 用测试载荷 grep 验证注册表零内容命中；注册/签票/隔离/恢复四件事可操作，隔离 alice 后其实测发信失败（M5） |
| 14 | 存储三隔间 | 10 个 Docker 卷分工：home_data / pg_data / authd_secrets / state_data / bob_share / alice_share / bob_mail / alice_mail / 家目录和沙箱的文件（2026-12-30 起都在 R2，见 [docs/storage-layer.md](docs/storage-layer.md)） | ● | 凭据卷只有 authd 挂载；状态卷在盒子外；家目录卷跨容器重建保留 |
| 15 | 外置账本 + 换机续跑 | 宿主机 `examples/teaching-orchestrator/orchestrator.py`（账本 `examples/teaching-orchestrator/state.json`）+ LangGraph SQLite checkpointer | ● | M2 换代演练实测：先拆掉整套「VM」，编排层 6 次等待重试后恢复，3/3 载荷恰好送达一次；已知边界：杀掉瞬间正飞行的那一发（SendUnknown）未在真容器上构造出来，代码路径在，靠假故障测试覆盖 |
| — | 审批卡（用户在主聊天里批） | LangGraph `interrupt` + edge `/human-decision` + 主 agent 令牌 | ● | M1 四用例实测：普通消息直达、敏感消息触发审批卡、批准才送达、拒绝不送达 |
| — | Sandbox（agent 的执行场地） | `hatch-sandbox` 容器（M6） | ● | 邻居只有 sentinel 和出口门；镜像只读、可写层用完就换、/tmp 在内存、工具盘只读，只留装软件要的权限；持久 shell 会话、技能存取、文件区；每次执行过 sentinel 审计；主 agent 经 `sandbox_exec` 工具调用。结论：不需要接 E2B 云——它的核心（隔离执行+会话+技能）本地已等价实现，它多出的 Firecracker/快照/云规模正是本工程已声明的简化项 |
| — | host services（推理/安全桩） | `hatch-hostsvc` 容器 | ◐ | 只对 sentinel 开门；推理是桩（真模型在编排层经 magpie 接入），安全检查是真的小模型（经 magpie，没有结论就扣下） |
| — | postgres（系统状态） | `hatch-postgres` 容器 + 独立卷 `pg_data`（M7 进栈）：连接/授权/规则/消息四张表 | ● | 数据真在 postgres 里、独立卷持久、换机演练中被恢复核对读回；这个容器现在只用于离线播种和演练，系统状态的权威是托管 PG，sentinel 的策略与批文都读那里；sentinel 审计仍在 state 卷 |

### 安全盒（Secure Vault）：原图 authd 的凭据面，我们做成了条目化保险库 v2

规格全文：`docs/secure-vault-spec.md`。要点（新项目做凭据存储时逐条对照）：

- **只用不读**：agent 侧没有任何接口能拿回明文；兑换出的明文只进 `loginagent` 的填充动作，agent 只收到回执 `{filled, site, username_hint}`，回执里带审计行哈希，可回查
- **写读分离**：只有用户本人在客户端直写（宿主机回环 :18081 的写入面 + `tools/vault_admin.py`）；agent 连写入面都够不到（网络分区）
- **条目结构**：每条目一把 DEK，DEK 被 KEK 包裹；库文件里只有密文（实测 grep 明文零命中，含对照组）
- **一次性令牌**：兑换令牌 ≤120 秒、绑定 条目 + origin + 兑换者 + 会话，origin 精确匹配（防钓鱼站点骗填）
- **审计**：哈希链审计日志，每条回执可验；`examples/isolation/vault.sh` 验收全过（10 负面 + 3 正面用例，规格里列明）
- **已声明的差距**：KEK 是一个文件（生产应进 HSM/安全芯片）；AEAD 是教学构造（生产换 AES-GCM/ChaCha20-Poly1305 标准库）；调用者身份靠约定（见 #12）

## 三、里程碑完成情况（2026-12-24，全部实测验收）

- **M1 主 agent 上岗**：审批通道打通（哈希绑定的人工决定），四用例过
- **M2 VM 换代演练**：拆机→等待→续跑→恰好一次，过（边界见总表 #15）
- **M3 第二个 peer**：Alice 独立 cell 上线；按连接密钥、准入票、按 caller 的发送策略（Alice→Bob 被拒实测）
- **M4 Peer Transport**：握手（票+证明）、序列防重放、陌生人沉默、吊销演练（吊销 bob-link 后其实测被拒、恢复后可用）
- **M5 控制面**：元数据注册表、隔离/恢复可操作且实测生效
- **M6 Sandbox**：隔离执行 cell 上线，验收 7/7（含伪造 caller 被拒）
- **M7 持久化与换机恢复**：真 postgres 进栈（系统状态仓）；20 步长任务中途冻管线+拆机，编排层等待后续跑、20 条恰好一次，三块持久数据完好、overlay 临时文件消失；演练撞出并修复了 sentinel 状态文件非原子写被 SIGKILL 截断的真故障。详解 `docs/persistence-and-recovery.md`
- **M8 家目录即服务**：NFS 文件服务容器（EFS 形态）上线，家目录改为网络挂载、与 VM 生命周期分离；旧数据已迁入，演练 5/5。云化映射见 `docs/cloud-deployment.md`

## 四、周边组件（同一套复刻的其它仓库）

- **编排层 / 主 agent**：[Camusama/agent-backend](https://github.com/Camusama/agent-backend) — LangGraph 后端（:2024），SQLite 对话持久化，工具集 `check_order / ask_peer / message_peer / sandbox_exec / save_skill / run_skill / list_skills / voice_agent`；架构说明在其 `docs/ARCHITECTURE.md`（三层划分、安全盒在工具层的接法）
- **前端**：[Camusama/agent-chat-ui](https://github.com/Camusama/agent-chat-ui) — 聊天页 + 15 类设置页复刻（安全盒 UI 在「安全存储」类里，走服务端代理、令牌不进浏览器）；斜杠技能（沙箱真执行、结果写回线程）；页面语音模式（同一线程同一 agent，本机 Whisper 识别 + Piper 朗读）
- **Voice 子 agent**（在 agent-backend 的 `voice/`）：Pipecat 1.19 管道 + **快慢脑**——快脑（haiku 档）实时接话垫场，难事委派慢脑（= 主 agent 本人）后台办理、结果回注播报；Twilio 外呼面已备，差使用者自己的 Twilio 凭据；公网入口在接 Twilio 之前先撤下
- **开发基建**：Cloudflare 命名隧道 `muse-replica`（公网只有 `replica.896324.xyz` 主前端；后端只听本机，`api.896324.xyz` 已于 2026-12-29 撤下）——本地页面只能经隧道被外部浏览器检查

## 五、差距清单与升级路径（新项目按这个顺序补）

从信任根往上，越靠前越该先做：

1. **真密码学**：通道已是 X25519 + AES-GCM，还差 ML-KEM-768 混合与 Noise 框架；安全盒的 AEAD 仍是手写教学构造
2. **真 cell**：Docker 应用容器 → systemd-nspawn 系统容器或 Firecracker microVM；黄金镜像只读根、签名发放（镜像分层：信任根镜像 / cell 镜像 / 持久卷 / 一次性 overlay，见本仓库根目录的架构详解沉淀）
3. **内核级身份**：口令认人 → cgroup 路径钉死 + pidfd / SO_PEERPIDFD + PeerAcl，Sentinel 的信任根从令牌换成内核打戳
4. **KEK 进硬件**：文件 → HSM / 安全芯片 / 云 KMS 的不可导出密钥
5. **BPF 出口过滤**：只发布一个端口 → 节点级 BPF 只许 :443 出网
6. **真网关通道**：HTTP 转发 → SEQPACKET socketpair 提议通道
7. **真状态库**：已完成，连接、授权、等级、批文都在托管 PG；审计日志还在 state 卷
8. **peer 控制器**：预置两个 peer → 按 conversation 现造现毁的控制器（类 K8s Operator / Job 模式）
9. **规模与多租户**：单机单用户 → 控制面调度多台 VM、按 VM ID 路由、按需开机关机
10. **撤销节奏**：本实现是即时查（更严）；若要严格对原图，改 2.5 分钟轮询并评估窗口期风险


## 快速开始

```bash
tools/gen_secrets.sh             # 第一次用：生成根 .env 里的口令
docker compose up -d --build     # 起整套“VM”
python3 examples/teaching-orchestrator/agent.py   # 教学版编排层走一遍五步（主 agent 见 agent-backend/README.md）
bash examples/isolation/network.sh   # 六个负面对照实验 + 审计日志
bash examples/isolation/vault.sh     # 安全盒 v2 验收（含上面两项的回归）
docker compose down              # 停。注意：不带 -v 时家目录卷还在
```

## 结构

```
hatch-os-lab/
├─ docker-compose.yml        一台“VM”的全部定义：网络分区 + 卷分区 + 硬化
├─ examples/teaching-orchestrator/   教学版编排器
│  ├─ agent.py               顺序执行的演示脚本（VM 之外，跑在宿主机上）
│  └─ orchestrator.py        带账本的教学版：规划、agent loop、checkpoint 续跑、等 VM 回来
├─ agent-backend/            编排层：主 agent（LangGraph）
│  └─ src/
│     ├─ agent/              Agent 自己的事：想什么、准不准做、记在哪、派给谁
│     └─ integrations/       外部的东西怎么用：E2B、Sprites、R2、HatchOS VM，各一个文件夹
├─ agent-chat-ui/            前端
├─ controlplane/             连接管理：同伴关系的生命周期、发票、隔离（宿主机 :19090）
├─ db/                       建表的唯一入口
├─ services/
│  ├─ */httpjson.py          收发 JSON 的共用底座，各服务一份、逐字相同
│  ├─ edge/                  唯一对外入口（:18088）
│  │  ├─ app.py              路由
│  │  ├─ upstream.py         身后各服务的地址与调用
│  │  ├─ peer_session.py     和 peer 的加密会话
│  │  └─ transport.py        通道用的密码学原语（peer/ 有同一份）
│  ├─ authd/                 Secure Credential Storage v2：条目化安全盒
│  │  ├─ app.py              使用面 :8001 + 写入面 :8007
│  │  ├─ store.py            条目库 + 哈希链审计
│  │  └─ crypto.py           教学版 AEAD 替代构造
│  ├─ loginagent/            登录代理：唯一能兑换到明文的组件
│  ├─ sentinel/              Sentinel：scope 审查、审批哈希绑定、审计
│  │  ├─ app.py              路由与裁决
│  │  ├─ approval.py         审批裁决表（与编排层逐字相同）
│  │  ├─ policy_store.py     范围与等级：从 PG 定时刷新；policy.json 是引导文件
│  │  ├─ approval_store.py   批文：登记、核销
│  │  ├─ sandbox_zone.py     认出沙箱区来的请求、env 对应哪台沙箱
│  │  └─ forward.py          放行之后怎么转发
│  ├─ sandbox/               Sandbox cell：app.py 路由，runner.py 跑命令，software.py 装过的软件
│  ├─ fileserver/            文件服务：r2api.py 直接读写 R2，并登记每块盘归哪台机器用
│  ├─ homedisk/              用 JuiceFS 把 R2 上的盘挂成机器的家目录 ~（E2B 和 HatchOS VM 共用）
│  ├─ egressgate/            出口门：沙箱出网的白名单代理
│  ├─ runtime/               Runtime cell：主 agent 本地端 + reviewer + mailbox
│  ├─ peer/                  Peer cell：对外会话 worker（Bob、Alice 同一份代码）
│  └─ hostsvc/               host services：推理的桩 + 安全检查（小模型），只对 sentinel 开门
├─ tools/vault_admin.py      模拟“用户本人在客户端直写”，走宿主机回环 :18081
├─ docs/secure-vault-spec.md 安全盒实现规格 v1.0
└─ examples/isolation/       隔离和安全盒的对照实验
```

## 与原图的对应和简化

| 原图 | 这里 | 简化了什么 |
|---|---|---|
| VM | 一份 docker compose | 原图用真 VM 做用户间隔离，这里用 compose 做单机教学 |
| nspawn cell | Docker 容器 | 同为 namespace + cgroup 隔离；nspawn 是系统容器（有 init），这里是应用容器 |
| Runtime / Peer cell | runtime / peer-bob / peer-alice | peer 在原图里是“一个 conversation 一个”由控制器现造；这里预置 Bob、Alice 两个，各自独立网络与卷，控制器现造未做 |
| hatch-authd | authd + loginagent | 连接密钥已按连接分开（bob-link / alice-link）并有准入票据（M3/M4）；撤销是即时查，严于原图的 2.5 分钟节奏，见“安全盒 v2”一节 |
| Sentinel 的内核打戳 / cgroup 钉身份 | 每个调用方一把口令 + scope | 这是本实现最大的简化：真系统靠内核认人，这里靠口令。自报的 caller 一律不认，`examples/isolation/network.sh` 实验 4 就是拿 Bob 的口令自报主 agent，被按 Bob 拒绝 |
| SEQPACKET socketpair 网关 | HTTP 经 sentinel 转发 | 语义近似（提议 -> 审查 -> 放行），通道技术不同 |
| postgres（连接/规则/消息） | 托管 PG；审计日志在 sentinel 的 state 卷 | 状态在盒子外、持久层，结构位置一致 |
| hybrid Noise 通道（ML-KEM-768 + P-521） | edge ↔ peer 的 X25519 + AES-GCM 通道 | 没有后量子那一半；其余服务间仍是明文 HTTP |
| BPF 只许 :443 出网 | 对外只发布 edge 一个端口 | 效果近似：对外面只有一个海关。authd 写入面的 18081 只绑宿主机回环，局域网连不上 |

## 开源世界里对应的现成件（调研结论）

没有哪个开源仓库把整套做完，最接近的拼装路线：

- 编排 + 沙箱供给：[E2B](https://github.com/e2b-dev/E2B)（Firecracker microVM，agent 在外、沙箱是工具的标准实现）
- 沙箱平台（含 egress sidecar + Credential Vault）：[OpenSandbox](https://github.com/opensandbox-group/OpenSandbox)
- K8s 声明层：[kubernetes-sigs/agent-sandbox](https://github.com/kubernetes-sigs/agent-sandbox)（Sandbox CRD）
- 本机 microVM：[microsandbox](https://github.com/superradcompany/microsandbox)（libkrun，Mac 可跑）
- 隔离底座：[firecracker](https://github.com/firecracker-microvm/firecracker)、[gVisor](https://github.com/google/gvisor)、[kata-containers](https://github.com/kata-containers/kata-containers)
- 系统容器本体（原图 cell 的实现）：[systemd](https://github.com/systemd/systemd) 的 nspawn + mkosi 做镜像
- 密钥层顶替 authd：[HashiCorp Vault](https://github.com/hashicorp/vault) 的 Transit 引擎（只签名/验签、永不导出）
- 策略网关顶替 Sentinel：[agentgateway](https://github.com/agentgateway/agentgateway)（+ OPA）

原图最定制的三件在开源界没有对应物，只能自研：按连接的密钥证明与撤销、靠 cgroup/内核打戳的调用方身份、两台用户 VM 间的准入票据 + 混合 Noise 对等传输。

## 安全盒 v2（2026-12-24）

authd 已按 docs/secure-vault-spec.md 第 11 节升级：条目化保险库（一條一钥、KEK 包裹）、
使用面只出标签、一次性令牌 + 登录代理（services/loginagent）填充、写入面只走宿主机
回环管理口（tools/vault_admin.py 模拟客户端直写）、哈希链审计、删除即时生效。
验收脚本：bash examples/isolation/vault.sh（八步，含明文零命中对照实验）。

### 条目

authd 的卷 `/secrets` 里有三个文件：`kek`（主密钥）、`entries.json`（条目）、`audit.log`（审计）。
条目的 id、标签、打码账号、绑定 origin、状态是明文，账号和密码是密文。密文绑定条目 id 和 origin，
搬到别的条目下就解不开。

首次启动会自动建一条内置条目 `peer-link`，`/sign`、`/verify`、`/info` 用的就是它。从 v1 升级时沿用
旧的 `peer.key`，指纹不变；确认能从条目里解出同一把密钥后，才删掉那个明文文件。
`peer-link` 没有轮换接口，动了它会让投递永久中断，所以不允许编辑或删除（控制面的连接隔离/恢复是另一条通道）。

登录条目是普通的增删改查：删除 = 条目连同密文和 DEK 一起从 `entries.json` 消失，不留 revoked 行，只在审计里留墓碑；
更新 = 标签、绑定站点、账号、密码都可改，密码只能重新输入覆盖；改了后三项就在盒内重新密封并换新 DEK。

### 两个面

| 面 | 接口 | 谁能调 |
|---|---|---|
| 使用面 :8001（不映射到宿主机） | `GET /entries`、`POST /request-use`、`/sign`、`/verify`、`/info`、`/health` | trusted 网内的服务 |
| | `POST /redeem` | 只有登录代理（请求头 `X-Login-Agent-Token`） |
| 写入面 :8007（宿主机 `127.0.0.1:18081`） | `GET` / `POST /admin/entries`、`POST /admin/entries/update`、`/admin/entries/delete`、`GET /admin/audit` | 用户本人（请求头 `X-Admin-Token`） |

`/request-use` 返回一次性令牌和一个会话标识，兑换时两者都要带上。令牌 120 秒过期；
身份、会话、时效任一不符，令牌当场作废。

### 登录代理

agent 或 runtime 只调 `loginagent:8008/fill`，传 `{entry_id, origin}`，收回
`{filled, site, username_hint}`。申请、兑换、填进模拟页面都在代理内部完成，明文不出代理。

### 客户端 CLI

```bash
tools/gen_secrets.sh                                         # 第一次用：把根 .env 里缺的口令随机补上
export VAULT_ADMIN_TOKEN=$(sed -n 's/^VAULT_ADMIN_TOKEN=//p' .env)
python3 tools/vault_admin.py add --label bestbuy.com \
    --username someone@example.com --origin https://www.bestbuy.com   # 密码交互输入，不回显
python3 tools/vault_admin.py list
python3 tools/vault_admin.py delete <entry_id>
python3 tools/vault_admin.py audit
```

### 已声明的简化

**不要往里存真密码。** 与规格和真系统的差距：

1. **加密是教学版 AEAD 替代构造**：HMAC 派生密钥流 XOR + HMAC 标签（encrypt-then-MAC），
   因为标准库没有 AEAD。真系统用 AES-256-GCM / XChaCha20-Poly1305。
2. **登录代理的身份靠共享令牌**：谁拿到 `LOGIN_AGENT_TOKEN`，谁就能冒充它。真系统靠进程身份
   （cgroup / pidfd）或 mTLS。两个令牌都从根 `.env` 注入（`tools/gen_secrets.sh` 生成），真系统走安全注入。
3. **删除没有名单同步**：规格第 11 节第 5 步是 sentinel 缓存撤销名单、定期同步。这里每次申请和兑换
   都由 authd 本地判断，删除立即生效，已发出的令牌也作废；相应地，没有演示多个使用点之间的同步延迟。
4. **KEK 是卷里的一个文件**：能读整个卷的人就能解密。真系统放 HSM / KMS。
5. **写入面在容器网内没有隔离**：回环映射只挡宿主机外面，trusted 网里的服务仍连得上 8007，
   只靠管理口令拦。口令在根 `.env` 里，宿主机上能读这个文件的程序也能拿到。
6. **服务间是明文 HTTP**：`/redeem` 的响应会经过 trusted 网。真系统走本地 socket 或 mTLS。
7. **审计没有外部锚点**：哈希链能发现中间被改、被删，但挡不住能改写整个文件的人截掉末尾或重算整条链。
8. **没做逐次审批、限速告警**：它们不在这次的任务范围里。

> **先看位置图**：[docs/architecture-by-placement.md](docs/architecture-by-placement.md) 按部署位置组织全图——哪些在 VM 里、哪些在编排层（K8s 形态）、哪些在两者之外（存储与凭据服务）。
