# R2 活盘后端 MVP（对象存储当盘）

2026-12-26。独立实验，不接现网任何服务。代码（nbdkit 插件那版）已删，在 Git 历史 1015233 里；后来重写的在 `livedisk/v1`。

**证明了什么**：一块 1 GiB ext4 盘的持久状态只在 Cloudflare R2 的
`live-vol-v0/` 前缀下。删掉本地缓存和容器后，全新容器只凭 R2 凭据就能
重新挂出同一块盘，文件逐字节一致，fsck 干净。

## 机制

```
ext4 → /dev/nbdN（VM 内核）→ nbd-client → unix socket → nbdkit + r2disk.py → HTTPS → R2
```

- **路线**：nbdkit + Python 插件（`r2disk.py`），R2 客户端是标准库写的
  SigV4（`r2.py`）。Colima 的 VM 内核自带 nbd 模块，`modprobe` 即可。
- **块**：1 块 = 1 MiB = 1 个对象 `live-vol-v0/blk-%08d`，1 GiB 共 1024 块。
  对象不存在（`NoSuchKey`）视为全零；其他错误（含 `NoSuchBucket`）、
  对象大小不符，都报 I/O 错误，不当零块。
- **写直达**：整块 PUT 成功后才向内核应答。部分块写先取回整块，改完整块
  再 PUT。所以 flush / FUA 是 no-op：已应答的写都已在 R2。
- **全串行**：一次只处理一个请求，读-改-写不会交错。
- **本地缓存**：sparse 文件，只作加速。守护进程每次启动都清空，不从它
  恢复任何状态；PUT 失败时该块缓存作废。
- **mkfs 只能显式调用**，挂载路径不会自动格式化；验收脚本遇到非空前缀拒绝建盘。

## 与 Sprites SBD 的对应与差距

对上的只有一点：durable state 在对象存储，本地盘可丢弃。其余：

| 能力 | 本 MVP | 状态 |
|---|---|---|
| 异步脏块上传（writeback） | 每次写都同步等 PUT，延迟就是一次 R2 往返 | **未做** |
| 单桶元数据 + 数据 | 没有元数据层；块号直接映射对象键，原地覆盖 | **未做** |
| 单写者 fencing | 没有。两处同时挂会写坏盘，靠人保证只挂一个 | **未做** |
| 版本化快照 / 检查点 | 没有。覆盖即丢旧版本 | **未做** |
| 读缓存淘汰 | 没有，缓存最大可长到整盘大小 | **未做** |
| 多卷、性能优化、TRIM | 没有。删文件不会回收 R2 对象 | **未做** |

已知弱点：PUT 超时后重试时，旧请求理论上可能晚到并盖掉之后的新内容
（没有版本号或条件写来挡）。本次未遇到，也未专门测试。

写放大：ext4 的一次小写也要 PUT 整个 1 MiB。建盘加写入阶段共 350 次 PUT
（约 350 MiB）；其中数据文件写了两遍，见下节。

## 用法与复验

需要 `.env` 里的 `R2_*`；脚本只把这几项传进容器。

```
cd livedisk
./livedisk.sh build
./livedisk.sh ls                       # 只读列对象
mkdir -p /tmp/re && cp evidence/manifest.sha256 /tmp/re/
EV=/tmp/re ./accept.sh 3               # 全新容器重挂 + fsck + 101 个文件比对
docker exec -i livedisk-b sha256sum -c - < evidence/crash-acked.sha256
docker exec livedisk-b ./inside.sh umount
docker exec livedisk-b ./inside.sh detach
docker rm -f livedisk-b
colima ssh -- sudo modprobe -r nbd     # 可选
```

第 3 步以读写方式挂载，ext4 会更新少量元数据块。要从头重跑全部步骤，换个空
前缀：`VOL_PREFIX=live-vol-xx/ ./accept.sh`。

## 实测对象清单（样本）

键名、大小、最后修改时间；全量见 `livedisk/evidence/r2-objects.tsv`。

```
live-vol-v0/blk-00000000	1048576	2026-12-26T21:09:58.947Z
live-vol-v0/blk-00000001	1048576	2026-12-26T21:06:26.674Z
live-vol-v0/blk-00000002	1048576	2026-12-26T21:08:06.104Z
live-vol-v0/blk-00000003	1048576	2026-12-26T21:06:27.998Z
live-vol-v0/blk-00000004	1048576	2026-12-26T21:06:28.567Z
...
live-vol-v0/blk-00000640	1048576	2026-12-26T21:06:46.215Z
live-vol-v0/blk-00000896	1048576	2026-12-26T21:06:46.504Z
live-vol-v0/blk-00001023	1048576	2026-12-26T21:06:25.848Z
# 109 objects, 114294784 bytes
```

