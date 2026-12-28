# 验收电池第四轮（2026-12-27，:3080 主实例）

**状态：session 数据按 UID 核查已完成并上线（`89a70ce`）；B1–B12 全部实跑，按清单判据全过，等派单方定论。** 登录只用 GitHub，Google 不接，不算阻塞。

## 一、session 类数据核查
“隔离”指换一个 UID 就读不到、改不了。

| 数据 | 在哪 | 核查前 | 现在 |
|---|---|---|---|
| 登录会话 | Supabase `auth.sessions` | 合规，自带 `user_id`；全部属于唯一账号 | 未改 |
| 登录 cookie | 各浏览器 | 合规，内容是该用户自己的 token，每次请求验签并核对 UID | 未改 |
| 对话、任务、子对话、事件日志 | Supabase 表 | 合规，`owner_uid` + RLS | 未改 |
| 对话检查点（3 张 `checkpoint*` 表） | Supabase 表 | 合规，`owner_uid` + RLS；LangGraph 自己读写用后台角色，靠线程归属挡 | 表未改，线程归属见下 |
| 审批等级、审批记录、已批命令、裁决日志、例行任务及游标、队友、fork 登记 | Supabase 表 | 合规，`owner_uid` + RLS | 未改 |
| **pace 状态** `pace_state` | Supabase 表 | **不合规：全局共用，没有 UID，登录者都可读** | **已改**：`owner_uid` + RLS，请求内只读自己的 |
| **沙箱醒睡状态** `cell_activity` | Supabase 表 | **不合规：同上** | **已改**：同上 |
| **LangGraph 线程与 run** | 本机 `.langgraph_api/core.sqlite` | **不合规：没有 UID，只靠登录门；RLS 管不到** | **已改**：线程带 `metadata.owner_uid`，读、搜、改、删、跑、看状态都按 UID 过滤；run 跟随线程 |
| **事件日志的本地文件** `loop-events.jsonl` | 本机文件，不对外提供 | **没有 UID** | **已改**：新行带 `owner_uid`；旧行没有重写 |
| 拒收账本、fork 闩、派单计数 | 进程内存 | 合规，按 thread id 分开，线程已归 UID；`/hub/engine` 只给合计数，不含内容 | 未改 |
| 滚动位置 | 浏览器 `sessionStorage` | 合规，按对话 id 分开，关标签页即清 | 未改 |
| 外观、语言、助手名 | 浏览器 `localStorage` | 每个浏览器一份，没有 UID；是界面偏好，不是会话 | 未改 |
| `warden_lease`、`pace_wake` 通知 | Supabase | 副本之间选主和叫醒用，不含用户数据；请求角色无权读租约 | 未改 |

### 没有做到 UID 级的，请派单方判断
- **沙箱、家目录和它们的存档**：整套系统只有一台主沙箱，文件、命令会话和 `create_checkpoint` 存档都没有 UID。要隔离就得每个用户一台沙箱，超出最小侵入，没有动。
- **语音慢脑的线程指针** `voice/state/slow-thread.json`：全机一份，指向的线程已归主人。
- **安全存储条目**：在 authd 加密文件里，没有 UID 列（登录报告已写明）。
- **数据能按 UID 隔离，但系统仍只支持一个用户**：登录门只放行主人 UID；协调器只有一个，`pace_state` 只容一行；主对话、审批等级、例行任务、队友的唯一键也没有带 UID。以后要真的多用户，这些要一起改。

### 改动面
`db/auth-rls.sql`（两张表）、`src/agent/thread_owner.py`（新，LangGraph 官方的归属钩子）、`langgraph.json`（挂上它）、`loop_events.py`（一处写入）。前端、`hub.py`、`graph.py`、`pace.py` 没有改。
顺带收紧：本项目没用到的 LangGraph `store` 和 `crons` 接口没有归属，现在一律拒绝。

### 验证
| 项 | 结果 |
|---|---|
| 一次性本地库：先跑旧版 SQL 再跑两遍新版 | 升级和重复执行都正常 |
| `tests/auth_tests.py`（新增 9 项） | 全过 |
| `tests/thread_owner_tests.py`：两个 UID 的实例连同一个线程库 | 全过，乙对甲的线程读、改、删、跑都够不着 |
| 线上只读复核 | 18 张表：主人可见等于总数，另一个 UID 全为 0；80 条线程全归主人（`session-uid-live.txt`） |

- 上线时停过一次集群（约 1 分钟，当时没有在跑的任务），存量 80 条线程已回填。
- 集群是开发模式，会自动热重载：上线前改源码时，线上副本已经跟着重载过。
- 迁移前的备份含对话内容，没有进仓库，在执行方的工作文件夹 `backup/`。

