# 复刻路线：以 Meta《How We Built Muse Network》为蓝本

目标（用户 2026-12-24 定）：用 agent-chat-ui（前端）+ agent-backend
（LangGraph 后端）+ hatch-os-lab（VM 内各 cell），把文章里那套架构
和 agent 的行为完整复刻出来。不是画图对照，是能跑、能验、能拆的实物。

## 一、目标架构（文章原图）与我们的对应物

| 文章组件 | 我们的对应物 | 状态 |
|---|---|---|
| 每用户一台 VM | Colima/Docker 宿主 + compose 工程 | 有（教学等价） |
| Runtime cell（hatch daemon、主 agent 本地执行端、reviewer、outbox/mailbox） | hatch-runtime 容器 + 宿主机上的 LangGraph 后端 | 部分：mailbox 有；主 agent 与 runtime 的分工在 M1 打通 |
| Peer cell（每对话一个，worker+executor，独立命名空间/只读 root） | hatch-peer-bob 容器 | 有一个；M3 扩到多个并行 |
| Edge + Peer Transport（TLS+混合 Noise、ML-KEM-768+P-521、HMAC 证明、对未知 key 静默） | hatch-edge 容器 | 只有形状：签名/验签有，Noise 握手与静默策略在 M4 |
| hatch-authd（按连接密钥、撤销 2.5 分钟一查、无读出接口） | hatch-authd v2（安全盒） | 超出原图：条目化保险库已完成；连接密钥与撤销节奏在 M4 对齐 |
| Sentinel（scope、哈希绑定审批卡、cgroup 钉死调用方、请求全审） | hatch-sentinel 容器 | scope/哈希绑定/审计有；人工审批决定通道在 M1；cgroup 身份是已声明的简化 |
| Muse 后端（连接记录、唤醒 VM、撤销/隔离、5 分钟准入票、永不见消息） | 尚缺 | M5 新建 control-plane 服务 |
| 编排层在 VM 之外（调度、上下文、任务账本、VM 换代续跑） | agent-backend（LangGraph）+ SQLite checkpointer + orchestrator.py | 账本与持久化有；VM 换代演练在 M2 |
| 审批卡（内容哈希绑定，用户在主聊天里批） | LangGraph interrupt + 前端 | M1 打通 |

## 二、里程碑（按依赖顺序，不跳级）

- **M1 主 agent 上岗**（✅ 2026-12-24）：LangGraph 后端成为主 agent：工具 ask_peer /
  message_peer 经 edge→peer→sentinel 全链路发消息；reviewer 扣下时
  用 interrupt 把审批卡弹到前端，用户批/拒后经 sentinel 的人工决定
  通道执行。验收：正常消息直达、敏感消息停在审批、批准后投递且
  收件箱可查、拒绝则永不投递，四条全过。
- **M2 VM 换代演练**（✅ 2026-12-24）：任务进行中 docker compose down 重建整套“VM”，
  主 agent 靠 SQLite 账本 + 家目录卷恢复，任务续完且不重复投递。
  决定性版：先拆 VM 再启任务，等待日志与零重复双证据（m2-drill3.sh）。
- **M3 多 peer cell**（✅ 2026-12-24）：第二个 peer（alice）上线，独立网络/scope/连接钥匙；
  peer 经 edge 中转互发消息（runtime 只管 user 信箱），互不能直连
  （四路直连探针全断）；scope 分化：alice 不能给 peer 发消息。
- **M4 传输与凭证对齐原图**（✅ 2026-12-24）：edge↔peer 握手
  （DH + 转录哈希 + HKDF 的教学等价，非 X25519+ML-KEM）、密文帧 +
  序号防重放、authd 按连接发钥 + 准入票（5 分钟）、撤销即刻生效
  （各检查点实时查 authd，强于原图 2.5 分钟节奏）、
  对未知连接/假证明/未知会话静默丢弃（零字节关连接）。
- **M5 控制面**（✅ 2026-12-24）：controlplane/server.py（宿主机）：
  连接注册表、领票、隔离/恢复开关；只见元数据——grep 其注册表
  与日志，消息明文零命中（已实验验证）。

- **M6 Sandbox 执行面**（✅ 2026-12-24，用户追加）：第 9 个 cell，
  对照 E2B / OpenAI Sandbox Agents 的形状：harness 在外、compute 在内；
  持久 shell 会话（命令 loop）、技能库存取与运行、超时与输出上限、
  每次执行过 sentinel 审计；沙箱发起的请求被 sentinel 按来源拒绝
  （防伪造 caller）。E2B 本身不接：核心已等价，多出的 microVM/快照/
  云规模属已声明简化，详见 PROCESS.md。

## 四、当前状态（2026-12-24 晚）

五站全部完成并各自实测。整套系统：8 个容器（authd、loginagent、
sentinel、hostsvc、runtime、peer-bob、peer-alice、edge）+ 宿主机上
LangGraph 主 agent（SQLite 持久化）+ agent-chat-ui 前端（安全盒设置）
+ 控制面。遗留：真模型联调需用户在 Mac 上重新登录 magpie 的
Claude Code（登录过期，与本复刻无关）；LangSmith 云端轨迹 403
待用户换 workspace 正确的 key。

## 三、规矩（不因赶进度放松）

- 每步验收用真实运行证据，不用“代码看起来对”。
- 已声明的简化（教学 AEAD、令牌代 cgroup 身份等）继续如实标注，
  复刻的是架构与行为，不冒充生产级密码学实现。
- 每次改完代码提交 GitHub（用户 2026-12-24 定的规矩）。

## 附：真实 JSON 实例

路线图全部里程碑跑完后，舰队在 `docker compose ps` 里的
样子（2026-12-25 夜，12 个服务全 running，节选三行原样 +
总数）：

```json
{"Service": "edge", "Image": "hatchos/edge:1.0", "State": "running", "Publishers": [{"URL": "0.0.0.0", "TargetPort": 8006, "PublishedPort": 18088, "Protocol": "tcp"}]}
{"Service": "egress-gate", "Image": "hatchos/egressgate:1.0", "State": "running", "Publishers": []}
{"Service": "postgres", "Image": "postgres:16-alpine", "State": "running", "Publishers": []}
```

同批在册的其余 9 个：authd、fileserver、hostsvc、loginagent、
peer-alice、peer-bob、runtime-cell、sandbox、sentinel。
