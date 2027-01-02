# 参考：Cloudflare Computer（@cloudflare/computer，给 Agent 的分级算力与共享工作区）

- 出处一：Matt Carey、Aron Carroll《Your agent needs a computer, not a container》，Cloudflare 官方博客，2026-08-03，https://blog.cloudflare.com/cloudflare-computer
- 出处二：GitHub 仓库 https://github.com/cloudflare/computer ，MIT 协议；读的是提交 `8d8e016`（2026-12-30），npm 最新版 0.11.6（2026-12-16）
- 线索：X 上 @ai_puer 的转述帖（2027-01-01，https://x.com/ai_puer/status/2139016173517738231 ），只用来找方向，结论不以它为准
- 说明：本文为我方提炼，非原文复制；查阅日期 2027-01-01，数字均未经本方实测，标明「本项目实测」的除外。

来源等级（每条标注，不混用）：

- **【一手官方】** Cloudflare 的博客，或仓库里的文档与代码。其中的性能数字是厂商口径。
- **【一手用户报告】** 仓库 issue 里用户自述的现场，维护者没有给出复现数据。
- **【二手转述】** @ai_puer 的帖子。
- **【我方判断】** 我们的推论，不是对方说的。

## 定位：平台方的成本答案

- 它要解的题：给每个用户的每个 Agent 都配一个容器，全世界的算力都不够，撑不到数亿乃至数十亿并发。【一手官方，博客】（「几千万并发」是转述帖的说法。）
- 它的解法：算力分级。能在 isolate（V8 的轻量隔离环境）里做的就不开容器，目标是需要容器的工作**低于 10%**。【一手官方，博客】
- 所以「90% 时间零计算」要说准：那 90% 是**不开容器**，isolate 照样在算；这是**目标**，不是已测到的结果。真正接近零计算的是闲置时，文件躺在 SQLite 里。【我方判断】
- 与本项目是上下游，不是对立面：它回答平台怎么养得起，本项目的「家目录即系统」回答用户的东西放在哪、换了机器还在不在。【我方判断】

## 架构三层

| 层 | 是什么 | 干什么 |
|---|---|---|
| 持久层 | Durable Object（DO）里的 SQLite 虚拟文件系统，唯一权威；提供 `node:fs` 兼容的封装 | 存文件，不接任何执行后端也能单独用 |
| 轻量层 | V8 isolate（Dynamic Worker）。shell 后端跑 just-bash；另有 codemode 后端跑 JavaScript 模块 | `ls`、读写、改文件、文本处理、Git（走宿主侧的 isomorphic-git）。直接读写 DO，没有第二份数据，不用同步 |
| 重载层 | Linux 容器，里面的 `computerd` 用 FUSE 挂出 `/workspace` | `npm`、编译、原生二进制等要真内核的活 |

以上【一手官方，博客与仓库文档】。三处容易讲错：

- **「同一个 /workspace」是同一棵树的两份副本。** 容器里是 `computerd` 自己的一份（默认在内存），命令前由 DO 推过去，命令后再拉回 DO。轻量层才是直接读写 DO。下一节的坑就出在「拉回」这一步。【一手官方，docs/02、docs/11】
- **「干完立刻销毁」是【二手转述】，仓库文档不是这么写的。** `computerd` 是长驻进程，DO 重启它也还在；容器由平台按自己的寿命策略回收。准确的说法是：容器可丢，已拉回 DO 的产物留在 SQLite。【一手官方，docs/11】
- **选哪一层由模型定。** `exec` 工具带 `backend` 参数，靠工具说明引导；博客称前沿模型选得很准，没有给数据。【一手官方，博客】

成熟度（0.11.6）：文件系统、codemode、Git、Agent 工具标为 Stable；**容器后端、just-bash 后端、`computerd`、同步协议都还是 Experimental**，官方写明不适合生产。每个工作区约 10 GB 上限；官方建议别拿来装整个 monorepo。【一手官方，packages/computer/README】

## 翻车细节：npm install 之后的回写（全篇最该记的）

**Issue #179 已核到原文**：https://github.com/cloudflare/computer/issues/179 ，K-Mistele 于 2026-10-01 提出，2026-10-07 关闭。

