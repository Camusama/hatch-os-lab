# FS 即 State：本地复现记录（livedisk 离线层）

2026-12-26 夜实测。指导原则见 `docs/fs-as-state-guidance.md`（Max Xu 存算分离
文章提炼）；本文记录把那套东西在本地（Mac + Colima + R2）复现出来的实现、
证据与差距。实现代码在 `livedisk/v1/`：`ldfs/`（直读/直写工具）、
`ext4ro/`（纯 Go ext4 只读解析）、`vol/offline.go`（拼装与离线提交）、
`attach.sh`（按需附着）。证据在 `livedisk/v1/evidence/fs-state/`。

口径（用户定）：本套东西的性质是「本机零常驻、只依赖厂商托管存储层」——
读和写都只跟 R2 对话，本机不需要任何常驻进程。R2 在本架构中所处的位置，
与 Durable Objects 在 Max Xu 架构中所处的位置相同（同位）：都是厂商托管、
常开、不归我们运维的状态层。API 层的云端版（DO + R2）是并行线，
见 `docs/cf-fs-service.md`，不在本文范围。

## 要素对照

| # | Max Xu 要素 | 本地实现 | 实测证据 | 差距 |
|---|---|---|---|---|
| 1 | FS 是常驻 State，不开机可直读 | `ldfs ls/cat/stat`：凭 head/manifest 从 R2 拼镜像，纯 Go 解析 ext4，一次性进程、读完即退，不挂载、不经 fileserver | home-prod 停机演练：fileserver 停机窗口 12.1 秒内直读 `ld-switch-test.txt`、`inbox.log`，sha256 与停机前 runtime 经 NFS 读到的逐一相同（`evidence/fs-state/homeprod-downtime.log`） | 直读要把引用块全量拼到本地临时镜像（home-prod 512MiB 卷可接受）；没有按文件粒度只取所需块的优化 |
| 2 | 不开机可直写 | `ldfs put/rm/mkdir`：拼镜像 → fsck 验干净 → debugfs -w 用户态改 → 只传变化块 → 新 manifest → CAS 拨 head（`vol.CommitImage`） | test-v2 离线写：`generation 161 -> 162，变化块 2`；随后守护进程真挂载读回哈希一致、卸载 fsck 五段全过（`evidence/fs-state/offline-write.log`） | 只支持整文件 put/rm/mkdir，不支持原地改字节；带未重放 journal 的镜像直接拒绝，不做日志重放 |
| 3 | 写者纪律：在线卷不许离线碰 | 离线提交第一步抢租约：他人租约心跳新鲜（<90 秒）即拒绝，且拒绝发生在任何块上传之前；提交时再核 head 仍停在拼装时的世代，动过就拒绝 | 对正被 fileserver 挂载的 home-prod 试离线写，被拒：`租约由 df42d0868b15/... 持有，最后心跳在 18 秒前`，R2 无写入（同上证据文件 1a） | 租约仍只是「防自己重复挂载」级别（与 v1 拍板一致），真 fencing 靠 head CAS 兜底 |
| 4 | OS 是按需附着的 Compute | `attach.sh`：默认无执行容器常驻；attach 才拉起容器挂卷跑命令，退出自动卸载、删容器 | 见第 5 条的延迟实测；attach@head 跑完后容器无残留 | 未做 exec 时显式声明 CPU/内存规格（脚本里写死 512m）；粒度是「一次命令」而非每个 tool call |
| 5 | 验收看两段延迟 | attach.sh 内置计时：附着 = 脚本启动→探针读到工作区数据；交接 = 命令退出→detach 完成且 ldfs 直读到完整结果 | attach@head：附着 **2.375s**、交接 **10.174s**（其中 detach 段 8.607s，慢在守护进程收尾 flush 的元数据往返）；resume 路径：附着 **1.876s**、detach **0.155s**（`evidence/fs-state/attach-head.log`、`resume-gen161.log`） | 交接延迟明显比附着差一个量级，瓶颈与 v1 文档记录的「每代两次元数据 PUT」是同一个 |
| 6 | 续跑语义显式二分 | `attach.sh --gen N/--at 检查点` = resume@世代：拼那一代到 scratch 镜像、loop 挂载，写只落 scratch、退出即弃；`attach.sh`（无参）= attach@head：对主干最新世代新附着，写经 flush 提交成新世代。脚本第一行输出显式打印语义 | resume@161：162 代才离线写入的 `offline-write.txt` 在 161 视图里不可见；scratch 里写的 `scratch-only.txt` 主干上不存在、head 纹丝未动（175）。attach@head：能读到 `offline-write.txt`，新写 `attach-note.txt` 经 detach 后被 ldfs 直读到（同上两个证据文件） | 这里的 resume 是「文件视图绑旧世代」，不是进程级快照恢复——暂停的进程本身绑旧视图续跑仍未实现（与指导文档记录的差距一致） |
| 7 | 块设备交给 Guest 文件系统独占，在线路径不许用户态碰块 | 在线路径未动：仍只有 fileserver 特权容器挂 ext4，runtime 走 NFS、编排层走文件 API | home-prod 迁移与双脸现状见 `docs/r2-livedisk-v1.md` | **有意偏离**：离线路径（ldfs 写）是在用户态对「拼装出的镜像副本」做 debugfs 手术，正是 Max Xu 第 5 条主张警告的做法。本复现用三道闸兜风险：租约独占、改前/改后双 fsck、提交走块→manifest→head 的 CAS 顺序；且只在镜像 fsck 干净时才动手。风险没有消失：debugfs 对 ext4 结构的理解若有偏差，写坏的是整卷——所以离线写定位为低频的状态层操作，不是在线写路径的替代 |

## 真实实例

离线写前后 test-v2 的 head（`ldfs test-v2 head` 原样输出）：

```json
{ "generation": 161, "manifest_etag": "028184b7d09c57cf89a91223c770d903", "prev_generation": 160 }
{ "generation": 162, "manifest_etag": "dadda0837e7dbbebd993d78312dfd95b", "prev_generation": 161 }
```

演练期间 home-prod 的 head（现网在写，世代推进很快）：

```json
{ "generation": 2179, "manifest_etag": "2785dd3aac61d1f8ce550d7b845b60f4", "prev_generation": 2178 }
```

世代数说明：每次读写挂载+卸载+detach 的守护进程周期会因 ext4 日志与
超级块回写推进若干世代。test-v2 的轨迹：161（离线写前）→ 162（离线写）
→ 169（真挂载复核周期）→ 175（一次 attach 挂载周期）→ 182（attach@head
周期）。跳数来自挂载周期，不是离线写或 resume 造成的；resume 前后 head
同为 175，即第 6 条证据。

## 停机演练的附带记录（如实）

home-prod 停机直读本身全过（见第 1 条）。恢复阶段出现抖动：fileserver 于
05:05:08Z 被本任务之外的操作再次拉起（当时有多条线并行在这套栈上施工），
hatch-runtime 两次以 exit 137 退出（05:04:41Z、05:05:58Z），原因未由本
任务查实；每次拉起后 NFS 挂载与文件哈希均复核正常，前端 3080 返回 200。
exit 137 今晚也出现在 sandbox、peer-bob 等其他容器上，疑似 VM 内存压力
或并行线的 cell 管理动作，不归因于离线层。

## 没做的（如实）

- exec 规格显式声明、按 tool call 粒度的附着；
- 进程级续跑（进程快照绑旧文件视图）；
- 离线写的 journal 重放与字节级原地改；
- 整机断电、真断网、异机恢复——沿 v1 文档的未测清单，本轮仍未测。
