# R2 活盘后端 v1

2026-12-26。代码在 `livedisk/v1/`。阶段一在测试卷上演练（五项验收全过）；
阶段二已接现网：家目录迁到卷 `home-prod`，hatch-fileserver 已切换（见文末阶段二一节）。

一块 1 GiB 的 ext4 盘，持久状态只在 R2。和 [MVP](r2-livedisk-mvp.md) 比，
多了版本（每次提交是一代）、检查点与回滚、读回校验、防重复挂载。

## 机制

```
ext4 → /dev/nbd0（VM 内核）→ nbd-client → unix socket
     → nbdkit + livedisk.so（Go 插件）→ 本地缓存文件
                                      → HTTPS → R2
```

- `vol/`：全部存储逻辑。`plugin/`：nbdkit 薄壳，只做块翻译。`ldctl/`：建卷、检查点、回滚。
- 写先落本地缓存并标脏，**不上传**；flush（或 FUA）时才同步提交。
- 读：缓存里可信的块直接给；否则从 R2 取，sha256 对不上就停写退出，坏数据不进内核。
- 重启后旧缓存文件可以复用，但每块要先算 sha256，与 manifest 吻合才用。
  所以缓存可以随时删，也不会因为它过期而读到旧数据。
- **fail-stop**：任何一步失败，在途和之后的请求全部回 EIO，进程退出（rc=3）。
  不在原挂载上续命：`cleanup` 拆掉残留，再重新 `attach`、`mount`。

## 对象布局

桶 `hatch-home-snapshots`，前缀 `vol/test-v1/`：

| 对象 | 写法 | 内容 |
|---|---|---|
| `blocks/<前 2 位>/<sha256>` | create-only | 1 MiB 明文块，内容寻址，不压缩 |
| `manifests/<20 位代号>.json` | create-only | 一代的完整块表；没列出的块 = 全零 |
| `checkpoints/<名>.json` | create-only | 名字 → 代号 |
| `head.json` | CAS（If-Match） | 当前是哪一代；唯一决定卷内容的可变对象 |
| `lease.json` | CAS（If-Match） | 防重复挂载的心跳 |

守护进程和 `ldctl` 里没有无条件 PUT。每次 PUT 返回的 ETag 都要等于正文 MD5，否则算失败。

### head.json 实例

```json
{
 "generation": 148,
 "manifest_etag": "c1197064b629aeed994674fbfd16eb14",
 "prev_generation": 147
}
```

### manifest 实例（第 148 代）

```
{
 "version": 1,
 "volume": "test-v1",
 "generation": 148,
 "parent_generation": 147,
 "block_size": 1048576,
 "volume_bytes": 1073741824,
 "created_by": "63090ceecffe/485/5e504ddec8c7758c",
 "created_at": "2026-12-26T21:21:10Z",
 "blocks": {
  "0": "sha256:2365f5fc47084be263efd5940669448937a68fa68ea9e3824e2c897972e38cbc",
  "128": "sha256:d07912b32e58c0cbfa461903e32d16947c13e16a3b7ccf2e7c5d870342d6950f",
  "129": "sha256:fe14c1bc5a7688a8ca23c7f442f1059c7c36484ce13f3d1d5004c05fb09fd017",
  "130": "sha256:871eb771ae42457ebe3105a81b8bebe097c9cc5cae3ae95bbc992f05fd4f8e81",
  …… 省略 59 行，全文见 evidence/r2-snapshot.txt ……
  "640": "sha256:34b9fe65f7db9f0583d08cea47b753137df30f9958b7726970ae0a71caf2ea1f",
  "896": "sha256:8f172ce92c57d8c5fdbd0d1ad04b4a97c1514a44d8ff5e7b9769f8aef6b3ac89"
 },
 "sha256_of_canonical_block_list": "0861abdfe4a9002f6d668408f65eeceee3151dffc26606799a6d0ecbedf71ae1"
}
```

`sha256_of_canonical_block_list`：每块一行 `块号:sha256:<hex>\n`，按块号数值升序拼接后取 sha256。

### checkpoints/c1.json 与 lease.json 实例