现场（0.3.1 版，`standard-1` 容器，约 400 个文件的 TypeScript monorepo，跑的是 `bun install`）【一手用户报告】：

1. 安装在 120 秒处超时，之后 `exec` **又花了约 3 分钟才返回**。报告人推测是在把装了一半的 `node_modules` 拉进 DO（原文用词是 presumably）。
2. 下一条容器命令约 34 秒后失败，报 `Durable Object storage operation exceeded timeout which caused object to be reset`。
3. 之后每条命令都撞上同一批积压，**工作区自己恢复不了**。

**「36,675 个文件」不是 #179 里的数。** 它出自官方 `docs/19_performance.md` 的另一项测试：给 `cloudflare/sandbox-sdk` 跑 `npm install`（854 个包、36,675 个文件，`standard-2`）。这份文档把两件事前后写在一起，很容易被拼成一句「36,675 个文件触发 3 分钟回写超时」。两边的项目、包管理器、机型都不同，#179 也没写文件数，**不要合并引用**。

那项测试的数字【一手官方，厂商口径】：

| 装在哪 | 用时 |
|---|---|
| 内存盘 tmpfs | 34.3 秒 |
| 容器自己的 ext4 盘 | 63.9 秒 |
| computerd 的 FUSE 挂载 | 124.7 秒 |

官方注明：这只测了挂载，**没算之后拉进 DO 的时间**，而对依赖树来说后者才是大头；拉取量一栏至今写着「尚未测量」。

### 修法与代价

- 官方的答复是让这些文件根本不进同步：`ContainerBackend` 的 `ignore` 选项（0.4.0 加入，0.4.1 支持通配），底下是环境变量 `MOUNT_IGNORE`，例如 `**/node_modules`、`**/.venv`、`/dist`。报告人要的「自动照 `.gitignore` 走」没有做。【一手官方，#179 的关闭回复、更新日志】
- **不配就是全量同步。** 写错的规则会让 `computerd` 启动失败，免得整棵 `node_modules` 悄悄进 DO。【一手官方，packages/computerd/README】
- 代价：被忽略的文件只在容器里看得到，没做快照就换容器会丢；跨边界改名报 `EXDEV`，先写临时目录再改名的构建工具会中招。【同上】
- 忽略之后，Linux 6.9 以上可让内核直通数据，权限与内核能力齐备时还能直接绑定挂载。此时装前端工具链（5,428 个文件）1,365 毫秒，裸盘 1,336 毫秒，同步路径 3,643 毫秒。这是笔记本虚拟机上的数，不是 Cloudflare 线上。【一手官方，厂商口径】

### 它能证明什么、不能证明什么

- 能证明：挂载本身跑得动，不等于存得下来。**命令结束后把大批小文件写回权威存储这一步，足以把整个工作区拖死。**
- 与本项目互相印证的实测：2026-12-30 用 rclone 直接挂 R2 时，写 100 个小文件落缓存只要 0.54 秒，但改名 20 个已上传的文件要 12.3 秒、删 20 个要 2.6 秒（存储 VM 上都是 0.01 秒）。**【本项目实测】**，原表在 `099b0c1^:docs/storage-layer.md` 第四节。
- 两边合起来支持「元数据与回写层是这类系统的命门」。【我方判断】但 #179 没有拆分时间花在元数据还是文件内容上，**不能单凭它断言瓶颈就是元数据**。
- 本项目从 rclone、s3fs 这类直接挂桶换到 JuiceFS，写在文档里的理由是权限位、软硬链接和文件锁（见 [storage-layer.md](storage-layer.md)），不是小文件速度。JuiceFS 装大型依赖树的回写时间，本项目还没有测过。

## 厂商与转述口径的数字（均未经本方实测）

