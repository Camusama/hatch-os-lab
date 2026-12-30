# cf-fs：API 层的 FS 状态服务（Durable Objects + R2）

2026-12-26 落地并线上实测。代码在 `livedisk/cf/`（`src/worker.js`、`wrangler.toml`、`client.sh`），
服务地址 `https://hatch-fs.marquezyang.workers.dev`，卷 `demo1` 为演练卷。

## 它是什么

把 livedisk 的「盘」从块设备层抬到 API 层：不再有 NBD、不再有挂载、不再有本机常驻进程。
一个卷 = 一个 Durable Object（DO）。DO 自带的 SQLite 存储放这个卷的全部元数据
（世代链、每文件的块表、检查点）；文件字节沿用本地 livedisk 的约定存 R2：
1MiB 分块、sha256 内容寻址、不可变对象，键为 `cf-fs/blocks/<哈希前2位>/<sha256>`
（本地版是同一桶里的 `blocks/<…>`，前缀隔开、约定同构）。
Mac 上只剩一个瘦客户端 `client.sh`，每条命令就是一次 HTTPS 调用。

按用户定的口径：DO/R2 是云厂商托管的存储层——常开、不归我们运维、不在用户机器上跑进程；
本机零常驻。这正是 DO 在 Max Xu 那套架构里所处的位置，R2 在本实现里与它同位。
不写「无服务」：服务在厂商那层，我们自己栈里不再养一个。

## 三方对照

| 维度 | Max Xu 的玩具（UnDoc） | 本实现（cf-fs） | 本地版 livedisk v1 |
|---|---|---|---|
| State 载体 | SQLite + Durable Objects | DO 内置 SQLite（元数据）+ R2（块字节） | R2 块 + manifest 文件 + head.json |
| FS 对外形态 | API 直读直写，不开机 | REST API 直读直写，不挂载 | NFS 挂载 + homeapi 只读脸 |
| 单写者靠什么 | DO 单对象串行 | DO 单对象串行（同一卷永远只有一个 DO 实例写它的 SQLite） | head CAS + 租约心跳 + flock + fail-stop |
| 版本/检查点 | 世代与 attach 语义 | 世代链（每代记 parent，像 git）+ 命名检查点 + 按世代读 + 回滚拨 head | manifest 世代 + head CAS 拨指针 |
| 本机常驻进程 | 无 | 无（只有一个 curl 客户端脚本） | fileserver 容器常驻 |
| 块层独占纪律 | 不适用（无块设备） | 不适用（无块设备，API 是唯一入口） | NBD 挂载方独占 |

## 本地版的哪些机制被 DO 吃掉了

- **head CAS**：消失。head 只是 DO SQLite 里的一行，只有 DO 自己写它，不存在第二个写者要靠 CAS 仲裁。
- **租约/心跳/防重复挂载**：消失。没有「挂载」这个动作，也没有第二个进程能碰这个卷的状态；DO 的寻址（idFromName）保证一个卷名永远落到同一个对象。
- **manifest 文件**：变成 SQLite 里的表。世代不再是一个个不可变 JSON 对象，而是一条 parent 链；
  回滚 = 改 head 指针，下一次写以被回滚到的世代为 parent 自然分叉，不改写历史。
- **flush 顺序铁律**：退化成请求级语义——写请求返回成功之前，块已全部 PUT 到 R2 且元数据行已提交；
  没有「先 ack 后落盘」的窗口，也不需要 flush 协议。
- **没被吃掉的**：内容寻址块本身（R2 里照旧）、块的 GC（孤儿块回收仍未实现，见下）、鉴权。

## API 清单

全部端点需 `Authorization: Bearer <API_KEY>`（Worker secret，值只存 Mac 的 `.env` 的
`CFFS_API_KEY` 与 Worker secret 里，不进仓库）。`{vol}` 为卷名。

| 方法与路径 | 作用 |
|---|---|
| `POST /v1/volumes/{vol}` | 建卷（初始化该卷的 DO） |
| `GET /v1/volumes/{vol}/info` | 卷信息：当前世代、文件数、字节数、检查点 |
| `GET /v1/volumes/{vol}/list?prefix=/&gen=` | 列目录（gen 省略 = 当前世代） |
| `GET /v1/volumes/{vol}/file?path=/a.txt&gen=` | 读文件（原始字节；响应头带 x-fs-sha256 等） |
| `PUT /v1/volumes/{vol}/file?path=/a.txt` | 整文件写（请求体为文件字节，自动分块） |
| `DELETE /v1/volumes/{vol}/file?path=/a.txt` | 删除（写一条删除标记的新世代） |
| `POST /v1/volumes/{vol}/checkpoint` `{"name":"cp1"}` | 给当前世代命名检查点 |
| `GET /v1/volumes/{vol}/checkpoints` | 列检查点 |
| `POST /v1/volumes/{vol}/rollback` `{"checkpoint":"cp1"}` 或 `{"generation":3}` | head 拨回目标世代 |

## 线上演练实录（2026-12-26，全部从 Mac 发起，本机未开任何 fileserver/livedisk 进程）

建卷与 info：

```json
POST /v1/volumes/demo1
{"ok":true,"volume":"demo1","generation":0}
GET /v1/volumes/demo1/info
{"ok":true,"volume":"demo1","generation":0,"generations":0,"files":0,"bytes":0,"checkpoints":[],"block_size":1048576}
```

未带密钥的请求被拒：`{"ok":false,"error":"unauthorized"}`。