```
{
 "name": "c1",
 "generation": 112,
 "created": "2026-12-26T21:20:10Z",
 "note": ""
}
{
 "owner": "63090ceecffe/2cca52f3fbd92821",
 "state": "released",
 "acquired": "2026-12-26T21:20:54Z",
 "heartbeat": "2026-12-26T21:21:11Z",
 "seq": 40
}
```

### 对象清单样本（键、字节数、修改时间）

```
vol/test-v1/blocks/00/002a6f4e4b7e8fb2b87b26c0b87447827a2d815e276ae94ad288626042f75d50	1048576	2026-12-26T21:15:47.300000+00:00
vol/test-v1/blocks/00/007c69caf41eb924189c36f82c3e6f3ac66df13982454b94a721518ec7efec79	1048576	2026-12-26T21:19:16.592000+00:00
vol/test-v1/blocks/02/02d4bd87a2009d8f3459cee3c21316883ead13b1202c931492bf26df3df80bf7	1048576	2026-12-26T21:18:15.018000+00:00
vol/test-v1/blocks/03/03e77cec18496762aeafd5d11c7616f85cb37300e639d807c6d74b26a6875c2d	1048576	2026-12-26T21:17:43.773000+00:00
……
vol/test-v1/blocks/ff/ffa5145e9ad546629681895362fe29666cf22d8fdf4bb3f7a2d41772da1b740d	1048576	2026-12-26T21:19:35.767000+00:00
vol/test-v1/checkpoints/c1.json	87	2026-12-26T21:20:10.662000+00:00
vol/test-v1/head.json	102	2026-12-26T21:21:11.207000+00:00
vol/test-v1/lease.json	155	2026-12-26T21:21:11.540000+00:00
vol/test-v1/manifests/00000000000000000000.json	342	2026-12-26T21:14:54.788000+00:00
vol/test-v1/manifests/00000000000000000001.json	592	2026-12-26T21:15:31.094000+00:00
vol/test-v1/manifests/00000000000000000002.json	931	2026-12-26T21:15:47.851000+00:00
……
vol/test-v1/manifests/00000000000000000147.json	5805	2026-12-26T21:21:09.125000+00:00
vol/test-v1/manifests/00000000000000000148.json	5805	2026-12-26T21:21:10.437000+00:00
```

汇总：

```
blocks	307 个	321912832 字节
checkpoints	1 个	87 字节
head.json	1 个	102 字节
lease.json	1 个	155 字节
manifests	149 个	777256 字节
```

第 0–5 代是调试启动脚本时留下的，第 6 代起是正式格式化后的演练数据。

## flush 顺序

1. 脏块全部 PUT 完，逐个核对 ETag。已在 R2 上的相同内容不重传，全零块不存。
2. 写新 manifest（create-only）。
3. 距上次 head CAS 不足 1.1 秒就等够，然后 CAS 拨 `head.json`。
4. 才向内核应答成功。

任一步失败 → EIO + fail-stop，后面的步骤不执行。所以崩在任何时刻，
`head.json` 指的都是完整的旧一代或完整的新一代。

- **合并**：提交是串行的，排队期间到达的多个 flush 由同一次提交满足。
- **FUA**：nbdkit 用「写 + flush」模拟，所以一次 fsync 往往要提交不止一代。
- **孤儿 manifest**：崩在第 2、3 步之间，或者回滚过，head 之后会有用不到的 manifest。
  新代号取已有最大值 + 1，所以代号可能跳，`prev_generation` 才是真正的上一代。
- **应答丢失**：PUT 已生效但应答没收到，重试会得到 412。这时回读对象，
  与要写的逐字节相同就算自己写成，否则按被人改动处理。

## 检查点与回滚

- **检查点**：`fsfreeze` 冻结 ext4 → flush → 给当前代写 `checkpoints/<名>.json` → 解冻。不复制数据，同名不可覆盖。
- **回滚**：卸载 → 停守护 → CAS 把 head 拨回那一代 → 重挂。守护还在运行时拿不到租约，会被拒绝。

## 租约

打开时，`lease.json` 若由别人持有且最后心跳不足 90 秒，拒绝打开。每 25 秒 CAS 续一次，
CAS 失败即停写退出。新鲜度用 R2 应答的 `Date` 减 `Last-Modified`，不看本机时钟。

「自己」= 同一个缓存目录：里面存着主人 ID，另有 flock 保证上一个进程确实死了。
所以原地崩溃后可以马上重启；换了容器或删了缓存，在对方没有正常释放时要等满 90 秒。

