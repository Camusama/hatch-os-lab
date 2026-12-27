# Fork 沙箱：休眠策略与数量上限（2026-12-27）

## 上限取值与依据（开工时实测）
- 实测：Colima 虚拟机总内存 2005512 kB（≈1958MiB），开工时 `MemAvailable` ≈ 1251–1295MiB
  （`colima ssh -- grep MemAvailable /proc/meminfo`，已含可回收页缓存）。
- 每个 fork 容器内存上限 512MiB（compose 里 sandbox 的 `mem_limit`，fork 沿用）；空闲实际占用约 12MiB。
  上限按**最坏情况（吃满 512MiB）**算，不按空闲占用算。
- 预留 256MiB 给内核与 docker 突发：`floor((1251 − 256) / 512) = 1`
  → **同时运行的 fork 上限 `FORK_MAX_RUNNING=1`**。
- 休眠的 fork 只占磁盘卷、不占内存，另设在册总数上限 **`FORK_MAX_LIVE=3`**（防卷堆积）。
- 均可用环境变量覆盖；Sprites fork 在云端、不占本机内存，不受这两个上限约束。
- 超限行为：`fork_sandbox` 拒绝新建（什么都不创建），唤醒休眠 fork 时若已有别的 fork 在运行也拒绝，
  都返回写明上限与处理办法的中文提示。检查与登记在同一事务、同一把 PG 咨询锁里，并发不会一起越线。

## 休眠策略
- fork 建好后登记进 `cell_activity`（cell = `fork-<id>`），与 sandbox / peer 走同一套 warden 休眠：
  闲置 `CELL_IDLE_SLEEP_MINUTES`（默认 15）分钟后 `docker stop`，卷与容器保留。
- 之后 `sandbox_exec` / `run_skill` 带 `env=fork-<id>` 时先唤醒（`docker start` + 探活）再执行，并刷新活动时间。
- `drop_fork` 同时删除 `cell_activity` 行。
- 实测发现并修掉的一个坑：协调器在 idle 档长睡，新登记/新唤醒的 cell 不会让它醒，
  首个 fork 超过 200 秒都没被休眠。现在登记与唤醒后都 `pace.wake()`，实测约 54 秒（闲置阈值 30 秒的测试配置）后休眠。

## 上限拒绝是本轮终局（2026-12-27 加）
- 现象：fork 因上限被拒后，模型换个名字再试，ask 档下每个新名字都弹一张新审批卡，没完没了。
- 修复（机制层，不靠 prompt）：`deny_ledger.fork_latch_*`。①`fork_sandbox` 在审批闸门**之前**先只读查上限，
  注定被拒的不弹卡；②一旦因上限被拒就给该 thread 闩上，本轮内再调 `fork_sandbox`（含换名）一律在闸门前
  短路，返回结构化 `{"denied":true,"final":true,"reason":"fork_cap_reached","hint":…}`，不查库、不弹卡、不创建；
  ③新一轮开始（loop_omb `on_chain_start`）才清闩；`set_thread_level` 不清，防止靠改等级绕开。
- 验证：见 `tools/evidence/battery-round3-20261227/`（B8b）。
