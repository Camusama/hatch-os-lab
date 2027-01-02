# 参考：blobgres（把 Postgres 跑进 Durable Object，每个 Agent 一个可分叉的库）

- 出处一：GitHub 仓库 https://github.com/TimMikeladze/blobgres ，作者 Tim Mikeladze（X：@linesofcode），MIT 协议；读的是提交 `c3b5a30`（2026-12-30），npm 版本 1.0.0（2026-12-30 发布）
- 出处二：官网 https://blobgres.vercel.app 首页与 `/guide.html`
- 补充出处：Cloudflare 官方博客《Zero-latency SQLite storage in every Durable Object》，https://blog.cloudflare.com/sqlite-in-durable-objects/ ，只用来说明 Durable Object（DO）自己的存储
- 线索：作者的 X 帖（2027-01-01，https://x.com/linesofcode/status/2139018169234923837 ），只用来找方向，结论不以它为准
- 说明：本文为我方提炼，非原文复制；查阅日期 2027-01-02，没有部署或运行过它，数字均未经本方实测。

来源等级（每条标注，不混用）：

- **【一手官方】** blobgres 的仓库文档、代码、官网。其中的性能数字是作者口径。Cloudflare 自己的说法另标「Cloudflare」。
- **【二手转述】** 交办时转来的帖子与评论区内容。未登录只看得到主帖、作者的几条跟帖和一条评论，**提出三问的评论原文没有看到**。
- **【我方判断】** 我们的推论，不是作者说的。

**项目定性：个人开源项目，刚发布，非生产验证。** 仓库 2026-12-10 建立，82 个提交都出自作者一人，查阅时 34 星、没有 issue。作者自己的审计（2026-12-19）写着「Hold production rollout for irreplaceable data」，即不可替代的数据先别上生产。

## 定位：状态层里 DB 那一半的存算分离

- 把 Postgres（PGlite，编译成 WASM）跑进 Cloudflare Durable Object，一个库一个 DO；数据切成 64KB 的块存放，并送到 R2 / S3。【一手官方，docs/reference.md】
- 每个 Agent、客户或 PR 一个库：一次调用创建，用完删除，闲置就睡，下次查询用一到两秒醒来。【一手官方，README 与作者帖】
- 分支和回滚靠指针：新库指向对象存储里的同一批文件，不复制数据。【一手官方，README】
- 本项目的口径是「FS+DB 是常驻状态层，计算按需」。[Cloudflare Computer](cloudflare-computer-reference.md) 回答文件那一半，blobgres 回答数据库那一半，两份正好是一对，底座都是 DO。【我方判断】

### 容易讲错：在 Cloudflare 上，提交并不落在对象存储

「数据文件落对象存储」只说对了一部分，要看跑在哪：

| | 回复客户端之前，写到哪 | 对象存储的角色 |
|---|---|---|
| Cloudflare | DO 自带的 SQLite | 约 2 秒后异步送出的备份；分支、恢复、冷数据也靠它 |
| AWS / Fly（带提交日志的部署） | 对象存储里的提交日志（S3 / S3 Express / Tigris） | 提交的权威；快照另外定时存 |

出处：【一手官方，README 的部署说明、docs/reference.md、`src/server/tenant-database.ts`】。代码注释原文：「Durable Object storage is durable, so no commit journal is used here.」

所以在 Cloudflare 上，它是「算力可丢、状态在 DO」，不是「状态全在桶里」。真正由对象存储担保提交的是 AWS / Fly 那一路。【我方判断】

## 怎么做到的

1. **文件层**：PGlite 的文件接口是同步的，DO 的 SQLite 也是同步的，正好接上。数据块用 zstd 压缩，典型行数据约 4 倍，向量几乎压不动。【一手官方，docs/reference.md】
2. **提交**：每次查询后把 WAL 写进 SQLite，数据页留在缓存里，以后再落。一次提交约等于 SQLite 一行写入。【同上】
3. **冷热分层**：本地超过 8GB，就把已进桶的最冷数据从本地删掉；读到时报错、取回、重跑语句。配了桶，单库大小就不受 DO 的 10GB 上限限制。【同上】
4. **分支**：新库有自己的 HEAD，列出父库的文件包；同时在父库写一个 pin，防止被清理。分支还在时父库不许删，`detach()` 复制走自己要用的包之后才脱钩。【同上】
5. **回到过去**：从 `history()` 里的某个版本分叉出一个新库，原库不动。能回多远**只到最近一次完整基线**，写得越多历史越短；要长期保留得另存快照。【同上】

## 未答的问题（本文的核心）

评论区三问，交办时说作者没有回复【二手转述】。**仓库文档里三问都有文字答案，只是没在帖子里说**；但「有答案」不等于「被验证过」，每问后面写明缺口。原文都引自提交 `c3b5a30`。

