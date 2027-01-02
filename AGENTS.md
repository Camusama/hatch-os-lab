# AGENTS.md — 接手指南（给接手本项目的 Agent）

本文件写的是**只存在于协作上下文、无法从代码和 git 历史推出**的东西。代码能告诉你的（结构、接口、实现）不在这里重复。先读 docs/，再读本文件。

## 这个项目是什么

- 在个人 Mac 上复刻 Meta《How We Built Muse Network》的架构与 agent 行为，蓝本加两个指导参考（见下）。
- **实验性质、非生产**：主人不用它办真实事务。出 bug 或修复待生效，直接重启/重建，不必请示、不必按事故上报。验收与如实汇报照旧。此条只管本复刻栈，主人的 homelab 与真实数据绝不适用。

## 定盘参考（拿不准先读，不要凭感觉发明）

1. Meta 原文《How We Built Muse Network》——架构蓝本。
2. OpenMausBot 仓库 https://github.com/milind-soni/OpenMausBot ——agent loop 的行为语义规范源、前端移植来源。实现细节拿不准时先读它的代码，再映射成云形态落地。
3. docs/fs-as-state-guidance.md——Max Xu 存算分离文的对照成文（FS 即 State、OS 按需附着）。
4. docs/efs-agentic-workspace-reference.md——火山引擎 EFS Agentic Workspace，Agent 存储交付的工业版实践。
5. docs/meta-muse-internals-reference.md——Ensky Lin 整理的 Meta Muse 实测笔记，给 Meta 原文补上黑盒实测数字。
6. docs/interrupted-tasks.md——长任务中途机器断了怎么接着做，哪一端能、哪一端不能，怎么真的断一次来验。
7. docs/cloudflare-computer-reference.md——Cloudflare 开源的 @cloudflare/computer，平台方的成本答案：算力分级、文件放 Durable Object；重点看 npm install 之后的回写坑。
8. docs/blobgres-reference.md——个人开源项目 blobgres，把 Postgres 跑进 Durable Object，每个 Agent 一个可分叉的库；与上一条是一对（文件一半、DB 一半），重点看「未答的问题」。
9. docs/layerfs-bench-reference.md——LayerFS 作者自测的多 Agent 工作区基准（对手是本地跑的 Cloudflare Computer），与第 7 条正反成对；重点看「都说成功却没留全」和只读共享状态的验收标准，引用倍数必须带测试前提。

## 架构口径（定稿，旧讲法全作废）

- **不要把 VM 当部署方式讲。** 按三类讲：**服务**（edge、sentinel、authd、文件服务、编排与 agent loop、host services——普通服务，容器/Pod 部署，无状态或状态外置，常驻是服务的常态）、**状态**（FS+DB 常驻层，存算解耦：计算不在照样读写）、**计算**（只有 sandbox 是 microVM 性质的按需计算，唯一睡/醒、用完释放；面板「沙箱」那行指它）。
- **整台也会睡（2026-12-29 起）**：上面三类里住在 ~/.colima-hatch 的那些，闲够了由宿主机上的平台层整台停掉，有活再叫醒；面板「整台 VM」那行指它。文件都在 R2，文件服务是 Mac 上的一个进程，整台睡下时文件照常读写。见 docs/platform-layer.md、docs/storage-layer.md。
- Meta 原图里的大虚线框是**信任域**（authd 划在主人这侧，是因为密钥不出信任域、平台后端看不见消息），不是部署图，不许当部署单位讲。

## 当前优先序（2026-12-29 主人定，12-30 更新）

1. 先把整套系统按 **Sprites 新写法**跑通：按名取已有机器（没有才建）、状态活在机器自己的盘上跨睡醒留存、不搬进搬出、关键节点打 checkpoint 代替文件搬运。
2. 跑通后再反向优化本复刻——复刻的最终目的就是复现 Sprites 这套模型。平台层已于 2026-12-29 启用。
3. **存算分离**（主人 12-30）：文件放在常开的存储那边，机器要用时才挂上，不用机器也能直接增删改查、用没有脚本的技能。
   「同一份」只指 HatchOS 的页面和它自己的沙箱；**各端不共用文件夹**，主人确认过这样合理。沙箱里的命令看不到家目录。现状见 docs/storage-layer.md。
