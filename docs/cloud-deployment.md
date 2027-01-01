# 云化部署：把这一整套映射到市面上的云服务

> 2026-12-31 补：下文讲的自制文件服务（Ganesha、活盘 livedisk、本地卷）都已去掉，文件现在怎么存见 [storage-layer.md](storage-layer.md)。留作研究记录。

> 问题：lab 里每个部件搬到云上到底是什么形态——是 Pod、是托管服务、
> 还是独立的存储服务？家目录对应市面上的什么东西？
> 结论先行：**编排层是无状态 Pod 阵列；PG 是托管数据库服务（不是 Pod）；
> 家目录是网络文件系统/块存储卷（不是对象存储）；对象存储只配放快照和大文件。**

## 对照表

| lab 里的部件 | 云上的形态 | 市面产品（举例） | 为什么是这个形态 |
|---|---|---|---|
| 编排层 orchestrator（LangGraph 后端） | 无状态容器，N 副本 + 负载均衡 | K8s Deployment（EKS/GKE）、Cloud Run、Fly Machines；副本数随便设，4 个就是 replicas: 4 | 状态全在 checkpointer 里，pod 只是算力，死哪个都行 |
| LangGraph checkpoint / 账本 | 托管 Postgres 里的一组表（thread_id 做键） | 同下行 PG | 任何 pod 都能把任何一条线读出来续跑，不需要粘性会话 |
| 系统状态 PG（连接/授权/规则/消息） | **托管数据库服务，不是自己运维的 Pod** | **Supabase**、Neon、AWS RDS、Cloud SQL | 它是全系统唯一有状态的核心层；备份、HA、故障切换是这类服务的本职。自己拿 Pod 跑 PG 等于把 HA 责任背回自己身上，和云化的目的相反 |
| 家目录（用户数据） | **网络文件系统 / 块存储卷**，开机时挂载 | AWS **EFS**（NFS，多机可挂）、AWS **EBS**（块卷，一次挂一台）、GCP Filestore / Persistent Disk | 见下节：家目录要的是文件系统语义，不是对象语义 |
| 家目录的快照/备份、大文件、附件 | 对象存储 | AWS S3、Cloudflare **R2** | 便宜、耐久、按量；只放整块的 blob，不当工作区 |
| 用户 VM 与 cells | 每用户一台 VM/microVM，镜像启动 | EC2、Fly Machines、Firecracker（E2B/Fly 的底座） | 黄金镜像只读发放；VM 本地盘是临时的 |
| authd（凭据，只用不读） | 托管密钥服务 | AWS Secrets Manager + KMS、HashiCorp Vault、Supabase Vault | 信封加密、用时短期授权、明文不出服务，和安全盒规格是同一形状 |
| Edge / 传输入口 | 负载均衡 + TLS 终结 | ALB、Cloudflare（隧道/LB） | 无状态，纯转发与校验 |
| 控制面注册表（user → VM 端点） | 上述 PG 里的一张表 | — | 它本来就是系统状态的一部分 |

## 家目录到底是什么：文件系统，不是对象存储

家目录里跑的是真实程序：git、sqlite、编译器、各种 CLI。它们要的是
**POSIX 文件系统语义**：随机读写、原地改文件、rename 原子替换、文件锁、
目录层级、权限位、几万个小文件、低延迟。

对象存储（S3 / R2）一条都不满足：没有真目录（只有名字前缀）、不能原地
改一个字节（只能整对象重传）、没有文件锁、rename 是拷贝+删除、每次操作
都是网络往返的 API 调用。把家目录直接架在对象存储上，sqlite 和 git
这类程序会直接坏掉。

所以市面上的对应物是**和计算分离的存储服务**（正是 AWS 把 EC2 和
EBS/EFS 分成两个服务的原因）：

- **EBS 式块卷**：一块网络磁盘，挂给一台 VM 当 /home。换机 = 卸下旧机、
  挂上新机。单用户单 VM 的场景（原图正是）用这个最贴。
- **EFS 式网络文件系统**（NFS）：多台机器可同时挂，多个 cell 要共享
  家目录时用这个。

对象存储的正确位置在旁边：家目录的**定期快照**、大文件、附件、备份
往里放（耐久和便宜是它的长处），工作区本体永远在文件系统上。用 FUSE
把对象存储硬挂成文件系统（s3fs、mountpoint-s3）是便宜的近似，语义
打折，只适合读多写少的场景——Synora 用 FUSE 挂用户文件就是这一路，
代价它自己担。

**Cloudflare 的位置**：它的产品线里没有通用 POSIX 文件系统——R2 是
对象存储、D1 是 serverless SQLite。所以家目录本体放不了 Cloudflare；
R2 在这套架构里当快照/备份层正合适，入口和隧道继续用 Cloudflare。

