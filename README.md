# Hatch OS Lab

把《How we built Muse Network》那张架构图做成一个能在本机跑起来、能动手拆的教学实现。

- **Agent 层用 Python 随便写写**：所有服务只用 Python 标准库，零第三方依赖，每份代码一两百行以内，重点不在 agent 聪不聪明，在架构的骨架。
- **隔离是真的**：网络分区、卷分区、只读 root、capabilities 全 drop，都是 Docker 层面真实生效的，不是画在注释里的假隔离。`demo.sh` 里有六个负面对照实验，逐项验证“没有路”。
- **编排层在沙箱外**：`agent/agent.py` 跑在宿主机上，不在 compose 里。它只通过 edge 的 :18080 跟整套系统打交道，证明“agent 是服务、sandbox 是它用的工具”。

## 快速开始

```bash
docker compose up -d --build     # 起整套“VM”
python3 agent/agent.py           # 宿主机上的编排层开始干活
bash demo.sh                     # 六个负面对照实验 + 审计日志
bash demo-vault.sh               # 安全盒 v2 验收（含上面两项的回归）
docker compose down              # 停。注意：不带 -v 时家目录卷还在
```

## 结构

```
hatch-os-lab/
├─ docker-compose.yml        一台“VM”的全部定义：网络分区 + 卷分区 + 硬化
├─ agent/
│  ├─ agent.py               顺序执行的演示脚本（VM 之外，跑在宿主机上）
│  └─ orchestrator.py        真正的编排层：规划、agent loop、checkpoint 续跑、等 VM 回来
├─ services/
│  ├─ edge/                  Edge + Peer Transport，唯一对外入口（:18080）
│  ├─ authd/                 Secure Credential Storage v2：条目化安全盒
│  │  ├─ app.py              使用面 :8001 + 写入面 :8007
│  │  ├─ store.py            条目库 + 哈希链审计
│  │  └─ crypto.py           教学版 AEAD 替代构造
│  ├─ loginagent/            登录代理：唯一能兑换到明文的组件
│  ├─ sentinel/              Sentinel：scope 审查、审批哈希绑定、审计
│  │  └─ policy.json         每个 conversation 一份权限范围
│  ├─ runtime/               Runtime cell：主 agent 本地端 + reviewer + mailbox
│  ├─ peer/                  Peer cell：对外会话 worker（Bob）
│  └─ hostsvc/               host services：推理/安全检查的桩，只对 sentinel 开门
├─ tools/vault_admin.py      模拟“用户本人在客户端直写”，走宿主机回环 :18081
├─ docs/secure-vault-spec.md 安全盒实现规格 v1.0
├─ demo.sh                   负面对照实验
└─ demo-vault.sh             安全盒 v2 验收
```

## 与原图的对应和简化

| 原图 | 这里 | 简化了什么 |
|---|---|---|
| VM | 一份 docker compose | 原图用真 VM 做用户间隔离，这里用 compose 做单机教学 |
| nspawn cell | Docker 容器 | 同为 namespace + cgroup 隔离；nspawn 是系统容器（有 init），这里是应用容器 |
| Runtime / Peer cell | runtime-cell / peer-bob | peer 在原图里是“一个 conversation 一个”，这里先固定一个 Bob |
| hatch-authd | authd + loginagent | 连接密钥只有一条内置的 peer-link；撤销在 authd 本地即时判断，没有 2.5 分钟同步，见“安全盒 v2”一节 |
| Sentinel 的内核打戳 / cgroup 钉身份 | sentinel 的 caller 字段 + scope | 这是本实现最大的简化：caller 是自报的。真系统靠内核认人，这里靠约定，`demo.sh` 实验 4 测的是策略逻辑，不是身份真实性 |
| SEQPACKET socketpair 网关 | HTTP 经 sentinel 转发 | 语义近似（提议 -> 审查 -> 放行），通道技术不同 |
| postgres（连接/规则/消息） | sentinel 的 state 卷（JSON + 审计日志） | 教学版从简，结构位置一致：状态在盒子外、持久层 |
| hybrid Noise 通道（ML-KEM-768 + P-521） | 无（单机内网） | 跨机传输加密不在本实验范围 |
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
回环管理口（tools/vault_admin.py 模拟客户端直写）、哈希链审计、撤销即时生效。
验收脚本：bash demo-vault.sh（八步，含明文零命中对照实验）。

