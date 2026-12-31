"""协调器：判停滞、接手到期的例行任务、停掉闲置的 cell。

每个副本都有一个待命线程，抢到租约的那个当主（warden_lease.py），节奏见 pace.py。
只由服务启动时调 start()；import 本模块不起线程。
"""
import logging
import os
import threading
import time
import uuid

from agent.background import pace, routines, warden_lease
from agent.common import db
from agent.compute import cells, home_backup, machine
from agent.subagents import child_reports, subconversations
from agent.threads import message_queue
from integrations import lg_client
from integrations.hatchos import edge_client

_log = logging.getLogger(__name__)
CELL_CHECK_S = 60
_current_lease: warden_lease.Lease | None = None   # 本副本的租约，正常退出时交还


def _refresh_cell_activity(names):
    """从各 cell 自己的记录里取最近活动时间，只增不减；取不到就保留旧值。"""
    inbox = (edge_client.request("/inbox", None, main_agent=True, method="GET", look=True).get("inbox") or []
             if any(cell.startswith("peer-") for cell in names) else [])
    for cell in names:
        records = cells.probe(cell)
        if cell == cells.VM or cell.startswith("fork-"):
            items = records.get("entries") or []
        else:
            name = cell.removeprefix("peer-")
            items = (records.get("received") or []) + [m for m in inbox if m.get("from") == name]
        ts = max((m["ts"] for m in items if m.get("ts")), default=None)
        if ts is not None:
            with db.connect() as c:
                # 与 now() 取小：容器时钟偏快也不会写进未来时间
                c.execute("update cell_activity set updated_at=now(), "
                          "last_activity_at=least(to_timestamp(%s), now()) where cell=%s "
                          "and coalesce(last_activity_at, '-infinity') "
                          "< least(to_timestamp(%s), now())", (ts, cell, ts))


def cell_sleep_round():
    """停掉闲置超过 CELL_IDLE_SLEEP_MINUTES 的 cell。加锁与停机见 cells.sleep_cell。"""
    minutes = cells.idle_minutes()
    with db.connect() as c:
        awake = [r[0] for r in c.execute(
            "select cell from cell_activity where state='running'").fetchall()]
    try:
        _refresh_cell_activity(awake)
    except Exception as exc:
        _log.warning("cell 活动时间刷新失败：%s", exc)
    for cell in awake:
        slept, err = cells.sleep_cell(cell, minutes * 60)
        if err:
            _log.warning("cell %s 停机失败，下轮重试：%s", cell, err)
        elif slept:
            _log.warning("cell %s 闲置超过 %g 分钟，已休眠", cell, minutes)


def _wake_receivers():
    """发件箱里还有没送到的，把收件的同伴叫醒：投递由 sentinel 重试，但它启停不了别的 cell。"""
    with db.connect() as c:
        waiting = [r[0] for r in c.execute(
            "select distinct to_target from outbox where delivered_at is null and failed_at is null "
            "and to_target <> 'user'").fetchall()]
    for name in waiting:
        failed = cells.ensure_awake(f"peer-{name}")
        if failed:
            _log.warning("发件箱有给 %s 的消息，但没叫醒它：%s", name, failed)


def _warden_loop():
    """常驻待命循环：每个副本都跑。抢到租约（见 warden_lease.py）就当主，跑 _coordinate；
    丢了租约（被别的副本接走 / 库长时间连不上）就退回待命，继续抢。
    持锁副本死了又没人重启时，租约过期后别的副本在一个 TTL 内接班。"""
    holder = f"pid{os.getpid()}-{uuid.uuid4().hex[:6]}"
    global _current_lease
    lease = _current_lease = warden_lease.Lease(db.connect, holder)
    while True:
        try:
            if lease.try_acquire():
                _log.warning("warden %s 拿到租约 epoch=%s，开始当主", holder, lease.epoch)
                try:
                    _coordinate(lease, holder)
                except Exception as exc:
                    _log.warning("warden 主循环异常退出：%s", exc)
                lease.release()
                _log.warning("warden %s 退位，回到待命", holder)
        except Exception as exc:
            _log.warning("warden 抢租约出错：%s", exc)
        time.sleep(max(1.0, lease.ttl / 3))


