# 前端两处改动（2026-12-27）

## 一、界面固定浅色
- 根因：主题由 localStorage `replica-appearance` 决定；`layout.tsx` 的 beforeInteractive 脚本和 `settings-panel.tsx` 默认值都是 "dark"，且支持 "system"（跟随 prefers-color-scheme）。Mac 深色外观 → 存了 system 的实例变黑。
- 改法：`layout.tsx` 首次执行时把已存偏好一次性迁移为 light（标记 `replica-appearance-v2`），此后只有存值恰为 "dark"（用户在设置里主动点深色）才加 .dark，不再读 matchMedia；设置默认值改 light，移除「跟随系统」按钮。深色 CSS 保留。配色未动（主区 #fff、侧栏/面板 #f2f1ee）。
- 验证（该浏览器 `prefers-color-scheme: dark` 实测为 true）：
  - 预置存值 "system" → 打开后 class 为空、body 白、存值被归为 light：01-light-system-dark-migrated.png
  - 预置存值 "dark" 并刷新 → 仍白、存值 light：02-light-stored-dark-after-reload.png
  - 刷新后再看仍为白（两次 reload 均白）。
## 二、进对话直接置底
- 根因：`ScrollMemory`（thread/index.tsx）延迟 120ms 才定位，且离开时不在底部的对话会恢复旧 scrollTop。
- 改法：settled 后立即 scrollTop=scrollHeight + instant scrollToBottom，并在 6 帧内持续置底，内容区在此期间保持 opacity-0（原有 restoring 机制），之后显示；不再恢复旧位置。新消息跟随逻辑（StickToBottom）未动。
- 验证：逐帧采样滚动位置，点侧聊 1 后内容首次可见时 scrollTop=1260/1260（最底），全程未出现从顶部滚动；截图 03-side1-opens-at-bottom.png；切到侧聊 3：04-side3-opens-at-bottom.png（均见最新一条）。
- 说明：主对话刷新后同样在底部（01/02）。侧聊内容很多的最长对话约 9253px（主对话），已含在采样前状态中。
- 未碰后端、homelab、livedisk/。