### 条目

authd 的卷 `/secrets` 里有三个文件：`kek`（主密钥）、`entries.json`（条目）、`audit.log`（审计）。
条目的 id、标签、打码账号、绑定 origin、状态是明文，账号和密码是密文。密文绑定条目 id 和 origin，
搬到别的条目下就解不开。

首次启动会自动建一条内置条目 `peer-link`，`/sign`、`/verify`、`/info` 用的就是它。从 v1 升级时沿用
旧的 `peer.key`，指纹不变；确认能从条目里解出同一把密钥后，才删掉那个明文文件。
`peer-link` 没有轮换接口，撤掉会让投递永久中断，所以不允许撤销。

### 两个面

| 面 | 接口 | 谁能调 |
|---|---|---|
| 使用面 :8001（不映射到宿主机） | `GET /entries`、`POST /request-use`、`/sign`、`/verify`、`/info`、`/health` | trusted 网内的服务 |
| | `POST /redeem` | 只有登录代理（请求头 `X-Login-Agent-Token`） |
| 写入面 :8007（宿主机 `127.0.0.1:18081`） | `GET` / `POST /admin/entries`、`POST /admin/revoke`、`GET /admin/audit` | 用户本人（请求头 `X-Admin-Token`） |

`/request-use` 返回一次性令牌和一个会话标识，兑换时两者都要带上。令牌 120 秒过期；
身份、会话、时效任一不符，令牌当场作废。

### 登录代理

agent 或 runtime 只调 `loginagent:8008/fill`，传 `{entry_id, origin}`，收回
`{filled, site, username_hint}`。申请、兑换、填进模拟页面都在代理内部完成，明文不出代理。

### 客户端 CLI

```bash
export VAULT_ADMIN_TOKEN=teaching-only-vault-admin-token   # compose 里的教学占位值
python3 tools/vault_admin.py add --label bestbuy.com \
    --username someone@example.com --origin https://www.bestbuy.com   # 密码交互输入，不回显
python3 tools/vault_admin.py list
python3 tools/vault_admin.py revoke <entry_id>
python3 tools/vault_admin.py audit
```

### 已声明的简化

**不要往里存真密码。** 与规格和真系统的差距：

1. **加密是教学版 AEAD 替代构造**：HMAC 派生密钥流 XOR + HMAC 标签（encrypt-then-MAC），
   因为标准库没有 AEAD。真系统用 AES-256-GCM / XChaCha20-Poly1305。
2. **登录代理的身份靠共享令牌**：谁拿到 `LOGIN_AGENT_TOKEN`，谁就能冒充它。真系统靠进程身份
   （cgroup / pidfd）或 mTLS。两个令牌都是写在 compose 里的教学占位值，真系统走安全注入。
3. **撤销没有名单同步**：规格第 11 节第 5 步是 sentinel 缓存撤销名单、定期同步。这里每次申请和兑换
   都由 authd 本地判断，撤销立即生效，已发出的令牌也作废；相应地，没有演示多个使用点之间的同步延迟。
4. **KEK 是卷里的一个文件**：能读整个卷的人就能解密。真系统放 HSM / KMS。
5. **写入面在容器网内没有隔离**：回环映射只挡宿主机外面，trusted 网里的服务仍连得上 8007，
   只靠管理口令拦。口令写在 compose 里，宿主机上能读这个文件的程序也能拿到。
6. **服务间是明文 HTTP**：`/redeem` 的响应会经过 trusted 网。真系统走本地 socket 或 mTLS。
7. **审计没有外部锚点**：哈希链能发现中间被改、被删，但挡不住能改写整个文件的人截掉末尾或重算整条链。
8. **没做逐次审批、限速告警、改密和删除**：它们不在这次的任务范围里。
