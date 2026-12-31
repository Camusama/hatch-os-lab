# Warden 租约锁与接班（2026-12-27）

代码：`agent-backend/src/agent/background/warden_lease.py`，`warden.py` 的 `_warden_loop`（待命与抢租约）和 `_coordinate`（当主）。表：`warden_lease`。

**旧缺口**：协调器靠一次性 `pg_try_advisory_lock`；抢不到的副本 warden 线程直接退出。
持锁副本死了锁会释放，但没有任何副本还在抢——不重启就没有协调器。

**现在**：每个副本常驻「待命→当主→丢租约→待命」循环。租约一行（holder / epoch / expires_at），
TTL 默认 15s（`WARDEN_LEASE_TTL_S`），独立心跳线程每 TTL/3 续期；时间全用 PG 的 `now()`。
持锁副本死了，租约到期后别的副本抢到并 epoch+1；续不上（被别人拿走，或库连不上超过 TTL）自行退位。
主循环每次动手前检查租约。已知边界：检查与动手之间有毫秒级窗口，warden 的动作本来就是条件更新/幂等的；
旧主被整体冻结超过 TTL 再醒来时，在它下一次检查前不会动手。

实测见 `tools/evidence/legacy3-20261227/03-warden-failover-drill.log`。
