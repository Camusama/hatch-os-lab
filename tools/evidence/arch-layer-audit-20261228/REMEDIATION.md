# 分层审计整改报告

规格：同目录 `REPORT.md`（13 个结构性问题、12 个小瑕疵、4 个风格项）。验收：文末，证据在 `tools/evidence/battery-remediation-20261228/`。

| 阶段 | 提交 |
|---|---|
| 一·补边界 | `d3b3ffe` |
| 二·断环与去副作用 | `35372db` |
| 三·前端收口 | `a589921` |
| 四·拆大文件与纯逻辑 | `ce27f2c` |
| 验收中发现并修的 | `5f95a07`、`c1c86f8` |

## 结构性问题

| 项 | 结果 | 怎么修的 | 提交 |
|---|---|---|---|
| S1 上帝模块 | 修了 | `graph.py` 2338 行 → 约 60 行，只装配。拆成 `tools/`（按领域 6 个文件）、`policy/`、`subagents.py`、`routines.py`、`warden.py`、`prompts.py`、`forks.py`、`vmops.py`。系统提示词与拆前逐字相同（取旧版本真比过） | `ce27f2c` |
| S2 import 起协调器 | 修了 | 新入口 `server.py`，协调器在 lifespan 里起、退出时主动交还租约。import `graph` / `api` / `warden` 不起线程、不抢租约，有测试守着 | `35372db` |
| S3 七模块成环 | 修了 | 抽出 `lg_client`、`edge_client`、`home_client`、`schema`；引擎名改成参数传。`layers_tests.py` 用 AST 检查全仓无环 | `35372db` |
| S4 前端路由越层 | 修了 | 编排服务加 `/hub/system`、`/hub/logs`、`/hub/approval-levels`、`/hub/connections/…`；前端两个路由只转发。主 agent 口令已从前端拿掉。`tools/approval_levels.py` 改调同一套函数；`tools/pg_thread_stats.py` 没有调用方了，删除 | `a589921` |
| S5 删对话两套 | 修了 | 设置页改走 `DELETE /hub/conversations/{id}`；通配转发收成 5 条白名单，其余 404 | `a589921` |
| S6 provider 接口半截 | 修了 | `exec / skills / save_skill / run_skill / fork / destroy_fork` 都是接口方法，句柄不透明，能力差异用属性表达；上层不出现后端名。容器查看单独成 `containers.py` | `ce27f2c` |
| S7 Sprites 绕过 sentinel | 修了 | `vmops.py`：每次动 VM 先过范围 → 等级 → 批文 → 写 `vm_audit` → 才交给 provider，查不到或记不下就不执行；本地之后仍过 sentinel | `ce27f2c` |
| S8 闸门靠自觉 | 修了 | 工具用 `@spec.declare` 声明性质，装配时统一套闸门；没声明的按「对外」过闸。打电话、写家目录、存技能都过闸。`set_thread_level` 只能改严，放宽只有设置页一个入口 | `d3b3ffe` |
| S9 裁决两处且方向相反 | 修了 | 唯一一份无 I/O 的 `policy/approval.py`，sentinel 放逐字相同的副本，契约测试比对文件、裁决表和批文哈希原文。查不到等级或批文，两边都拒绝 | `d3b3ffe` |
| S10 sentinel 信自报身份 | 修了 | 每个调用方一把口令，请求体里的 caller 只进审计。真从 peer-bob 容器里冒充主 agent 试过，被拒 | `d3b3ffe` |
| S11 决策与读写库揉在一起 | 修了 | 审批在 `policy/approval.py`；派单拒绝、fork 限额、子对话终态在 `policy/decisions.py`，都是先查事实、纯函数裁决、再写 | `d3b3ffe` `ce27f2c` |
| S12 `hub.py` 与读接口写库 | 修了 | 拆成 `conversations / tasks / maintenance / api`。任务行改由子对话变化时同一事务映射，GET 与 SSE 只读 | `ce27f2c` |
| S13 建表四处 | 修了 | 唯一入口 `db/migrate.py` + `db/migrations/0001–0004`；运行时只核对版本，落后就不启动。已在正式库执行，存量行数前后一致 | `ce27f2c` |

## 小瑕疵与风格项