它不是 fencing。真有两个写者时，挡住第二次提交的是 `head.json` 的 CAS。

## 与报告参考设计的差异

| 参考设计 | v1 |
|---|---|
| 租约接管时 epoch 递增，head 带 epoch | **没有 epoch**。过期租约直接 CAS 接手；前提是单写者 |
| 后台提前上传脏块 | 阶段一没有；**阶段二已加**（语义不变，见阶段二一节） |
| 标记清除 GC | 阶段一没有；**阶段二已加**（`ldctl gc`，见阶段二一节） |
| 块压缩（可选） | **没有** |
| 顺序预读 | **没有** |
| 守护进程放在 fileserver 容器里 | 阶段二已合进 fileserver 容器（`livedisk/v1/fileserver/`） |

## 已知限制（阶段二之前要看）

- **fsync 慢**：单线程「写小文件 + fsync 文件 + fsync 目录」中位 2.68 秒、最大 2.74 秒（演练 1，14 个样本）。阶段二后台预传后的复测与瓶颈分析见阶段二一节——瓶颈已不在块上传。
- **空间只增不减**：148 代之后，R2 上有 307 个块（322 MB），当前代只引用 65 个。
  改 4 KiB 也要新存一个 1 MiB 块。阶段二已加 GC（见阶段二一节）；挂着时每天自动回收一次（见「自动回收」）。
- **断网即停**：R2 不可用超过重试上限（6 次，单次超时 30 秒），flush、回源读或心跳就会触发 fail-stop，
  需要重新挂载。目前没有自动重挂。
- **本地缓存在 flush 前没有校验**：脏块在本地磁盘上损坏的话，会照损坏后的内容算哈希上传。
- **没测的**：整机断电 / 强杀 VM、真实断网、10 分钟持续 fsync、换一台机器恢复、过期租约在真 R2 上接手。
  请求失败、坏块、过期接手只在单测里用假 R2 验过。

## NBD 模块

VM 内核 6.8.0-117 自带 `nbd`，不用装 linux-modules-extra。加载写进了
`~/.colima/default/colima.yaml`（在仓库之外，换机器要重做）：

```yaml
provision:
  - mode: system
    script: |
      #!/bin/sh
      modprobe nbd max_part=8 || {
        apt-get update && apt-get install -y "linux-modules-extra-$(uname -r)" && modprobe nbd max_part=8
      }
```

已重启 Colima 实测：模块自动加载，`/sys/module/nbd/parameters/max_part` 为 15，
是内核对 8 取整的结果；不带参数时默认值是 16，所以确实是钩子加载的。

两个启动时的坑，`inside.sh` 已处理：

- nbdkit 1.32.5 不管有没有 `--exit-with-parent`，都会设 PDEATHSIG
  （`server/main.c:575`）。启动脚本一退出，守护进程就收到 SIGTERM。所以外面留了一层常驻的 bash 当父进程。
- 设备的 `write_cache` 若不是 `write back`，内核不会发 FLUSH，整个设计失效。`attach` 会检查，不对就拒绝。

## 用法与复验

```sh
cd livedisk/v1
./ld.sh build                          # 编译，顺带跑单测
./ld.sh verify                         # 独立校验，只读，随时可跑
./ld.sh up hatch-livedisk /dev/nbd0    # 起特权容器
./ld.sh in hatch-livedisk attach
./ld.sh in hatch-livedisk mount        # 容器内 /mnt/testvol
./ld.sh in hatch-livedisk checkpoint <名>
./ld.sh in hatch-livedisk rollback <名>
./ld.sh in hatch-livedisk umount && ./ld.sh in hatch-livedisk detach   # 正常停
./drills.sh 1|2|3|4|5|extra            # 重跑某项演练
```

重跑演练要注意：1 和 3 会新建固定名字的目录和检查点，在现有测试卷上会因重名失败；
`init` 只建新卷，已存在则失败。想完整重跑，用 `VOL=<新卷名> ./drills.sh init` 起一个新卷，
后面几项带上同一个 `VOL`。重跑会覆盖 `evidence/` 里对应的文件。

## 演练结果原文

从 `livedisk/v1/evidence/` 原样嵌入。

### 演练 1：写负载中 `kill -9`

