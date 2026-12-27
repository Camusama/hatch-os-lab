# 前端配色对齐 OpenMausBot 原版（浅色）

## 原版数值出处
应用内置 UI 已打包压缩，没有源码仓库。读的是 `/Applications/OpenMausBot.app/Contents/Resources/ui/assets/` 里的打包文件（压缩成单行，无行号，下面给的是文件与选择器）：

| 项 | 原版值 | 出处 |
|---|---|---|
| 浅色皮肤 | `[data-skin=daylight]` | `PhoneAppDialog-CCodCT2K.css`（主样式表就打在这个文件里） |
| 聊天区背景 `--color-app` | `#fff` | 同上，daylight 块 |
| 输入框 `--color-composer` | `#fff` | 同上 |
| 助手气泡/卡片 `--color-card` | `#eeede9` | 同上 |
| 墨色 `--color-ink` | `#0b0b0c` | 同上 |
| 皮肤自带 `--color-bubble-user` | `#0b0b0c`，字 `#fff` | 同上（**这正是现在复刻里的黑**） |
| 用户气泡实际渲染 | 带 `user-bubble-colored`：`background-color: color-mix(in srgb, var(--bubble-hue) 20%, var(--color-app))`，字色 `var(--color-ink)` | 同上 `.user-bubble-colored` 规则；`ChatView-Bkb4-NHO.js` 里 `D&&"user-bubble-colored"` |
| `--bubble-hue` 来源 | 当前对话机器人的颜色，查 mascot 色表；MausBot 是 `chrome` = `#B3BAC4` | `new-room-DHvvowef.js` 的 `zt()`、`mascot-DLap8QLL.js` 的 `Z3`；`~/.openmausbot/bots.json` |
| 开关 | `omb-color-user-bubbles`，只有存成 `"0"` 才关，默认开 | `AdminOnly-CCNghViB.js` |

结论：原版浅色下用户气泡不是黑的，是机器人颜色按 20% 混进白底的淡色气泡，深色字。皮肤里的黑 `#0b0b0c` 只是没开着色时的兜底。

## 改了什么
只改 `agent-chat-ui/src/app/globals.css` 浅色 `:root` 两行，`.dark` 没动：

| 变量 | 改前 | 改后 |
|---|---|---|
| `--bubble-user` | `#0b0b0c` | `color-mix(in srgb, #b3bac4 20%, var(--app))`，白底上算出 `#f0f1f3` |
| `--bubble-user-ink` | `#ffffff` | `var(--ink)`（`#0b0b0c`） |

其余项核对结果：聊天区背景 `#fff`、输入框 `#fff`、助手气泡/卡片 `#eeede9` 都和原版一致，没动。
既定决定：侧栏/右面板 `#f2f1ee`、主区白底，与原版 daylight 的 `--color-panel`、`--color-app` 一致，无冲突。

## 验证（localhost:3080）
- 开临时「侧聊 6」发一条消息：用户气泡实测 `color(srgb 0.9404 0.9459 0.9537)` ≈ `#f0f1f3`，字 `rgb(11,11,12)`。截图 `01-temp-chat-user-bubble.png`。
- 主对话截图 `02-main-chat.png`：用户气泡同为淡灰，助手卡片 `#eeede9`，侧栏 `#f2f1ee`，整体没带歪。
- 临时对话已删。侧聊 5 不是我建的（别的任务在用，还有一张待批准卡），没动。

## 没验到的
- 没能在原版应用里并排渲染：浏览器拦了 127.0.0.1:8799，原版应用本身当前是深色。原版数值全来自打包的样式和脚本，没有靠截图比对。
- 复刻里没有“按机器人换颜色”的机制，这里固定用 MausBot 的 chrome 色。
- 深色、后端、homelab、livedisk/ 没碰。
