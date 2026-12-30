# 面板三个选项与 Sprites 实测（2026-12-29，:3080 真实页面，临时侧聊，测完已删）

| 项 | 结果 | 依据 |
|---|---|---|
| 各显示各的 | 过 | `tab-hatchos.jpg`、`tab-local.jpg`、`tab-sprites.jpg`；刷新后选择仍在；深色见 `tab-sprites-dark.jpg` |
| 命令真的在 Sprites 跑 | 过 | `hostname` 答 `hatch-sbx-main`；页面里写的 `/workspace/page-check.txt` 用 `fly sprites file pull` 读回，内容一致 |
| `sleep 50` | 过 | 退出码 0，50.4 秒，进了最近命令 |
| 最近命令 | 过 | 逐条出现，按端分开，不混别的对话 |
| 睡醒 | 过 | 来命令变「运行中」；闲置后自动「休眠」；点「休眠」5.5 秒内睡下；`fly sprites info` 同时是 suspended |
| 忙时切换 | 过 | 拒绝并说明原因 |

- 修了一处：助手不知道 Sprites 机器的名字，看到 `hatch-sbx-main` 会怀疑没跑到云端。现在 `switch_compute` 会报机器名，复测答对。
- 官方命令行 `fly sprites file pull` 在休眠时也能读到文件，但读完机器是 running：读就会叫醒。
- 切换快慢不稳：13 次计时里 6 次在 1 秒内，5 次 2 到 4 秒，2 次超过 9 秒。原因没查清，没有改。
- 没测：本地电脑那端在页面上真跑命令（每条都要主人批准）；深色是临时给页面加样式看的，没有改主人的外观设置。