```
## [13:17:29] 写图案文件并逐个 fsync
     101 evidence/pattern.sha256
54

## [13:18:32] 写负载进行中 kill -9 守护进程
29
守护进程已死
写入器在 s00014 停下：[Errno 5] Input/output error；此前成功 14 个，写+双 fsync 中位 2.68s 最大 2.74s
      14 evidence/stream.sha256
2026/12/26 21:19:12.334866 COMMIT generation=84 prev=83 脏块=1 PUT=1 块上传=288ms 总=1363ms 累计flush=81
R2 上 head 的 generation = 84

## [13:19:12] 清残留 → 重启守护 → 挂载（journal 回放）
Warning: the oldstyle protocol is no longer supported.
This method now uses the newstyle protocol with a default export
Negotiation: ..size = 1024MB
bs=4096, sz=1073741824 bytes
2026/12/26 21:19:13.772625 OPEN 卷=test-v1 generation=84 已分配块=61 下一代=85 租约=187a3950d313/e5bb7aecc926958a
[  328.844578] EXT4-fs (nbd0): I/O error while writing superblock
[  333.676286] EXT4-fs (nbd0): recovery complete
[  335.015200] EXT4-fs (nbd0): mounted filesystem 3bc5a028-f5b8-411a-9d18-9b8a60dae93f r/w with ordered data mode. Quota mode: none.

## [13:19:19] fsck（卸载后，只读强制全查）
e2fsck 1.47.0 (5-Feb-2023)
Pass 1: Checking inodes, blocks, and sizes
Pass 2: Checking directory structure
Pass 3: Checking directory connectivity
Pass 4: Checking reference counts
Pass 5: Checking group summary information
test-v1: 128/65536 files (0.0% non-contiguous), 26360/262144 blocks

## [13:19:21] 已 fsync 的文件逐个比对
图案文件：
sha256 吻合 101 / 101
崩溃前 stream 文件：
sha256 吻合 14 / 14
```

### 演练 2：删缓存 + `docker rm`，仅凭 R2 重挂

```
## [13:19:25] 正常卸载、停守护、删缓存、docker rm
removed '/var/cache/livedisk/cache.img'
removed '/var/cache/livedisk/owner-id'
removed '/var/cache/livedisk/lock'
removed directory '/var/cache/livedisk'
hatch-livedisk

## [13:19:34] 全新容器，只有 R2
ls: cannot access '/var/cache/livedisk': No such file or directory
Warning: the oldstyle protocol is no longer supported.
This method now uses the newstyle protocol with a default export
Negotiation: ..size = 1024MB
bs=4096, sz=1073741824 bytes
2026/12/26 21:19:35.210616 OPEN 卷=test-v1 generation=96 已分配块=62 下一代=97 租约=63090ceecffe/2cca52f3fbd92821
head=96
sha256 吻合 101 / 101
sha256 吻合 14 / 14
全盘目录树（类型/权限/属主/路径）与全部文件 sha256：diff 为空，     233 行
从R2取回并验过的块: 58，复用旧缓存的块: 0
e2fsck 1.47.0 (5-Feb-2023)
Pass 1: Checking inodes, blocks, and sizes
Pass 2: Checking directory structure
Pass 3: Checking directory connectivity
Pass 4: Checking reference counts
Pass 5: Checking group summary information
test-v1: 128/65536 files (0.0% non-contiguous), 26360/262144 blocks
```

### 演练 3：检查点回滚

```
## [13:19:58] 写集合 A → checkpoint c1
checkpoint c1 -> generation 112
{
 "generation": 113,
 "manifest_etag": "3a2efa864ac00597b5cc9969b77a2c5f",
 "prev_generation": 112
}

## [13:20:11] 写集合 B、删 A 中文件、改 A 中文件
回滚前与 A 的差异行数: 13
{
 "generation": 115,
 "manifest_etag": "053e99fef04eaba8a777b3c400a49afb",
 "prev_generation": 114
}

## [13:20:14] 回滚 c1
head: generation 122 -> 112
Warning: the oldstyle protocol is no longer supported.
This method now uses the newstyle protocol with a default export
Negotiation: ..size = 1024MB
bs=4096, sz=1073741824 bytes
{
 "generation": 123,
 "manifest_etag": "1b3c622dfba85af2707cf46250f8a4f2",
 "prev_generation": 112
}
回滚后与 A 的 diff 为空（     278 行：目录树 + 全部文件 sha256）
e2fsck 1.47.0 (5-Feb-2023)
Pass 1: Checking inodes, blocks, and sizes
Pass 2: Checking directory structure
Pass 3: Checking directory connectivity
Pass 4: Checking reference counts
Pass 5: Checking group summary information
test-v1: 152/65536 files (0.0% non-contiguous), 26732/262144 blocks

## [13:20:37] 回滚后能继续提交新的一代
{
 "generation": 131,
 "manifest_etag": "786b0a0a970cbf5dc851043d3a0f14b1",
 "prev_generation": 130
}
```