### ① Worker / DO 重启或迁移后，持久性如何保证？——有答案

- 原文（[docs/reference.md「What you get」](https://github.com/TimMikeladze/blobgres/blob/c3b5a30/docs/reference.md#what-you-get)）：「A query's response is released only after its WAL is persisted to Durable Object storage, in one SQLite transaction, so storage always holds a crash-consistent image.」
- 意思是内存里的 Postgres 随时可丢，重启后从 SQLite 打开并重放 WAL。防止新旧两个实例同时写，靠桶里 HEAD 的条件写入：「a stale or zombie writer can never commit」。【一手官方】
- **缺口**：没有专门讲 DO 被 Cloudflare 迁到另一台机器的情形，只能由「状态都在 DO 存储里」推出。【我方判断】
- **缺口**：写请求超过约 30 秒，Cloudflare 会重置 DO，而且**报错不代表没写进去**。作者实测六次各 250 行的插入都报了错，结果全部已提交。重试前要先查，或用带 `idempotencyKey` 的批量事务。【一手官方，reference「Limits and caveats」、docs/sql-safety.md】

### ② 多连接并发读写如何处理？——有答案：排队，不是真并发

- 原文（[README「Current limits」](https://github.com/TimMikeladze/blobgres/blob/c3b5a30/README.md#current-limits)）：「Each database handles one write at a time.」
- 原文（[docs/reference.md「Postgres wire protocol」](https://github.com/TimMikeladze/blobgres/blob/c3b5a30/docs/reference.md#postgres-wire-protocol-psql)）：「Each database is one Postgres session. While a connection has a transaction open … HTTP requests and other connections to that database wait.」
- 所以**读也排队**：某个连接开着事务不动，别人全等着，默认闲置 30 秒后被断开回滚。扩展靠多开库，不靠单库加连接。【一手官方；归纳为我方判断】
- **缺口**：共用模式下，临时表、SQL `PREPARE`、会话级 advisory lock 对其他连接可见。独占模式能隔开，代价是同一时刻只许一个连接。【一手官方，docs/sql-safety.md】
- 作者实测（Cloudflare，2026-12）：42MB 的库，64 并发 438 次/秒，服务端 p95 为 145 毫秒；约 800MB 的库每秒 50 次撑得住，但 p95 在 0.8 到 4.5 秒之间。【一手官方，作者口径，docs/workloads.md】

### ③ 机器宕机，数据能否恢复？——有答案，分部署方式

- **Cloudflare，机器坏了但 DO 存储还在**：同①，重放 WAL。DO 存储自身的保障出自 Cloudflare：每次提交发给五台不同机房的 follower，至少三台确认后才算写成。【一手官方，Cloudflare 博客】blobgres 文档没有引这一层。
- **Cloudflare，连 DO 存储也丢了**：从桶里自动恢复，但最近的写入会丢。原文（README「Current limits」）：「Cloudflare backups can lag behind acknowledged writes.」默认约 2 秒一批，但桶出故障时**滞后没有上限**：「A bucket outage can extend lag indefinitely.」没配桶就没有异地副本。【一手官方，reference】
- **AWS / Fly（带提交日志）**：先写日志再回复，新机器用快照加日志尾部重建，按设计已确认的写入不丢。【一手官方，docs/recovery.md】
- **不带日志的自建主机**：「losing the primary can lose every write after the last completed remote snapshot.」【一手官方，reference】
- **缺口**：2026-12-19 的审计复现过真丢数据：已确认 20,001 行，换机后只恢复出 **1 行**（带日志的模式）。发布清单称已修好，同一测试现为 20,001 / 20,001。但清单也写明，云上限额、断电、恶意负载和大规模容量都还要另行验证；S3 Express 的追加写只对着模拟器测过，MicroVM 没在 AWS 上跑过。【一手官方，docs/audit.md、docs/release.md、reference】

### 结构事实：SQLite 之上跑 WASM Postgres

- Durable Object 底层本身就是 SQLite。blobgres 把 Postgres 的数据文件切块，当作 SQLite 的行来存，**等于在一个数据库里再跑一个数据库**。【一手官方，reference；「等于」为我方判断】
- 代价在文档里看得见：DO 只有 128MB 内存，分给 Postgres 堆和缓存的是 96MB；冷启动一到两秒；大索引装不下就变慢，384 维的向量索引到约 2.4 万行就插不动了。【一手官方，reference、docs/workloads.md】
- **与 D1 的区别，作者没有技术上的正面回答。** 只有定位说法【二手转述】，仓库与官网里全文搜不到 D1。Cloudflare 自己说 D1 也建在 DO 的 SQLite 之上，是更「托管」的产品。【一手官方，Cloudflare 博客】
- 由此能推出的区别：底座同源，差别在上层。D1 给的是 SQLite 方言；blobgres 多给 Postgres 方言、pgvector 等扩展和不复制数据的分支，换来的是多一层引擎的内存与启动开销。【我方判断】

## 事实核对

| 说法 | 来源 | 核对结果 |
|---|---|---|
| 帖子写 Postgres 19，官网写 18，两边不一致 | 【二手转述】 | **2027-01-02 没有复现**：帖子、README、官网首页与指南都写 19，仓库历史里也搜不到「Postgres 18」。以 README 为准：**Postgres 19**（PGlite 0.6.3） |
| 比 Neon 便宜 99% | 【二手转述】，作者口径 | **未核实、未经本方实测**。仓库（含历史）、官网和能看到的帖子里都没找到 |
| 定价 | 作者口径 | 现行文档**没有价格**：2026-12-30 先删了各处价格，又删了成本测算 `COSTS.md`，提交说明没写原因 |
| 已删的成本测算：1,000 个小库，当时 $321/月，改造后估 $86/月 | 【一手官方】，作者模型，见 `0d841d1^:COSTS.md` | 按标价推算，不是账单；部分改造当时还没做。**未经本方实测，不要引用为现价** |
| 分支「任何大小都不复制」 | 【一手官方】 | 建分支时成立；第一次查询要去桶里取数据，`detach()` 会真的复制 |
| 「闲置缩零」 | 【一手官方】作者帖说闲置会睡 | 计算归零，存储照收费；开着 Postgres 连接或实时订阅时 DO **睡不了**，按时长计费 |

## 对照本项目【我方判断】

现状：状态层的 DB 是 Supabase 托管 Postgres，检查点、任务、授权、审批都在**一个库**里，只能在表里按 thread_id 等键区分，本项目没有「把库分叉一份」的能力。

blobgres 这种形态若成熟，对应的是**每个子 Agent 一个可分叉的数据库**。

### 契合点

- **派单**：主对话派出一个子对话，就给它分叉一个库；做完由主对话挑要的结果写回，其余整库删掉。和 [dispatch-mode.md](dispatch-mode.md) 里「子对话独立执行、结果送回」是同一个形状。
- **并行试错**：现在同一父对话最多并行 4 个子任务。各写各的库，就不会互相踩，单库只能一个写者的短处也正好被「一人一库」绕开。
- **文件和数据库一起分叉**：沙箱已经能 fork，数据库不能，试错时只回滚了一半。补上这一块，状态层才算完整可分叉。
- **误操作补救**：从删错之前的版本分叉出来，把行抄回去，线上库不用停。

### 差距

| 差距 | 为什么要紧 |
|---|---|
| **没有合并** | 读到的文档只有分叉、脱钩、恢复，没有把分支并回父库。子 Agent 的结果怎么写回、冲突怎么办，要自己设计 |
| **编排的主库不适合搬过去** | 4 个编排副本同时连一个库，它却是单会话排队；协调器还常驻着 `LISTEN` 连接，DO 会一直睡不了，缩零也就落空 |
| **两边的分叉对不齐** | 文件在 R2 / JuiceFS，数据库在 DO，没有同一时刻的共同快照 |
| **外围都要自补** | Supabase 现在管着登录、备份、连接池；blobgres 只有库本身，`COPY FROM STDIN` 也不支持 |
| **成熟度** | 个人项目、刚发布，审计里的严重问题十几天前才修 |

### 结论

**现在不换，也不接入。** 记住的是形态：编排的主库继续用 Supabase；将来若要给子 Agent 配自己的库，先从「丢了也无所谓的工作库」试起，不放检查点、授权和审批。

### 可以借鉴的

1. **先讲清「回复成功时，数据已经落在哪」。** 它按部署方式分别写明，本项目的存储文档也该经得起这一问。
2. **分叉要带引用登记。** 父库的文件被谁借用写成 pin，清理前先查，否则会删坏别人的分支；它的审计里就真出过。
3. **结果不明要单列一种状态。** 超时不等于失败，重试要带幂等键。
4. **恢复测试要拿「已确认的写入」逐条对账。** 那次 20,001 行只剩 1 行，靠的就是对账才发现。

## 与其他参考的关系

- [cloudflare-computer-reference.md](cloudflare-computer-reference.md)：同一对里的文件那一半，同样以 DO 的 SQLite 为底座。
- [fs-as-state-guidance.md](fs-as-state-guidance.md)：「状态常驻、算力按需」的文件版，本文是它的数据库版。
- [efs-agentic-workspace-reference.md](efs-agentic-workspace-reference.md)：目录级克隆做并行试错；本文是库级分叉，思路相同。
