# 与 Fly.io Sprites 的对照

> Sprites 是 Fly.io 的 agent 沙箱产品（持久文件系统、检查点、休眠唤醒、Fork）。本项目多处行为以它为参照。本对照的 Sprites 侧数字来自 2026-12-26 在用户账号上的真实 demo 实测（`sprites-demo/`，全程 35 秒、全部断言 PASS）；本项目侧数字来自各批次的真实验收记录。宣传数字与实测数字分开标注，不混用。

## 行为对照

| 行为 | Sprites（实测） | 本项目（实测） |
|---|---|---|
| 创建环境 | 2.7 秒，起来即是可用的完整 Linux（Python 3.14 现成） | sandbox/peer cell 是预先起好的容器，工具调用时已在运行；fork 从检查点克隆 1.0–1.1 秒 |
| 检查点 | 约 1 秒整程（含网络往返；官方称服务端净耗时 300ms，本次计时分辨不到，未独立验证） | tar 快照打包家目录/沙箱（45 个文件约 12KB 级），秒级；R2 快照同管线多一步上传 |
| 恢复 | 4 秒；删除的文件回来、改过的文件逐字节对回、新建的文件消失（全或无语义） | 同语义：恢复前排空暂存写队列、排不空 30 秒回 409 拒绝；恢复后回读哈希核对 |
| 休眠 / 唤醒 | 官方称 warm 唤醒约 1 秒（本次未测）；彻底冷停后启动 3 秒，文件完好 | 闲置 15 分钟自动停容器（warden）；下一次工具调用自动唤醒，sandbox 约 0.9 秒、peer 约 1.2 秒（工具调用到结果的整程 1.2–1.4 秒） |
| Fork | 2 秒从检查点派生；派生机写入不回流原机 | 1.0–1.1 秒从检查点克隆独立容器+独立卷；隔离经实测（互写不可见、删后 env 被拒） |
| 持久性 | 盘独立于机器存活，冷停不丢 | 家目录在 R2 活盘（内容寻址块+世代 manifest），容器删除后仅凭 R2 重挂、哈希全对、fsck 干净 |
| 状态直读（不唤醒） | 无对应物：读文件要先有机器 | 有：编排层经文件服务 API 直读家目录（VM 关机可用）+ 离线直读工具 ldfs（fileserver 停机窗口实测哈希一致）——这是 Max Xu 那篇 FS-as-State 的主张，Sprites 没做 |

## 架构差异（为什么数字不能直接比）

- **Sprites 的状态在 Fly 的云里**：检查点/休眠是服务端能力，客户端只发 API；计费按存活与存储走。本项目的状态在用户自己的 Mac + R2/DO 上，机制全部自建（tar 快照、warden 停容器、活盘世代），没有服务端替你兜。
- **隔离强度不同**：Sprites 是 microVM 级隔离；本项目是同一 Colima 里的容器，共享内核（既定强度标准内的简化，见 completeness-audit）。
- **语义重心不同**：Sprites 的机器是「可丢弃的执行环境 + 持久盘」；本项目的 cell 还承载 peer 人格与子对话状态，休眠只停容器不丢卷，恢复靠外部账本而非快照——这是复刻 Muse Network 的要求，不是 Sprites 的模型。
- **可插拔方向**：VM 层正在抽成 provider 接口（本地实现与 Sprites 实现可切换，`VM_BACKEND` 开关），Sprites 在本项目里从「参照物」变成「一个可替换的后端」。

## 结论

Sprites 的四件套（检查点、恢复、休眠、Fork）本项目都有对应实现且实测数字同量级；本项目多出的是它没有的两样——**不唤醒的状态直读**与**自托管的活盘世代管理**；它多出的是 microVM 隔离与零运维的服务端。这份对照只下到行为与数字，不下「谁更好」的结论：两者的约束（托管云 vs 单机自托管）不同。

## 换成第三方沙箱：哪些平台自带，哪些仍是我们的

