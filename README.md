# Hatch OS Lab

把《How we built Muse Network》那张架构图做成一个能在本机跑起来、能动手拆的教学实现。

- **Agent 层用 Python 随便写写**：所有服务只用 Python 标准库，零第三方依赖，每份代码一两百行以内，重点不在 agent 聪不聪明，在架构的骨架。
- **隔离是真的**：网络分区、卷分区、只读 root、capabilities 全 drop，都是 Docker 层面真实生效的，不是画在注释里的假隔离。`demo.sh` 里有六个负面对照实验，逐项验证“没有路”。
- **编排层在沙箱外**：`agent/agent.py` 跑在宿主机上，不在 compose 里。它只通过 edge 的一个端口跟整套系统打交道，证明“agent 是服务、sandbox 是它用的工具”。

## 快速开始

```bash
docker compose up -d --build     # 起整套“VM”
python3 agent/agent.py           # 宿主机上的编排层开始干活
bash demo.sh                     # 六个负面对照实验 + 审计日志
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
│  ├─ authd/                 Secure Credential Storage：只签名/验签，永不读出
│  ├─ sentinel/              Sentinel：scope 审查、审批哈希绑定、审计
│  │  └─ policy.json         每个 conversation 一份权限范围
│  ├─ runtime/               Runtime cell：主 agent 本地端 + reviewer + mailbox
│  ├─ peer/                  Peer cell：对外会话 worker（Bob）
│  └─ hostsvc/               host services：推理/安全检查的桩，只对 sentinel 开门
└─ demo.sh                   负面对照实验
```

## 与原图的对应和简化

| 原图 | 这里 | 简化了什么 |
|---|---|---|
| VM | 一份 docker compose | 原图用真 VM 做用户间隔离，这里用 compose 做单机教学 |
| nspawn cell | Docker 容器 | 同为 namespace + cgroup 隔离；nspawn 是系统容器（有 init），这里是应用容器 |
| Runtime / Peer cell | runtime-cell / peer-bob | peer 在原图里是“一个 conversation 一个”，这里先固定一个 Bob |
| hatch-authd | authd | 原图还有按连接密钥、2.5 分钟撤销检查；这里只保留核心语义：密钥不出盒 |
| Sentinel 的内核打戳 / cgroup 钉身份 | sentinel 的 caller 字段 + scope | 这是本实现最大的简化：caller 是自报的。真系统靠内核认人，这里靠约定，`demo.sh` 实验 4 测的是策略逻辑，不是身份真实性 |
| SEQPACKET socketpair 网关 | HTTP 经 sentinel 转发 | 语义近似（提议 -> 审查 -> 放行），通道技术不同 |
| postgres（连接/规则/消息） | sentinel 的 state 卷（JSON + 审计日志） | 教学版从简，结构位置一致：状态在盒子外、持久层 |
| hybrid Noise 通道（ML-KEM-768 + P-521） | 无（单机内网） | 跨机传输加密不在本实验范围 |
| BPF 只许 :443 出网 | compose 只发布 edge 一个端口 | 效果近似：对外面只有一个海关 |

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