写入三个文件（hello.txt 24B、docs/note.md 22B、big.bin 2.5MiB = 2621440B），
big.bin 的 PUT 响应证明了分块（3 块：1MiB + 1MiB + 512KiB）：

```json
{"ok":true,"path":"/big.bin","generation":3,"size":2621440,"sha256":"3272d7627c605918885b7991d2d368f6ebccf0682df0644a8f85383b9428d11a","blocks":["ce6516d6a330a79371249a0b86295fcf93e225d8a351dbeef7ef3d5c5ad4e87f","756524a6dacbff6f57e59751014a3fc240a31c0ad2f1cab853a179a828c6d74c","d9ed08ace25844a3110d8bcf9dd7b53c6d81116f2a61c58633b094945e259708"]}
```

读回校验：`GET /big.bin` 落盘后 sha256 与本地原文件一致
（`3272d762…d11a`，两边同值）；hello.txt 读回内容与原文一致。

检查点 → 改文件 → 按世代读 → 回滚，全程实测：

```json
POST /checkpoint {"name":"cp1"}  →  {"ok":true,"checkpoint":"cp1","generation":3}
PUT /hello.txt (v2 内容)          →  {"ok":true,"path":"/hello.txt","generation":4,"size":32,"sha256":"5b4b56dbddcd91f0a2c2f84d34c561cafc58b7783a64fd7f7ba470a0111812d4","blocks":["5b4b56db…"]}
GET /file?path=/hello.txt&gen=4   →  "hello livedisk cloud v2 CHANGED"
GET /file?path=/hello.txt&gen=3   →  "hello livedisk cloud v1"
POST /rollback {"checkpoint":"cp1"} → {"ok":true,"generation":3}
GET /file?path=/hello.txt         →  "hello livedisk cloud v1"
GET /info                          →  {"ok":true,"volume":"demo1","generation":3,"generations":4,"files":3,"bytes":2621486,"checkpoints":[{"name":"cp1","generation":3}],"block_size":1048576}
```

R2 侧独立核对（用 Mac 本地 `.env` 的 R2 S3 凭据直列桶内 `cf-fs/blocks/` 前缀）：
共 6 个块对象，键名与大小与 API 响应逐个对上（24B 的 hello v1 块、32B 的 v2 块、
22B 的 note 块、big.bin 的 1048576/1048576/524288 三块）。

## 环境实测与部署方式（如实）

- 账户：与 Mac `.env` 的 `R2_ACCOUNT_ID` 同一个账户；账户里此前已有 Workers 脚本与
  两个 SQLite 版 DO 命名空间在跑，workers.dev 子域为 `marquezyang`——DO+SQLite 在此账户可用，先验通过。
- Mac 本地工具链与凭据（2026-12-29 实测）：node v24.22.2、npm、wrangler 都装在 nvm 下，非交互 shell 不自动加载 nvm，
  调用前先把 `~/.nvm/versions/node/*/bin` 加进 PATH；**wrangler 已登录**（OAuth），与上面是同一个账户，有 Workers 写权限。
  `.env` 里只有 R2 的 S3 凭据（桶级、只能走 S3 API）；`~/.cloudflared/cert.pem` 是隧道/DNS
  用的源站证书，这两样都管不了 Workers。
- 首版部署（2026-12-26）时本机还没有 wrangler 和登录态，走的是已连接的 Cloudflare API 上传（与 `wrangler deploy` 调的是同一个
  Workers 脚本上传 API），密钥经 Secrets API 写入，子域经 API 启用。
  之后的全部演练与 R2 核对都是从 Mac 发起的（HTTPS + `.env` 里的 R2 S3 凭据），不经任何中间连接器。
- 把部署收回 Mac 本地：工具和登录态都已具备，仓库里的 `wrangler.toml` 已按部署实况写好，
  但用本机 wrangler 部署 cf-fs 尚未实测。

## 向公司项目迁移的抽象点

Cloudflare 专有、换平台要重写的：DO 运行时与 `ctx.storage.sql` 的调用形态、R2 的绑定与
S3 兼容 API、workers.dev 路由、Secrets 管理。

概念可移植、值得带走的：
- **一个状态对象管一个卷**：把「单写者」从分布式锁/CAS 问题，变成「状态有唯一主人、写请求在主人处串行」的寻址问题。任何平台上有 actor/单例服务/分区单写者原语都能复刻。
- **内容寻址不可变块 + 元数据与字节分离**：字节进对象存储（哪家都行），元数据进一个可事务的小库。
- **世代链 + 命名检查点 + 按世代读**：parent 指针的版本链让回滚只是拨指针、回滚后写自然分叉，这套语义与存储后端无关。
- **FS 抬到 API 层**：客户端只剩瘦调用方后，FS 状态可以被任何语言、任何机器在不挂载、不常驻的前提下读写——这是它能进公司项目（CI、agent 工具层、服务端任务）的前提。

## 已知简化与未验

- 写是整文件写：DO 把整个请求体读进内存再分块，超大文件（百 MiB 级）不适用；块级随机写 API 未做（v1 范围外）。
- 孤儿块 GC 未实现：改写/回滚后旧块留在 R2 只增不减（本地版已有 GC，此处待补，逻辑可平移：存活集 = 所有世代链引用到的块）。
- 没有多文件事务、没有目录级配额、没有列世代历史的 API（世代链在库里，暂未暴露）。
- wrangler 本地 dev 未跑；线上演练即全量验收，wrangler 接管部署未验。
- 演练卷 demo1 的数据保留在线上，供复看；API_KEY 已按约定只存 Mac `.env` 与 Worker secret。