> 2026-12-29 逐项查两家官方文档写成，只读了文档，没有实测。Sprites 指现行的 Sprites 2。弹窗「VM 是什么」末尾那一小节是它的大白话版，改这里要一起改前端的 `arch-info.tsx`。

本项目按「服务 / 状态 / 计算」三类分，换掉的只是**计算**这一块。

### 平台自带

| 能力 | Sprites | E2B | 本项目现在的对应物 |
|---|---|---|---|
| microVM 隔离 | 有，每个一台专用 microVM [S1] | 有，Firecracker，各自内核 [E1] | 容器，共享内核 |
| 睡与醒 | 有，默认闲置 30 秒就睡，请求或命令来了自动醒；默认连进程一起保留 [S2] | 有，到时间可设成暂停，自动唤醒要打开；连内存一起保留 [E2][E3] | warden 停容器、`ensure_awake` 叫醒，进程不保留 |
| 检查点、恢复、复制 | 有，存文件系统和服务定义 [S3] | 有，快照含文件系统和内存，可从快照起新沙箱 [E4] | tar 快照、fork |
| 沙箱里的文件持久 | 有，默认耐久盘 [S4] | 有，随暂停保留；另有独立的卷，仍在内测 [E2][E5] | Docker 卷 |
| 出口网络策略 | 有，按域名放行或拒绝，在宿主机上执行 [S5] | 有，按 IP、网段、域名放行或拒绝 [E6] | egress 白名单 |
| 发命令的通道 | 有，exec 接口 [S6] | 有，`commands.run` [E7] | edge → sentinel → 守护进程 |

### 仍是我们的

- **agent loop**：两家提供的是跑它的地方，编排、派单、对话记录要自己做。
- **文件状态层**：两家的文件默认跟着沙箱走，E2B 睡着时读一个文件就会把它叫醒 [E3]，和「读文件不叫醒计算」相反。E2B 的卷可以不开沙箱直接读写 [E5]，方向一致，但还在内测，也不带我们的暂存、冲突检查和 R2 活盘。
- **authd 与同伴传输**：两家都能代存外部服务的密钥，出网时替沙箱带上 [S7][E8]，和 loginagent 的用途有一部分重叠。同伴之间的连接密钥、握手和加密往来，没有对应物。

### sentinel：一半重叠，一半不重叠

- **重叠**：隔离，以及管住沙箱能往哪里连。这一半平台有，而且在沙箱外面执行。
- **不重叠**：命令执行之前的审批。弹卡问主人、批文和内容哈希绑定、按对话定等级，两家文档里都没有找到平台级的对应功能。E2B 的 agent 集成示例里有逐次批准的写法，但那是应用自己的代码在做决定，不是沙箱替你审。
- 所以换平台时 sentinel 不能整个去掉。本项目切到 Sprites 时命令不经 sentinel，审批由后端 `vmops.py` 那一道负责（见 [vm-provider-layer.md](vm-provider-layer.md)）。

### 出处

- [S1] https://docs.fly.io/sprites/index.md
- [S2] https://docs.fly.io/sprites/concepts/lifecycle.md
- [S3] https://docs.fly.io/sprites/concepts/checkpoints.md
- [S4] https://docs.fly.io/sprites/sprites-2/disks.md
- [S5] https://docs.fly.io/sprites/sprites-2/egress-policies.md
- [S6] https://docs.fly.io/sprites/api/exec/execute-command.md
- [S7] https://docs.fly.io/sprites/concepts/connectors.md
- [E1] https://docs.e2b.dev/faq/security-and-compliance.md
- [E2] https://docs.e2b.dev/sandbox/persistence.md
- [E3] https://docs.e2b.dev/sandbox/auto-resume.md
- [E4] https://docs.e2b.dev/sandbox/snapshots.md
- [E5] https://docs.e2b.dev/volumes.md
- [E6] https://docs.e2b.dev/network/internet-access.md
- [E7] https://docs.e2b.dev/commands.md
- [E8] https://docs.e2b.dev/secrets/inject.md