def _coordinate(lease, holder):
    """当主期间的主循环。每一轮：观察条件 → 清停滞、接例行任务（按 PACE_SWEEP_MIN_S 节流）→ 定档；
    每 CELL_CHECK_S 秒查一次闲置的 cell。节奏是三档自适应 pace（见 pace.py，状态在 GET /hub/pace）。
    每次动手前先看租约还在不在，不在就立刻返回（退位）。"""
    coordinator = pace.Coordinator(holder=holder)
    next_cell_check = 0.0
    failing = False
    while lease.held():
        deadline = None
        try:
            with db.connect() as c:
                conditions = coordinator.observe(c, lg_client.interrupted)
                if coordinator.should_sweep():
                    _sweep_stalled(c)
                    _start_due_routines(c)
                    threading.Thread(target=message_queue.sweep, daemon=True).start()
                deadline = _seconds_to_next_event(c)
                coordinator.update(c, conditions)
            failing = False
        except Exception as exc:
            if not failing:   # 忙档一秒四轮，同一次故障只记第一条
                _log.warning("协调器这一轮没做完，下一轮再试：%s: %s", type(exc).__name__, exc)
            failing = True
        if not lease.held():
            return
        if time.monotonic() >= next_cell_check:
            next_cell_check = time.monotonic() + CELL_CHECK_S
            try:
                _look_after_machine()
            except Exception as exc:
                _log.warning("cell 休眠检查失败：%s", exc)
        coordinator.wait(coordinator.tier or "busy", deadline)


def _look_after_machine():
    machine.wake_for_outbox()
    if machine.state() != "awake":   # 整台睡着时里面没有东西可看，更不许为了看一眼把它叫醒
        return
    _wake_receivers()
    cell_sleep_round()
    if not home_backup.start_if_due():   # 正在备份就先不睡，下一轮再看
        machine.sleep_if_idle()


def _sweep_stalled(c):
    """太久没心跳的子对话标成停滞，并把失败回报给派它的对话。"""
    stalled = subconversations.mark_stalled(c)
    c.commit()   # 送达线程要能看到 stalled 状态
    for sub_id, parent, agent, task, why in stalled:
        threading.Thread(target=child_reports.deliver, daemon=True,
                         args=(sub_id, parent, agent or "", task, "failed", why, None)).start()


def _start_due_routines(c):
    for name in routines.due(c):
        threading.Thread(target=routines.run, args=(name,), daemon=True).start()


def _seconds_to_next_event(c) -> float | None:
    """离最近一件到点的事还有几秒：例行任务到期，或某个醒着的 cell 该判休眠了，或整台该睡了。idle 长睡不能越过它。"""
    routine = c.execute("select min(extract(epoch from next_due - now())) "
                        "from routines where enabled").fetchone()[0]
    # 整台睡着时，登记里还写着醒着的 cell 不用判
    oldest_activity = None if machine.state() != "awake" else c.execute("select min(extract(epoch from coalesce(last_activity_at, now()) "
                                "- now())) from cell_activity where state='running'").fetchone()[0]
    waits = []
    if routine is not None:
        waits.append(float(routine))
    if oldest_activity is not None:
        waits.append(float(oldest_activity) + cells.idle_minutes() * 60 + 1)
    waits.append(machine.seconds_to_check())
    return min((w for w in waits if w is not None), default=None)


def start() -> None:
    """由服务启动时调一次（server.py 的 lifespan）。import 本模块不会起线程、不会抢租约。"""
    threading.Thread(target=_warden_loop, daemon=True, name="warden").start()


def stop() -> None:
    """服务正常退出时主动交出租约，别的副本不用等它过期。"""
    if _current_lease:
        _current_lease.release()