4. **抽象停在公共服务的接口上**（主人 12-31）：沙箱用 E2B、Sprites，存储用 R2，对齐它们的接口，不自己模拟文件系统。两家共用 `rented.py`，见 docs/rented-machines.md。「本地电脑」这一端已去掉。
5. **HatchOS 用来复现 Muse 的架构**（主人 12-31）：跑在自己的 VM 上，或借 Sprites 跑我们的镜像都行。
   命令在哪跑现在有四种：E2B、Sprites、HatchOS（Sprites）、HatchOS VM；R2 主密钥不许放进沙箱，只给限定目录、会过期的临时凭证。

## 环境地图（代码里看不出来的部分）

- 运行目录：Mac 上 ~/hatch-os-lab（根 lab + agent-backend/ + agent-chat-ui/ 三部分同仓）。
- Agent 层的代码按文件夹分工（2026-12-30 起，照 LangGraph 官方的分法），哪个管什么、一句话进来依次经过哪些文件，见 agent-backend/README.md。新文件放进对应的文件夹，不要堆在最外层。
- **三台 Colima 各住一摊，任何 docker 命令必须显式写 DOCKER_HOST 或 COLIMA_HOME，一条不许裸跑**（裸跑打错 context 出过撕裂事故）：~/.colima-hatch 只住本项目 12 个容器；/Volumes/Homelab/colima 只住主人 homelab（**不属于本项目，不许碰**）；~/.colima 已退役。
- 入口：前端主实例 localhost:3080（唯一验收入口）、验证副本 :3081、后端 :2024。隧道 replica.896324.xyz 只能看渲染（页面接口指向本机 localhost，外部浏览器操作不了）。
- Sprites/Fly 凭据：用本机已登录的 flyctl（~/.fly/bin）取令牌写进后端配置；不要向主人索要 token，令牌不进仓库、不进报告。

## 验收铁律（违反过多次，代价是主人亲自翻出来）

- 宣布「修好/通过」之前：以主人身份、在 :3080 主实例、用真实点击走完真实流程、逐步截图、自己看截图下结论。接口返回对、代码改对、日志没报错，都只是辅助证据。
- 状态类改动（新建/删除/切换）刷新后再看一眼；有主题的，浅色、深色两态都看。
- 验收话术要像正常人说话，不许出现内部工具名等主人不会说的词；场景要能体现架构（文件层在计算睡着时办事 vs 必须唤醒计算的活）。
- 验收电池清单以仓库内清单原文为准，逐条跑、不许挑。

## 工作规矩

- 每次改完代码/文档立即 git commit + push，不攒本地。commit 不加 Claude 联名尾签（存量保留）。
- Settings 与面板数据必须真实，不许 mock；文档结论带实测数据与出处。
- **不留本地回退备份**：不建 ~/.hatch-backups 类目录、不给镜像打 pre-* 标签；回退靠 Git。数据库迁移按编号往前走，不另做数据备份。
- 密钥、令牌绝不进仓库；.env 类文件只在本机。
- 代码标准：易读、分层清楚，胜过炫技。
- 界面显示层用大白话，内部术语不直接露给主人看。
- 跟主人沟通只用中文。

## 安全边界（已定，不要重新议）

- 明文硬线：平台层只搬字节、代码不看内容为止；本机同一信任域，VM 内不加 TLS（2026-12-29 主人定）。
- 本项目与主人的公司电脑、公司数据完全无关：不许碰，不许把任何公司数据带进本项目。

## 状态以什么为准

- 当前进度与未完事项：以 git log、docs/ 与 tools/evidence/ 的最新报告为准，不要凭任何 Agent 的旧对话记忆下结论。报告与实测冲突时，实测赢。

## 运维手册（服务怎么起、本机 infra 怎么调）

脚本本身在仓库里（run-cluster.sh 等），本节只记脚本里看不出来的顺序、坑和凭据规矩。

### 服务清单与入口

- 后端编排：LangGraph 4 个副本，前面挂 Caddy 做负载（lb_policy first），对外 :2024。副本逐个间隔启动，不许一拥而上。
- 前端：主实例 :3080（仍是开发模式跑的）、验证副本 :3081（脚手架，可删，代码改动先落主仓库再同步过去）。
- 容器：都在 ~/.colima-hatch 的计算 VM（default）里：edge、sentinel、authd、egress-gate、hatch-home（把 R2 上那块盘挂成沙箱的 ~）、hatch-memory 和 hatch-postgres（记忆索引，可照文件重建）等，和 Muse 逐块的对照见 docs/muse-in-hatchos.md。宿主机的 18088/18082/18081 由平台层守着，转到容器映射的 170xx。存储 VM（profile fs）2026-12-30 起停用，没删，主人同意之前不许删。
- 容器面板 Dockge：:5002 是本项目这摊（:5001 是 homelab 的，不许碰）。5002 由平台层守着，计算 VM 睡着时打开它会自动叫醒。**坑：Dockge 里存的 compose 副本不会自动同步——在 Dockge 里点「启动」会拿旧配置重建线上容器。改完仓库里的 compose 配置，必须跑一次同步脚本再说。**
- 文件服务：Mac 上的一个进程（services/fileserver/r2api.py，平台层拉起来），直接读写 R2 桶 hatch-home-snapshots：你的文件走 18083，不叫醒 VM；18085、18086 登记 E2B、HatchOS VM 的 ~ 那两块盘归哪台机器用。机器里的文件都要先叫醒机器才看得到。主密钥不进机器。见 docs/storage-layer.md。
- 模型调用：后端经本机 magpie 网关调模型，不要另配官方 API 直连。

