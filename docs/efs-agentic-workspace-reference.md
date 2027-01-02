# 参考：火山引擎 EFS Agentic Workspace（Agent 文件工作区）

- 出处：《EFS Agentic Workspace，面向 AI Agent 的高性能文件工作区》，火山引擎开发者社区，云存储团队（存储&数据库&中间件），2026-12-10
- 链接：https://developer.volcengine.com/articles/7717867918767177764
- 定位：与 Meta《How We Built Muse Network》、Max Xu《我视野里的下一代存算分离 Agent Sandbox Infra》（见 docs/fs-as-state-guidance.md）并列的重要参考。这是同一套思想在国内大厂生产环境（豆包）的落地版本。
- 说明：本文为我方提炼，非原文复制；文中规模数字均为原作者自述，未独立验证。

## 核心主张

给 Agent 供存储，交付单位要从「文件系统实例」细化到「目录空间」：一个用户一个空间（Filespace），按模板自动供给，权限、配额、QoS（服务质量分级）全部收在目录这一级治理；供给与治理统一到业务空间，业务方不再选地域、定规格、配网络、建目录。

## 关键设计

1. 双链路访问：沙箱在线走 FSX 客户端挂载（完整 POSIX 语义，git、SQLite、编译工具不改造可跑）；沙箱不在线时，用户与平台走 S3 API 读写同一目录——提前灌依赖与 Skill、事后取产物，都不依赖沙箱活着。
2. 存储独立生命周期：沙箱随任务生灭，目录常驻；新沙箱挂回同一目录即接续现场，跨会话、重试、换沙箱都不丢中间结果。
3. 目录级隔离与治理：每个空间独立配额与 QoS，一个用户写满打爆不波及他人；平台维护预热池，秒级交付、毫秒级挂载/卸载，计算与存储亲和调度（优先同可用区）。
4. 双重鉴权：IAM 加 POSIX 身份模拟；两条链路均支持 SSE-C 加密。

## 它的「下一站」（与本项目路线对照）

原文列的三个探索方向，与本项目已在做的事一一对应：

- 目录级快照作为任务的可信锚点、目录克隆 fork 多路并行试错、失败回滚——对应 livedisk/cf-fs 的检查点与回滚、Sprites 的 checkpoint/fork。
- 生命周期与冷热分层：冷数据自动下沉、容量收得回——对应块级 GC（活集 = head ∪ 检查点）与后续冷存策略。
- 小文件性能与跨可用区缓存——对应我们 fsync/小文件路径的已知短板。

## 与本项目的异同（选型先定这条）

- 同：双链路访问 = 我们的「块层挂载（livedisk）+ API 层（cf-fs）」双脸；每用户一个空间 ≈ 每用户一个家目录卷；「计算不在、存储照样办事」与电池 B13–B16 的验收口径一致。
- 异（路线分岔）：EFS 走文件层共享——文件锁之下同一目录可被万级沙箱并发挂载读写，为多 Agent 协作设计；我们与 Sprites 走块层独占——一块盘一个写者，靠检查点/fork 做并行。要不要「多个计算同时写同一份状态」，是选型时先于产品形态的决策。

## 与其他参考的关系

- 并列参考：docs/meta-muse-internals-reference.md（Ensky Lin《Meta Muse architecture notes》，Meta Muse 的黑盒实测数字）。
- 并列参考：docs/cloudflare-computer-reference.md（Cloudflare 开源的 @cloudflare/computer，DO + SQLite 的工作区加分级算力；原 cf-fs 试验的对照也在那里）。
