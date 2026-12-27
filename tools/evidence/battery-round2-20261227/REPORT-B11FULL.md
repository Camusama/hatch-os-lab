# B11 完整版：真实 idle 唤醒（2026-12-27，:3080 主实例，hatch 专用 VM）

结论：**PASS**。pace 进入 idle、沙箱（cell）按 15 分钟闲置真实睡下、再发 exec 能唤醒且输出正确。未超 90 分钟（实际约 16 分钟）。
文档定义：docs/acceptance-battery.md 的 B11 只定义了轻量版（档位/间隔/原因可见且与实际一致）并注明真 idle 唤醒需长等待；本次按派单与 docs/adaptive-pace.md、fork-limits.md（`CELL_IDLE_SLEEP_MINUTES`=15 → docker stop）补测。

## 时间线（UTC，全部来自 B11full-monitor.log 与 /hub/pace）
| 时间 | 事件 |
|---|---|
| 22:43:10 | 临时侧聊发 exec（`python3 -c "print(2**20)"`），pace 切 busy（run_started）。回 `1048576`，exit=0（cell 醒态，hatch-sandbox Up） |
| 22:43:56 | pace 回 **idle**（无运行/挂起子对话，30s 无活动）。此后完全不碰对话 |
| 22:45–22:58 | 全程 idle；since_activity_s 110 → 410 → 711 → 904；wakes/switches 恒为 17/20，无额外活动 |
| 22:58:25 | **hatch-sandbox 被 docker stop（Exited 137）**——距最后一次活动 15 分钟，与 CELL_IDLE_SLEEP_MINUTES=15 吻合 |
| 22:58:36 | 睡下态快照：pace 仍 idle（B11full-pace-asleep.json） |
| 22:58:50 | 发第二条 exec：`echo woke-$((6*7))` |
| 22:58:50.9 | pace idle→busy，last_wake_reason=run_started（NOTIFY 唤醒，约 1 s 内） |
| 22:58:53.3 | hatch-sandbox 重新启动（StartedAt） |
| ≤22:58:57 | 结果出现：`woke-42`，exit=0。**唤醒到出结果 ≈ 7 s 以内**（发送→界面见到结果，含轮询粒度） |

输出正确：`woke-42`（是 shell 现算 6*7，不是模型心算；工具调用行与结果卡均在界面上）。

## 证据文件（本目录）
- B11full-monitor.log（每 30 s：沙箱状态 + pace 档位/距上次活动/wakes/switches）
- B11full-pace-awake.json、B11full-pace-asleep.json、B11full-pace-after-wake.json
- B11full-wake-exec.png（唤醒后的 woke-42 截图）
- t0.txt / t_send.txt / t_send2.txt / t_done.txt（时间戳）

## 说明与限制
- “idle 档”不等于沙箱睡：pace 在 30 s 后即 idle，沙箱睡是另一套 15 分钟闲置计时；两者都已分别观测到。
- 未能读 PG 的 cell_activity 表（hatch-postgres 里没有该表，状态应在远程 PG），睡下判据用 docker 状态（Exited 137 + FinishedAt 22:58:25）。
- 期间 :3080 页面浏览器曾被另一会话占用一次，已重开，不影响结果；无其他对话/agent 活动打断 idle 计时（wakes 恒 17）。

## 清理
- 临时侧聊：本次建的“侧聊 6”（含两条 exec）与一条误建的空“侧聊 5”均已删除；主对话、侧聊 1–4 未动（界面核对仅剩主对话 + 侧聊 1–4）。
- 未触碰：homelab VM、kuma.db、livedisk/、公司电脑、真实凭据。