| 说法 | 来源 | 核对结果 |
|---|---|---|
| 轻量层读写、打补丁 0ms | 【二手转述】，帖子称「官方实测」 | 在博客、README 和 `docs/19_performance.md` 里没找到，**未核实** |
| Star 10.4K | 【二手转述】 | 2027-01-01 查 GitHub 为 11,349，随时会变 |
| 「把沙箱成本打穿」 | 【二手转述】 | 博客没有给价格或成本对比数字，只有方向性说法，**未核实** |
| 需要容器的工作低于 10% | 【一手官方】博客 | 是目标，不是实测 |
| 元数据操作多数快过真盘，大文件顺序读写慢约 17 到 43 倍 | 【一手官方】`docs/19_performance.md` | 厂商自测；建 1,000 个文件例外，慢 1.85 倍 |

## 对照本项目

### 与 cf-fs：同是 DO 家族

cf-fs 是本项目 2026-12-26 的试验，代码和文档已从仓库去掉，原文见 `git show 099b0c1^:docs/cf-fs-service.md`。

| | cf-fs | Cloudflare Computer |
|---|---|---|
| 元数据 | DO 的 SQLite | DO 的 SQLite |
| 文件内容 | R2，1 MiB 一块，按哈希存 | 同在 DO 的 SQLite，512 KiB 一块，按哈希存 |
| 怎么用 | HTTP 接口，不挂载 | `workspace.fs`、isolate shell、容器里的 FUSE 挂载 |
| 执行 | 没有 | 三种后端 |
| 版本 | 世代链、检查点、回滚 | 所读文档里没见到对等的整卷回滚 |

单写者都靠「一个卷只归一个 DO」。内容也放 SQLite，换来少一跳，代价是受约 10 GB 上限约束。【我方判断】

### 与 livedisk、Sprites：工作区不是家目录

livedisk 已于 2026-12-31 去掉，机器的 `~` 现在用 JuiceFS 或 Sprites 自带的盘；下面比的是这一路线。

| | Cloudflare Computer | livedisk / Sprites（块级 POSIX 家目录） |
|---|---|---|
| 给谁用 | 给工具调用用的 workspace | 能住进去的家目录 |
| 权威数据 | DO 里的文件树，挂载是它的投影 | 块设备上的真文件系统 |
| 常驻进程 | 不能指望：轻量层没有；容器里进程能跑，但容器随时可换 | livedisk 只管盘；Sprites 挂起再醒进程还在（本项目实测） |
| 兼容性 | 轻量层靠 just-bash 和 fs 垫片，命令不全；重活逃到容器 | 普通 Linux 程序直接跑 |
| 不开机器读写 | 能，这是它的强项 | Sprites 不能 |

### 可以借鉴的【我方判断】

1. **可重建的文件不进持久层。** `node_modules`、`.venv`、构建缓存应有明确的忽略名单。本项目整个 `~` 都在 JuiceFS 上，可以先测一次大型 `npm install` 之后「等改动都进 R2」要多久，再定要不要做。
2. **验收要把命令结束后的回写单独计时。** 这正是 [fs-as-state-guidance.md](fs-as-state-guidance.md) 里的「交接延迟」；只看命令用时会漏掉大头。
3. **积压要能自己恢复。** #179 最糟的不是慢，是之后每条命令都失败。
4. just-bash 加真容器是两套命令环境，同一条命令可能结果不同，[fs-as-state-guidance.md](fs-as-state-guidance.md) 已提醒过。

## 与其他参考的关系

- [fs-as-state-guidance.md](fs-as-state-guidance.md)：同样主张文件常驻、算力按需；本文是平台厂商把它做成开源库的样子。
- [efs-agentic-workspace-reference.md](efs-agentic-workspace-reference.md)：同是平台方答案，EFS 给完整 POSIX 的共享目录，这里给 DO 里的虚拟文件系统。
- [meta-muse-internals-reference.md](meta-muse-internals-reference.md)：Meta 给每个用户一台 VM 加一块盘，正是本文想避开的成本结构。
- [blobgres-reference.md](blobgres-reference.md)：与本文是一对，本文讲状态层的文件那一半，它讲数据库那一半（Postgres 跑进 Durable Object）。
- [layerfs-bench-reference.md](layerfs-bench-reference.md)：与本文正反成对，本文是官方自述，它是竞品 LayerFS 作者的实测（本地环境，非 Cloudflare 线上），重点看多 Agent 并行写回时的静默覆盖。
