# 验收电池第四轮（2026-12-27，:3080 主实例）

**状态：第一步 session 数据按 UID 核查已完成，三处已改并上线。第二步 B1–B12 还没有跑，等用户在执行方的浏览器里登录一次 :3080。** 登录方式按用户决定只用 GitHub，Google 不接，不算阻塞。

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
| 编号 | 结果 |
|---|---|
| B1–B12 | **未测**，等登录。不沿用旧结果 |

## 边界
没有碰 homelab、kuma.db、`livedisk/`、公司电脑和 `service_role`。
