# 遗留三件 实测记录（2026-12-27）
1. 设置页线程列表 → Supabase：`01-settings-data-control-supabase.png`（页面 11 线程 / 256 检查点）对照 `01-supabase-count.txt`（Supabase 11 / 256；旧 SQLite 30 / 160 已不再读）。
2. Fork 上限与休眠：`02-fork-cap-sleep-drill.log`（建 B 被拒、休眠 54s、唤醒 1.4s、休眠中的 A 在 B 运行时唤醒被拒、总数上限拒第 4 个）。测试用 CELL_IDLE_SLEEP_MINUTES=0.5，已恢复默认 15。
3. Warden 接班：`03-warden-failover-drill.log`（kill -9 持锁副本整树，13.6s 后别的副本 epoch 2→3 接管，旧副本未被拉起，无双主采样）。另测强改租约：旧主 3 秒内日志「租约被别的副本拿走，退位」，过期后由另一副本接手（控制台输出，未单独存档）。
未独立验证：并发建 fork 的咨询锁竞争；Sprites 后端；旧主整体冻结后恢复的场景；复核请看日志与截图。
