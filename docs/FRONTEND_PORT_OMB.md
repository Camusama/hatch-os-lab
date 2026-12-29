# agent-chat-ui ← OpenMausBot 前端移植对照（2026-12-27）

蓝本：`github.com/milind-soni/OpenMausBot` @ `fcd78fb`（本机克隆 `~/omb-ref/src`，只读参考）。
许可：Apache-2.0（`enterprise/` 除外，不碰）。搬运的样式/类名保留来源注释；商标（名称、吉祥物）不搬。
无法运行 OMB 原界面做并排截图（其本地服务对内置浏览器关闭），所以视觉规范以源码为准：`DESIGN.md`、`src/styles.css`（皮肤 token）、组件里的 Tailwind 类串。

## 技术栈对照

| 项 | OMB | 我们 | 结论 |
|---|---|---|---|
| CSS | Tailwind 4 + `@theme` token | Tailwind 4 + shadcn token | 同栈：**直接搬 token 与类串** |
| 字体 | Geist Variable / Geist Mono | Inter | 换 Geist（`@fontsource-variable/geist`）|
| 皮肤 | `[data-skin]` 自定义属性块 | `.dark` 类（next-themes 式） | 保留 `.dark` 机制（不回退主题两态），把 Daylight / Midnight 两套 token 映射进 `:root` / `.dark` |
| 图标 | lucide-react | lucide-react | 不变 |
| 代码高亮 | shiki | react-syntax-highlighter | 保留库，换配色与容器样式 |

## Token（直接搬）

| OMB token | Midnight（深） | Daylight（浅） | 用途 |
|---|---|---|---|
| `--color-app` | #171717 | **#ffffff** | 聊天区底（浅色纯白） |
| `--color-panel` | #0e0e0e | #f2f1ee | 侧栏/右栏「地面」 |
| `--color-raised` | #202020 | #e1e0db | 侧栏选中行 |
| `--color-card` | #1f1f1f | #eeede9 | 机器人气泡、卡片 |
| `--color-composer` | #1f1f1f | #ffffff | 输入框 pill |
| `--color-ink / -secondary / -tertiary` | #f5f5f5 / a8 / 91 | #0b0b0c / a3 / 99 | 文字三级 |
| `--color-accent` | #1084fe | #126fd4 | 强调 |
| `--color-bubble-user` | #5a5a5a | #0b0b0c（反色） | 用户气泡 |
| `--color-edge / hairline` | 6% ink / #383838 | 12% ink / 24% ink | 分栏线、细边 |
| 圆角阶梯 | 行 8 · 卡/菜单 12 · 对话框 16 · 气泡 18 · 输入框 22 | 同 | 全局 |

## 组件对照

| OMB（src/components） | 我们的落点 | 做法 |
|---|---|---|
| `styles.css` 皮肤块 + `body` 基线 | `app/globals.css` | **搬**：token、字体、抗锯齿、滚动条色 |
| `Sidebar.tsx`（[data-sidebar]、行 `rounded-lg`、分组标题小号灰字） | `thread/conversation-rail.tsx` | **适配**：保留全部 `data-testid` 与删除确认/级联逻辑，换类串与行样式 |
| `ChatView.tsx` 头部 + `.chat-column` | `thread/chat/chat-header.tsx`、`thread/chat/chat-view.tsx` | **适配**：去掉 LangGraph logo/GitHub/host 脚手架元素；列宽 `45rem`、气泡 max 35rem/80% |
| `chat-bubble.ts`（SIMPLE_USER_BUBBLE / SIMPLE_BOT_BUBBLE，15/22，r=18） | `messages/human.tsx`、`messages/ai.tsx` | **搬**类串 |
| `ChatMarkdown.tsx` + `.chat-md` CSS | `markdown-text.tsx`、`markdown-styles.css` | **重写样式**：行高 22、标题间距 16、表格卡片 r=12 + 0.5px 边、代码块圆角卡 |
| 工具调用/活动行（`ActivityRun/ActivitySection`） | `messages/tool-calls.tsx` | **重写**为折叠的低调卡片（保留展开原始输出） |
| `Composer.tsx` + `composer-simple.ts` + `elevated.ts` | `thread/composer/` | **适配**：圆角 pill、`SIMPLE_CONTROL` 圆形小按钮（上传/语音）、圆形发送键；斜杠菜单用 `bg-menu` 弹层；Hide Tool Calls 开关挪到更多项 |
| `ApprovalCard.tsx`（ELEVATED_CARD） | `messages/approval-card.tsx`、`messages/generic-interrupt.tsx` | **适配**：卡片样式，逻辑不动 |
| `ActivityPanel.tsx` / 右侧 bot panel | `thread/task-panel.tsx` | **适配**：保持按对话过滤、独立滚动、步骤进度；换成 panel 底、卡片 r=12、状态用小圆点+文字 |
| `BotSettingsDialog.tsx` / ui-modal | `settings-panel.tsx` | **适配**：对话框外观（r=16、`--color-menu` 底、分隔线）；字段逻辑不动 |
| `CallView` | `thread/voice/` | **只换外观**，入口改成输入框内圆形麦克风按钮 |
| 菜单/popover（`--radius-menu` 12、行高 30） | `thread/composer/slash-menu.tsx` | **搬** |

## 不搬

`enterprise/`、Electron/本机桥接、团队地图、路由日历、手机/云桌面等与本项目无关的面板；多语言 JSON（我们是中文固定文案）；吉祥物与品牌名。

## 必须保留（不许回退）

- 全部 `data-testid`（rail-*、task-*、验收脚本依赖）；
- 滚动位置：聊天打开时一步贴底，右栏按对话记住位置、右栏独立滚动；
- 主题 `.dark` 两态，浅色聊天区纯白 `#ffffff`；
- 侧聊：+ 即时新建、删除确认与级联、空白起始；审批卡、斜杠技能、语音入口、Settings 全部接原有真实后端。

## 分阶段

1. 本文档（不动代码）。
2. Token + 字体 + 全局基线 → 3. 左栏 + 头部 + 聊天列 → 4. 消息/Markdown/工具卡 → 5. 输入框 → 6. 右栏 + 审批卡 + Settings 外观 → 7. 浅/深两态截图自查与证据。每阶段一次 commit + push。