109 个对象；没写过的块没有对象。

## 验收结果

| 项 | 结果 |
|---|---|
| 全新容器重挂，101 个文件 sha256 | 101 / 101 |
| 重挂后 `fsck.ext4 -n` 与 `-f -n` | 干净 |
| kill -9 后重挂，原 101 个文件 | 101 / 101 |
| kill -9 前已 fsync 成功的文件 | 27 / 27 |
| 日志恢复**前** `fsck -f -n` | **报错，退出码 4** |
| 挂载（`recovery complete`）并卸载后 fsck | 干净 |

恢复前的报错：`-n` 只读，会跳过日志重放（输出第一行有写），看到的是日志里
已提交、尚未落到原位的元数据。挂载重放后消失。

崩溃测试只做了一轮，杀的是守护进程，没测整机断电。

跑的过程中有两次返工：第一次建盘时守护进程随 `docker exec` 会话退出，设备
没起来，R2 没有写入；第二次脚本在 sync 处报错（dash 没有 `time`），在同一
块盘上重写数据文件后继续。下面是从重写开始的原始输出：

```
=== 1b 写入 50MiB 随机文件 + 100 个小文件
清单行数      101；样本：
1c7049fca0b12d70c79cc647eedbb02a37a0298e724854283cd5a595e5f2113e  ./big.bin
bafbfe43a389320d22c42625aebcd6214d72f0e5ee9182d40b7b2519d3ae8905  ./small/f1.bin
ecae97e76ac9c830e591a0998e568b25e9059e1f9f989e969604d0f720d07593  ./small/f10.bin
GET=59 (其中404=59) PUT=350

=== 2 sync + 卸载 + 停守护进程 + 删缓存 + 删容器
disconnect, sock, done
110596 -rw------- 1 root root 1073741824 Dec 26 21:08 /var/cache/r2disk.img
removed '/var/cache/r2disk.img'
无 nbd 进程
livedisk-a
无 livedisk 容器残留

=== 3 全新容器（换 /dev/nbd1，避开任何内核页缓存）只凭 R2 重挂
971c35d12a1e59c33249e90b8e29a09abf597194a64de8c31cd25e7ef759edb9
/dev/nbd1 就绪，1073741824 字节
e2fsck 1.47.0 (5-Feb-2023)
live-vol-v0: clean, 113/65536 files, 25979/262144 blocks
e2fsck 1.47.0 (5-Feb-2023)
Pass 1: Checking inodes, blocks, and sizes
Pass 2: Checking directory structure
Pass 3: Checking directory connectivity
Pass 4: Checking reference counts
Pass 5: Checking group summary information
live-vol-v0: 113/65536 files (0.9% non-contiguous), 25979/262144 blocks
/mnt/live /dev/nbd1 ext4   rw,relatime
OK 行数: 101；非 OK: 0
清单 diff 为空
GET=61 (其中404=1) PUT=5
证据目录 /tmp/ld-ev

=== 4 挂载状态、fsync 写入进行中 kill -9 守护进程
被杀前最后几条:
PUT blk-00000134 402ms 
PUT blk-00000513 370ms 
PUT blk-00000513 242ms 
nbdkit 已死
writer stopped at f00027: [Errno 5] Input/output error
已应答（fsync 返回成功）的文件数:       27
旧挂载已卸（设备已断，写不出去）
livedisk-b
[62304.563443] Buffer I/O error on device nbd1, logical block 34376
[62304.563444] Buffer I/O error on device nbd1, logical block 34377
[62304.563446] Buffer I/O error on device nbd1, logical block 34378
[62304.571039] EXT4-fs (nbd1): shut down requested (2)
[62304.571044] Aborting journal on device nbd1-8.
[62304.571074] I/O error, dev nbd1, sector 1048576 op 0x1:(WRITE) flags 0x29800 phys_seg 1 prio class 2
[62304.571078] Buffer I/O error on dev nbd1, logical block 131072, lost sync page write
[62304.571084] JBD2: I/O error when updating journal superblock for nbd1-8.
[62305.644924] EXT4-fs (nbd1): unmounting filesystem 2151772e-1cae-4efd-b48c-475a894aff9b.
[62305.645330] I/O error, dev nbd1, sector 0 op 0x1:(WRITE) flags 0x23800 phys_seg 1 prio class 2
[62305.645338] Buffer I/O error on dev nbd1, logical block 0, lost sync page write
[62305.645344] EXT4-fs (nbd1): I/O error while writing superblock

=== 4b 全新容器重挂
6d29260f65fbd715708cec37fcd1c26dc38edd8a59041dce02901d393bdaadf7
/dev/nbd2 就绪，1073741824 字节
Filesystem features:      has_journal ext_attr resize_inode dir_index filetype needs_recovery extent 64bit flex_bg sparse_super large_file huge_file dir_nlink extra_isize metadata_csum
Filesystem state:         clean
Journal features:         journal_incompat_revoke journal_64bit journal_checksum_v3
--- 恢复前 fsck -n
e2fsck 1.47.0 (5-Feb-2023)
Warning: skipping journal recovery because doing a read-only filesystem check.
Pass 1: Checking inodes, blocks, and sizes
Pass 2: Checking directory structure
Entry 'crash' in / (2) references inode 113 found in group 0's unused inodes area.
Fix? no

Entry 'crash' in / (2) has deleted/unused inode 113.  Clear? no

Entry 'crash' in / (2) has an incorrect filetype (was 2, should be 0).
Fix? no

Pass 3: Checking directory connectivity
Pass 4: Checking reference counts
Inode 2 ref count is 5, should be 4.  Fix? no

Pass 5: Checking group summary information
Block bitmap differences:  -4248
Fix? no

Free blocks count wrong for group #0 (28520, counted=28519).
Fix? no

Free blocks count wrong (236165, counted=236164).
Fix? no

Block bitmap differences: Group 0 block bitmap does not match checksum.
IGNORED.

live-vol-v0: ********** WARNING: Filesystem still has errors **********

live-vol-v0: 113/65536 files (0.9% non-contiguous), 25979/262144 blocks
fsck 退出码 4
/mnt/live /dev/nbd2 ext4   rw,relatime
--- 内核日志
[62306.529543] nbd2: detected capacity change from 0 to 2097152
[62310.742316] EXT4-fs (nbd2): recovery complete
[62311.184243] EXT4-fs (nbd2): mounted filesystem 2151772e-1cae-4efd-b48c-475a894aff9b r/w with ordered data mode. Quota mode: none.
--- 原 101 个文件
OK: 101；非 OK: 0
--- 崩溃前已 fsync 的文件
OK: 27；非 OK: 0
crash/ 下实际文件数: 27
-rw-r--r-- 1 root root 20025 Dec 26 21:08 f00025
-rw-r--r-- 1 root root 20026 Dec 26 21:08 f00026
--- 恢复并卸载后 fsck
e2fsck 1.47.0 (5-Feb-2023)
live-vol-v0: clean, 141/65536 files, 26115/262144 blocks
e2fsck 1.47.0 (5-Feb-2023)
Pass 1: Checking inodes, blocks, and sizes
Pass 2: Checking directory structure
Pass 3: Checking directory connectivity
Pass 4: Checking reference counts
Pass 5: Checking group summary information
live-vol-v0: 141/65536 files (0.7% non-contiguous), 26115/262144 blocks
GET=64 (其中404=1) PUT=21
disconnect, sock, done
livedisk-c

=== 5 R2 对象清单
live-vol-v0/blk-00000000	1048576	2026-12-26T21:09:09.177Z
live-vol-v0/blk-00000001	1048576	2026-12-26T21:06:26.674Z
live-vol-v0/blk-00000002	1048576	2026-12-26T21:08:06.104Z
live-vol-v0/blk-00000003	1048576	2026-12-26T21:06:27.998Z
live-vol-v0/blk-00000004	1048576	2026-12-26T21:06:28.567Z
live-vol-v0/blk-00000005	1048576	2026-12-26T21:06:29.261Z
live-vol-v0/blk-00000006	1048576	2026-12-26T21:06:29.804Z
live-vol-v0/blk-00000007	1048576	2026-12-26T21:06:30.589Z
...
live-vol-v0/blk-00000640	1048576	2026-12-26T21:06:46.215Z
live-vol-v0/blk-00000896	1048576	2026-12-26T21:06:46.504Z
live-vol-v0/blk-00001023	1048576	2026-12-26T21:06:25.848Z
# 109 objects, 114294784 bytes
```