## PG 用 Supabase 行不行

行，而且是顺理成章的选择：Supabase 就是托管 Postgres（自带连接池
Supavisor、备份、HA），系统状态那四张表和 LangGraph 的 checkpoint 表
都可以放进去，编排层 pod 通过网络连它、凭据按用户限定。它附带的对象
存储是 S3 语义，归到上面「快照和大文件」那一格，别拿它当家目录。

自己用 Pod 跑 PG 不是不行，但那就退回 lab 的形态了：单点、无自动切换、
备份自己管——云化要甩掉的正是这些。

## 一句话形状

算力（pod、VM）全部无状态、可替换、可水平加；
状态只住在三类托管存储里——**文件系统卷（家目录）、托管 PG（系统状态
与账本）、密钥服务（凭据）**——关联关系记在 PG 的账上，装配时生效。
这就是 M7 那套「三块持久 + 外置账本」换成云产品目录后的样子，机制没变，
变的是每块存储背后从「一个 Docker 卷」变成「一个有 SLA 的服务」。

## 本机同形实现（M8，2026-12-25 实测）

云上 EFS 的形态已在本机 1:1 复刻：新服务 `hatch-fileserver`（用户态
NFS 服务器 NFS-Ganesha 的容器镜像）把家目录以 **NFSv4** 导出——一份
导出表、一个用户一块，正对应 EFS 的文件系统/访问点；runtime 的镜像
开机先由 entrypoint 把它挂到 /home 才启动本体。旧家目录数据已从本地
卷迁入。`m8-drill.sh` 五项断言全过：/home 确为 nfs4 挂载、runtime 写
的文件在服务端立刻可见、runtime 杀掉重建后自动重新挂载且数据完好。
从此 lab 的家目录和云上一样是「一个独立的存储服务」，不再是计算端的
本地卷；VM 与存储的生命周期彻底分开。

## 附：真实 JSON 实例

托管 PG（Supabase）里 `connections` 表的两行（2026-12-25 夜
原样）——控制面的连接注册表真的住在云端数据库里，本机
postgres 只是镜像；sentinel 的执法读的就是这张表（经 grants
联动）：

```json
[
  { "alias": "bob-link",   "peer": "bob",   "status": "active", "created_at": "2026-12-25T23:24:52.814916+00:00" },
  { "alias": "alice-link", "peer": "alice", "status": "active", "created_at": "2026-12-25T23:24:52.814916+00:00" }
]
```

隔离演练时把 alice-link 的 status 改成 quarantined，alice 的
消息立刻被双层拦下（authd 不发准入票、sentinel 政策为空），
恢复 active 后即通——改的就是这一行。

## R2 快照已接通（2026-12-26）

家目录现在有定时的离机 tar 快照，由 fileserver 的 homeapi 打包并上传
（`services/fileserver/own_disk/r2snap.py`）。它和 livedisk 活盘是两回事：活盘是家目录本体，
快照是可以单独下载、用普通 tar 解开的时间点备份。

- **桶**：`hatch-home-snapshots`。同桶还有 `vol/`（活盘）和 `cf-fs/`，快照代码只碰 `snapshots/`。
- **对象键**：`snapshots/<snap_id>.tar.gz` 与 `snapshots/<snap_id>.json`。元数据最后上传，
  所以列得出来的快照，归档一定已在桶里。
- **接口**（都要 `X-Home-Token`）：`POST /snapshots/r2` `{name?}`、`GET /snapshots/r2`、
  `POST /snapshots/r2/<snap_id>/restore`。
- **定时**：`HOME_R2_SNAPSHOT_HOURS`，默认 24，0 为关闭。到期时间按 R2 里最近一份
  定时快照算，重启 fileserver 不会重新计时；失败 10 分钟后重试。
- **保留**：R2 上只留最近 7 份，手动和定时合并计数。本地检查点单独计数，不自动删。
- **打包前**先排空写暂存队列，30 秒排不空（通常是 VM 离线）就回 409；家目录卷没挂上回 503。
- **恢复**：下载后先核对 sha256，再走本地检查点同一条恢复路径；不动 `/export/.staged` 里已落盘的记录，
  未落盘的写标为 `superseded`。

真实元数据（R2 对象 `snapshots/20261227-051343-94e72d.json`）：

```json
{
  "id": "20261227-051343-94e72d",
  "name": "post-acceptance-clean",
  "created_at": "2026-12-27T05:13:44Z",
  "size_bytes": 11951,
  "files": 45,
  "source": "manual",
  "sha256": "7bc62d28f943b5e5edb141481d5579134203f94d850d4e6e8bd703858333c944"
}
```
