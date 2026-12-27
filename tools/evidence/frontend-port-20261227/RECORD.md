# 前端移植（OpenMausBot 视觉规范）证据记录 — 2026-12-27

实例：http://localhost:3080（Next dev，真实后端）。浏览器：内置 agent browser，视口约 1280x720。
代码提交：3d2d552（移植对照文档）、5fb8aa4（主题/布局/消息/输入框/任务面板）、8b99ef9（空白侧聊提示、状态色换成 token）。

| 图 | 内容 |
|---|---|
| 01-main-chat-light | 浅色主对话：聊天区纯白，气泡、工具卡、代码、输入框、右栏任务 |
| 02-task-panel-steps-light | 点开一个已完成任务，显示后端返回的真实步骤进度（第 3 步等） |
| 03-side-chat-created-light | 点侧聊“＋”后立刻出现“侧聊 2”，空白起步，右栏为该对话自己的空任务提示 |
| 04-side-chat-delete-confirm-light | 删除二次确认条 |
| 05-side-chat-deleted-back-to-main-light | 确认删除后回到主对话，主对话滚动位置保持 |
| 06-slash-menu-light | 输入 “/” 出现真实技能列表 |
| 07-main-chat-dark | 深色主对话 |
| 08-task-panel-steps-dark | 深色任务步骤进度 |
| 09-side-chat-create-delete-confirm-dark | 深色下新建侧聊 + 删除确认 |
| 10-settings-dark | 深色设置面板（读到真实计数：会话线程 50 条等） |

## 未充分验证 / 已知偏差
- 未与 OpenMausBot 原界面并排对比（其 UI 在内置浏览器里被拦截），仅依据源码（commit fcd78fb）取值。
- 侧聊删除的后端级联只通过界面观察（侧栏条目消失、回到主对话），未单独查库。
- 未截图：审批卡、语音模式界面、窄屏、超长消息/超宽表格压力测试、浅色设置面板（只在会话中看过，未存档）。
- 滚动位置记忆：只观察到删除侧聊后主对话位置保持，未做系统回归。
- 未跑 lint、单元测试、生产 build；仅 `tsc --noEmit` 通过。
- Next 开发指示徽标用 CSS 隐藏（遮住设置按钮），未查它报告的具体内容。
- 删除操作只作用于我自己新建的临时侧聊；“侧聊 1”未动。
- 未改后端，未动 livedisk/、homelab。

## 浅色模式取值（派单方已确认：页面与主聊天区纯白，侧栏/右栏保持 OMB 原浅灰，细边框分隔）
- 页面背景 / 主聊天区：`--app` = #ffffff（纯白）
- 侧栏 / 右侧任务面板：`--panel` = #f2f1ee，取自 OMB 源码 src/src/styles.css:866（Daylight 的 `--color-panel`，注释 "the ground"）。该值本身略偏暖，是原值，未自行调色。
- 分隔线：`--edge` = #0b0b0c1f（0.5px）；卡片 `--card` = #eeede9；气泡(用户) #0b0b0c；强调 #126fd4。
- 深色：app #171717、panel #0e0e0e、edge #f5f5f50f。