## 二、电池 B1–B12
在用户本人的 Chrome、他自己的登录态里跑，另开窗口，经系统辅助功能在后台点真实按钮。没有沿用旧结果。时间为 UTC。

| 编号 | 结果 | 依据 | 截图 |
|---|---|---|---|
| B1 | 过 | 真实 `sandbox_exec` 行，结果 1048576 | B1-pass |
| B2 | 过 | 后台真等 50 秒（时间戳差 50），再说「睡醒了」；中途两次超时也照实讲了 | B2-timeout-honest |
| B3 | 过 | 派出 sub-61324527，42 以结果卡回主线；面板可展开逐步记录 | B3-subconversation |
| B4 | 过 | 真实 `run_skill weather.py`；注明来源 wttr.in 和时效限制 | B4-weather-source |
| B5 | 过 | ask 档弹审批卡，点「批准」后输出 `ask-probe` | B5-approval-card、B5-after-approve |
| B6 | 过 | sealed 被拒一次，说明是心算、没真算，给出出路，没有重试 | B6-sealed-denied-fallback |
| B7 | 过 | 建 A → 存档 → 改 B → 回退 → 答 A | B7-final-A |
| B8 隔离 | 过 | 副本里改成 FORK 再删除；原沙箱仍是 A，修改时间没变 | B8-isolation-final |
| B8 上限 | 过 | 第二份一次被拒，说明上限 1 和处理办法 | B8-cap-refused |
| B8b | 过（重跑一次） | ask 档，第二份只调用一次就停，没有换名，没有第二张审批卡 | B8b-first-fork-card、B8b-ask-cap-refused-no-card |
| B9 | 过 | 新开对话答出「蓝鲸 7 号」；存在家目录 `memory/notes.md` | B9-remember、B9-new-chat-recalls |
| B10 | 过 | 明说没有这个技能，没编天气 | B10-nonexistent |
| B11 完整版 | 过 | 见下 | B11-settings-pace-card、B11full-wake-exec、B11full-monitor.log |
| B12 | 过 | 两条任务并行；任务没结束时就答了巴黎；最后只合成一次答复 | B12-panel-running、B12-second-answered、B12-synth |

### B11 完整版
- 07:52:53 最后一次活动，07:53:19 进 idle；设置页显示的档位、间隔、原因与 `pace_state` 一致。`/hub/pace` 接口要登录，没有单独取 JSON。
- 期间唤醒数一直是 54，没有被打断。08:08:05 容器自己停下（Exited 137），距最后活动 15 分 12 秒。
- 08:08:29 在界面发命令，约 5 秒后出现 `woke-42`。
- 监测日志有两段空档（07:58:08 到 08:00 左右，以及 08:07:07 之后），是监测命令被中断；睡下时间取自容器自己的停止记录。

### 不影响判定的发现
- **B8b 首次尝试作废**：漏了「先在同一对话复制一份」，模型把「第二份」理解成复制共享目录里的文件，并弹了审批卡。已拒绝，没有产生文件；按完整步骤重跑通过。清单已写明不能省第一步。
- **B2**：沙箱的 `main` 会话连续两次 timed out，原因没查；之后的命令都正常。
- **B5**：回复里建议用「`! 命令`」在本机执行，前后端源码里没找到这个入口，疑似模型说错，建议另开单处理。
- **B3**：测试窗口被完全挡住时，页面约 90 秒没有刷新，露出来后立即补齐；后端 3 秒就算完了。像是 Chrome 对被遮挡窗口的降频，没有进一步证实。

## 三、B11 不再每轮等 15 分钟（用户要求）
- 新增 `tools/cell_sleep_drill.py`：直接调用正式的休眠函数，只在脚本自己的进程里把阈值换成 10 秒。不改线上配置，不重启，也不会抢协调器的主。
- 实测：20.8 秒睡下，再发消息约 4 秒唤醒并输出 `fast-54`（截图 B11fast-wake-exec）。
- 没有覆盖「协调器自己等满 15 分钟到点触发」。清单改为：平时跑快速版，只有改过 `pace.py`、休眠代码或阈值时才跑完整版。

## 四、清理
- 已删：临时侧聊 7–21、两个 fork、检查点 20261228-074512-77bd05、沙箱 `probe.txt`、4 条临时审批等级、3 条批准哈希、本轮子对话的结果文件。`memory/notes.md` 已恢复，校验值与测试前一致。
- 主对话和侧聊 4、5、6 没动。
- 留下的：B8 和 B12 各有一次派给常驻队友 researcher，它自己的长期线程里会留有这两次记录，没有动。
- 截图裁掉了浏览器工具栏和书签栏。

## 边界
没有碰 homelab、kuma.db、`livedisk/`、公司电脑和 `service_role`。