| 项 | 结果 | 说明 | 提交 |
|---|---|---|---|
| M1 外呼令牌 | 修了 | `VOICE_API_TOKEN / VOICE_CALL_URL / VOICE_BOT_URL` 走环境变量。Twilio 三项还没有，没真拨过电话 | `d3b3ffe` |
| M2 日志读错文件 | 修了 | 四个副本的日志按时间合成一份，标明来自哪个副本 | `a589921` |
| M3 edge 端口 | 修了 | 全仓 18088，含旧脚本；`demo-vault.sh` 整套重跑全过 | `d3b3ffe` |
| M4 正则抠端口 | 修了 | sentinel 加 `/status`，弹窗的端口由它报 | `a589921` |
| M5 读框架内部表 | 修了 | 全部收进 `lg_store.py`，有测试守着 | `a589921` |
| M6 口令缺失 | 修了 | fileserver、callserver、edge 一律拒绝；compose 缺口令拒绝启动 | `d3b3ffe` |
| M7 M8 HTTP 客户端 | 修了 | 后端各一份显式客户端，不再改全局 `urllib`；前端转发与取数各一份 | `35372db` `a589921` |
| M9 重复小规则 | 修了 | 挂卡判断、停在审批、哪些线程不能清、侧聊编号、闲置分钟各一处 | `35372db` `a589921` |
| M10 拷贝文件 | 修了 | 逐字比对进 `contract_tests.py`，并加了 GitHub Actions | `d3b3ffe` `a589921` |
| M11 设置面板 | 修了 | 1453 行拆成外壳 + 10 个分区文件，取数收进 `lib/api/` | `a589921` |
| M12 反向依赖 | 修了 | 类型挪进 `lib`，连接表单挪进 `components` | `a589921` |
| T1 T2 | 修了 | 残留代码删掉；`run-cluster.sh` 的端口防呆修好 | `35372db` `d3b3ffe` |
| T3 | 没做 | 根目录 `agent/` 没改名：`demo-vault.sh`、m2 / m7 演练和设置页账本都按这个路径用它，挪动收益小 | — |
| T4 | 大部分 | 随拆分清掉了 `graph.py` 里的重复 import | `ce27f2c` |

## 配置与密钥

- 登录代理口令、安全盒管理口令都换成新随机值，只在本机 `.env`。旧值已确认 403；四条条目的编号和状态不变。
- edge 只听本机回环，局域网地址已连不上。
- 新增 5 把内部口令（4 个调用方 + 1 把投递用），`tools/gen_secrets.sh` 负责生成与更换；VPS 部署脚本用同一份名单。
- 顺带堵上：edge 的 `/deliver` 原来谁都能调，同网的 peer 能跳过审批、冒名投递。

## 全量验收

B1–B18 与 B8b 全过，B11 跑的是真等 15 分钟的完整版。逐条结果见 `tools/evidence/battery-remediation-20261228/REPORT.md`。
补验：设置页设备、存储、权限三页与两个 info 弹窗的数值和 `docker` 实况逐项一致；设置页删对话走正规路径；安全盒能打开、四条都在。
自动测试：离线 12 组、一次性真库 2 组、前端分层与文案 2 组，全过；GitHub Actions 每次推送都跑。

## 验收中发现并修掉的

1. **删掉的对话留下孤儿任务。** 面板的读接口每秒写库，删除的同时把任务又写了回来（S12 的实际后果，界面上实测到）。
2. **写进度与删除互相死锁。** 新写的真库测试抓到，改成同一加锁顺序。
3. **排队消息插队。** 第三阶段改动引入：对话还没装载好时连发两句，第二句先到。已修，重跑通过。
4. **删对话时子任务还在跑**，会留下登记和一条事件，让协调器以为有人在等审批。已修，重跑无残留。
5. **连接管理服务（:19090）拿着旧口令。** 换口令后重启，断开与恢复都试过。

## 没做、没测到的

- **T3** 没做，原因见上表。
- **云端 VM（Sprites）** 的新接口只用假 fly 测过，没在真机器上跑，会产生云费用。VPS 只核对了配置能解析，没重新部署。
- **外呼** 没真拨：Twilio 三项未配置。
- `thread_owner_tests.py` 要一次性实例，这次没跑；对应代码只改了一行注释。
- **本机库的口令** `hatchlab-teaching` 仍写在 compose 里：只用于离线播种的库，不对外开端口，不在规格点名的两个之内。
- 旧口令仍在 git 历史里，已作废。
- 每日简报没有单独触发；它的代码只搬了位置，离线 20 条全过。

## 原有、不在规格内、没动的

- 切到一条**正在回复**的对话马上发消息，会顶掉上一轮的答复。
- 消息还在排队时切走，要切回来才会发出。
- 15 条更早的孤儿任务和 1 条无主线程还在库里，可用 `tools/hub_cleanup.py --apply` 清（会先备份）。
- 家目录服务的底座镜像不在本机，由 `livedisk/` 构建，是禁区。这次用现网镜像打底重建，只换了应用文件。

## 留下的痕迹

- 安全盒验收脚本跑了两次（第一次卡在旧端口），收件箱多了演示消息，下次每日简报可能会提到。
- 家目录多一份存档 `before-remediation`，可随时删。
