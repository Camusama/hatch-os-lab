# 深色主题分层修复 2026-12-27
- 源头核对：OpenMausBot 原版 Midnight（omb-ref/src/src/styles.css:365）= app #171717 / panel #0e0e0e / card #1f1f1f，纯中性灰，无暖色。我们的移植映射是对的，不是映射错误；"一坨黑"是原版台阶本身太窄（panel→app→card 仅约 9/8 级亮度）。
- 偏离原版（任务允许的情形）：仅改 `.dark` 变量，改走更宽的中性灰阶梯：
  panel #0e0e0e→#111111，app #171717→#1e1e1e，card/composer #1f1f1f→#2a2a2a，menu→#333333，inset→#252525，raised→#303030，control→#383838，hairline→#4d4d4d，edge 6%→14% 白，user bubble #5a5a5a→#585858，code-bg #121212→#161616，scrollbar→#505050。
- 浅色块 `:root` 未改动一个字符。
- 截图：01 修复前深色主界面；02 修复后同位置；03 任务面板展开；04 设置；05 侧聊；06 浅色主界面（与改前一致）。