### 启动与生效

- Colima 先行：操作本项目容器前先确认 ~/.colima-hatch 这台在跑（它会自己睡；停启、换新机器都走平台层，不要直接 colima stop / delete，办法见 docs/vm-topology.md），命令显式带 DOCKER_HOST=unix://~/.colima-hatch/default/docker.sock。
- **改完后端代码必须重启副本才生效，前端改完要重启/重构建**——曾有修复在验证副本上点验通过、主实例没重启，主人打开还是旧的。生效后按验收铁律在 :3080 复验。
- langgraph CLI 版本是钉死的：langgraph-cli[inmem]==0.5.2 + langgraph-api==0.20.7，乱升级会散架。

### Cloudflare（铁律：只走本机登录态）

- **一切 Cloudflare 操作走这台 Mac 的本地登录态/凭据，不许用任何外部连接器代办**（主人 2026-12-26 定，起因是反复弹批准）。
- 隧道：命名隧道 muse-replica，用户级 LaunchAgent（com.cloudflare.cloudflared.replica）托管，配置在 ~/.cloudflared/config.yml。现在只有一条映射：replica.896324.xyz → localhost:3080。**app.896324.xyz、api.896324.xyz 都已删除，公网只留 replica，不要擅自恢复**（api 的删除记录见 tools/evidence/api-removal-20261229/REPORT.md）。
- ~/.cloudflared/cert.pem 只授权 896324.xyz 区，marquez.cc 不在内；要绑 marquez.cc 必须主人本人重跑 cloudflared tunnel login，Agent 办不了。
- Workers（cf-fs 部署在这）：工具链已装在 nvm 下（node v24.22.2，npm、wrangler 同目录）。**注意非交互 shell 不自动加载 nvm，调 node/wrangler 前先把 ~/.nvm/versions/node/*/bin 加进 PATH。** wrangler 已登录（2026-12-29 实测 `wrangler whoami`）：OAuth 登录态，账户与 .env 的 R2_ACCOUNT_ID 是同一个，权限含 workers、workers_scripts、workers_routes、workers_kv、d1、pages 的写，zone 只读，列表里没有 R2 一项。.env 里现有的 token 只有 R2 的 S3 权限，动不了 Workers。用本机 wrangler 部署 cf-fs 尚未实测。
- R2：桶 hatch-home-snapshots，你的文件、两块 JuiceFS 盘，和几处搬家前的老文件都在里面；访问走 S3 兼容凭据，在 .env 里，不进仓库。

### Supabase

- 托管 Postgres 是编排的状态层：对话、任务（hub）、检查点等都在里面；session 类数据按 UID 级隔离（主人定，主沙箱与家目录仍全机一份，是故意未动的单用户设计）。
- 登录走 Supabase Auth：全页硬登录，白名单只有主人的两个邮箱，只接了 GitHub 登录（Google 没接，主人 2026-12-28 定），免登续期 400 天。
- 审批等级等运行设置存在 Supabase 里、设置页可改，助手只能改严不能改松。
- 项目 URL 与各类 key 在后端 .env（仓库外），service_role key 权限极大，只许后端用，绝不进前端、不进仓库。已知残余：旧 service_role key 未轮换，动它先问主人。

### 存储运维

- ~ 的盘用 JuiceFS，一块盘同一时刻只许归一台机器写，别绕过登记自己去挂。老地方的文件和卷还留着，删之前再问主人，清单在 docs/storage-layer.md 第六节。整机断电、真实断网、跨机恢复这三项**至今未验**，不要对主人声称验过。
- Cloudflare 上还开着早先的试验 Worker `hatch-fs`，仓库里已经没有它的代码，没人用。
- 电话子 Agent（agent-backend/voice/）的公网域名已在安全加固时删除，日后接 Twilio 须先加回并带签名校验。