### 演练 4：重复挂载被拒

```
## [13:20:40] 第一份持有租约
269 nbdkit -f -U /run/livedisk.sock /usr/local/bin/livedisk.so vol=test-v1 cache=/var/cache/livedisk
73e993f3e876fe0695b8d24a5cc9e2d74ad6e436dea38304080dc8fd0433023f

## [13:20:40] 第二份（另一容器）
守护进程没起来：
nbdkit: error: 拒绝以可写方式打开：租约由 63090ceecffe/2cca52f3fbd92821 持有，最后心跳在 14 秒前（<90 秒算新鲜）；我是 73e993f3e876/13b9df0de6f447ba
守护进程退出，rc=1
→ 退出码 1，被拒
hatch-livedisk-2

## [13:20:40] 第二份（同一容器、同一缓存目录）
nbdkit: error: 拒绝打开：缓存目录 /var/cache/livedisk 正被另一个守护进程占用
→ 退出码 1，被拒

## [13:20:41] 第一份不受影响
still-alive
generation 131 -> 133
```

### 演练 5：独立校验脚本

```
## [13:21:11] 独立校验（python:3.12-slim + boto3，不含守护代码）
{
 "generation": 148,
 "manifest_etag": "c1197064b629aeed994674fbfd16eb14",
 "prev_generation": 147
}
head.json: {"generation": 148, "manifest_etag": "c1197064b629aeed994674fbfd16eb14", "prev_generation": 147}
head: generation 148，65 个已分配块，65 个不同对象，卷 1073741824 字节，manifest 自校验通过
checkpoint c1: generation 112，64 个已分配块，64 个不同对象，卷 1073741824 字节，manifest 自校验通过
块对象：下载 69 个，sha256 吻合 69，不符 0
```

### 附加：外人改了 head.json

```
## [13:20:46] 附加：外人动了 head.json → 下一次 flush 必须 EIO + 退出
head ETag "5149666f52e42d0f70f7614004c6109f" -> "d6d9bcc2b0774a20c2fac3e70ddd9729"
Traceback (most recent call last):
  File "<string>", line 1, in <module>
OSError: [Errno 5] Input/output error
2026/12/26 21:20:52.988831 FATAL 停写: PUT head.json: 条件写失败（412）：对象已被别人改动或已存在
守护进程已退出
head 仍在 generation 135

## [13:20:54] 清残留后重挂，内容不变
Warning: the oldstyle protocol is no longer supported.
This method now uses the newstyle protocol with a default export
Negotiation: ..bs=4096, sz=1073741824 bytes
size = 1024MB
diff 为空
e2fsck 1.47.0 (5-Feb-2023)
Pass 1: Checking inodes, blocks, and sizes
Pass 2: Checking directory structure
Pass 3: Checking directory connectivity
Pass 4: Checking reference counts
Pass 5: Checking group summary information
test-v1: 154/65536 files (0.0% non-contiguous), 26734/262144 blocks
```

## 阶段二（2026-12-26 下午）：后台预传、GC、家目录迁移

阶段一的三个短板这一轮补完：fsync 的块上传改后台预传、加了 GC、家目录正式迁到 livedisk 卷 `home-prod` 上，hatch-fileserver 已切换。

### 后台预传：语义不变，只改活儿是什么时候干的

写路径落盘后，4 个后台工人立刻把脏块的当前快照 PUT 上 R2（内容寻址，传哪一版快照都安全）。flush 的判定标准一个字没改：仍以「当前内容哈希已在 R2」为准——预传没赶上的块由 commit 同步补传；同一块已有人在传时 flush 等它传完而不是重复 PUT（inflight 登记）。预传失败只记日志，绝不停写，失败判定仍在 flush 的同步路径上。所以 flush 返回成功当且仅当本代数据全在 R2 且 head 已拨过去，这条和阶段一完全一致；全套演练（init/1/2/3/4/5/extra）在新卷 test-v2 上复跑全过，kill -9 后已 fsync 数据不丢、fsck 干净。

**fsync 实测（同口径，bench.py：顺序写 25 个小文件，每个 write+fsync 文件+fsync 目录）**：

| | 改前（同步上传） | 改后（后台预传） |
|---|---|---|
| 中位 | 2.685s | 2.715s |
| 最大 | 8.000s | 3.029s |
| stream 口径中位（演练 1） | 2.68s | 2.69s |

中位没动，要如实说清为什么。拆一笔 commit 的实测日志：每代总耗时约 1.34s，其中块上传约 0.3s（改后绝大多数 commit 的 PUT 计数是 0——块要么已预传完、要么在途等它传完），其余约 1.0s 是 manifest PUT + head PUT 两次 R2 往返的固定成本；每个小文件两次 fsync = 两代，所以约 2.7s。也就是说块上传已经不是瓶颈，瓶颈是「每一代两次元数据 PUT」。写后停 4 秒再 sync 的口径（bench2.py，30 个文件）改前 2.353s、改后 2.367s，也没差——内核自己的周期 flush 本来就把上传摊开了。结论：要再压 fsync，只能减少代数（给顺序 flush 加合并窗口）或降低 R2 往返延迟，不在本轮范围；后台预传的实际收益是 flush 里不再现场传大块（PUT=0）和最大延迟收敛（8.0s → 3.0s）。

### 自动回收（2026-12-30 起）

守护进程挂上 10 分钟后回收一次，之后每 24 小时一次，不用停机（`vol/sweep.go`）。规矩和下面的 `ldctl gc` 一样：当前代和检查点用到的块不动，超过 24 小时没人用的才删，manifest 不删。每次在 `/var/log/livedisk.log` 里记一行 `SWEEP`。

起因：`ldctl gc` 要停机、要人记得跑，结果没人跑。旧的 runtime 又每 20 秒写一次家目录里的 `.vm-alive`，每写一次就多存一两个 1 MiB 的块，几天攒到 45.4 GB，真正在用的只有 49 MB。那个写法 12-29 已去掉。12-30 停机一次性清掉了 45.58 GB（含早期测试盘 test-v1、test-v2、live-vol-v0），前后 350 个文件的哈希一致。

代价：超过 24 小时的旧代，块已经不在，不能再把整块盘拨回去。要留的先打检查点。文件的历史版本和每晚备份另外存着，不受影响。

### GC：ldctl gc

用法：`ldctl <卷> gc <缓存目录> [--grace=24h] [--dry-run]`（生产默认宽限 24h）。

- mark-and-sweep：存活集 = head 当前代 ∪ 全部检查点的 manifest；manifest 和检查点记录本身永不删。
- 候选块按对象 LastModified 过宽限才删——防的是「块刚传上去、manifest 还没提交」的半途状态被误收。
- 只能在持有租约时跑：GC 自己去拿租约，卷还挂着（租约新鲜）会被直接拒绝（演练时实测被拒）；跑期间自己续约，真删之前再读一次 head，世代或 ETag 变了就一个都不删。

实测（证据在 `livedisk/v1/evidence/gc-drill.log`）：

| 卷 | GC 前块数 | 存活 | 删除 | 之后 |
|---|---|---|---|---|
| test-v2（grace=0） | 330 | 71 | 259 | verify 71/71 哈希吻合；fsck 干净；回滚检查点 c1 与集合 A 的 diff 为空；再拨回 pre-gc 检查点正常 |
| test-v1（grace=0） | 679 | 80 | 599（回收 628,097,024 字节） | verify 80/80 哈希吻合；fsck 干净；pattern 目录 101 个文件完好 |

宽限的行为也验过：grace=24h 时 test-v2 的 259 个候选全部因宽限保留、实删 0；dry-run 只报数不删。

### 家目录迁移（home-prod）

- 生产卷 `home-prod` 512 MiB（现网家目录实测 163,566 字节、43 个文件，约 3000 倍余量；不用测试卷的 1 GiB 是因为没必要，512 MiB 的块表上限 512 块，manifest 也小）。
- 迁移方式：tar 管道把旧卷 `/export/home` 灌进新卷（排除 `.vm-alive` 心跳文件），两边目录树 + 全部文件 sha256 diff 为空（新卷多一个 mkfs 自带的 `lost+found`，正常）。
- 先验证再切换：用生产镜像 `hatchos/fileserver-livedisk:1.0`（`livedisk/v1/fileserver/`，应用文件直接复用 services/fileserver 的，只换 /export/home 的来源）起测试容器 hatch-fileserver-ld（独立端口 18084、独立检查点卷），验过：NFS 脸（另一容器挂载读写）、API 脸（/list、/read）、经 NFS 写文件后优雅停机 → 删容器删缓存 → 全新容器仅凭 R2 重挂，文件完好。
- 切换：docker-compose.yml 的 fileserver 块换成 livedisk 定义（旧定义在 git 历史里，本节这次提交的父版本可查），`docker compose up -d fileserver` 重建，再重启 runtime-cell 让它重新挂 NFS。时间线：15:01:40 停 runtime，约 15:02 fileserver 换新起来，runtime 随后重挂成功，NFS 中断约半分钟。切换后验过：runtime 里 /home 读写、homeapi 直读（18083 /list、/read，且能立刻读到 runtime 刚经 NFS 写的文件——双脸一致）、前端 3080 与后端 2024 均 HTTP 200。前端的完整消息往返没跑：当时另一条线正在并行改 peer/edge，避免相撞，只验到健康与两张脸。
- 回退实测：切换后真的回退了一次——优雅 detach → 换回旧 compose → 旧 fileserver（镜像 hatchos/fileserver:1.0）+ 旧卷 home_net 原样服务、runtime 重挂正常（旧卷里没有迁移后新写的文件，这是预期：回退 = 回到迁移时刻的状态）；然后再切回 livedisk 并复验全通。回退方法就是这套：换回旧 fileserver 块 → `docker compose up -d --no-build fileserver` → 重启 runtime-cell。旧卷 home_net 和旧镜像都保留未动。
- 优雅停机：`docker exec hatch-fileserver bash /app/prod-inside.sh detach`（先停 Ganesha 再卸载，否则 umount busy；然后停守护做最后一次 flush 并释放租约）。直接 compose stop 相当于断电：数据靠 journal 恢复，但租约要等 90 秒过期。
- 生产卷当前状态（切换当晚）：head 在第 42 代（runtime 的心跳与写入持续产生新代）。head 与 manifest 实例（manifest 的 blocks 只摘前 3 条，全量见 R2）：

```json
{"generation": 42, "manifest_etag": "3b51cdf60edca75ed0389df5e15eaef7", "prev_generation": 41}
{"version": 1, "volume": "home-prod", "generation": 42, "parent_generation": 41, "block_size": 1048576, "volume_bytes": 536870912, "created_by": "df42d0868b15/12/6e72faee214b5ed0", "created_at": "2026-12-26T23:05:15Z", "blocks": {"0": "sha256:d5c913e1bac5e2b56a44a5363e1391b4df3e5ed5f070226e4a187ce56ba24754", "128": "sha256:fdf2d4642e0d2f8c73c5cab26796061eac6eba9b60ae59c9b76a0e58bdd39036", "130": "sha256:fcc41f0f6e7e5ddaf633ae44dca20b31f5c38ded3ea9db28367f95c6f4a88144"}, "sha256_of_canonical_block_list": "0dd9ad94c6be4d5d022230d3aa5bc11535c41729437f7f59bda998a73295ee95"}
```

### 阶段二之后仍未验 / 仍简化

- 仍未测：整机断电 / 强杀 VM、真实断网下 fail-stop、换一台机器恢复、过期租约在真 R2 上接手（照旧标注）。
- GC 只回收块对象，不回收旧 manifest（那是历史账，体量小，先留着）。
- 生产 fileserver 容器是 privileged（接 NBD + 挂 ext4 需要），比旧版的 cap_add 宽，教学环境可接受，文档如实记下。
- fsync 的每代固定成本（manifest + head 两次 PUT）未优化，见上文分析。
