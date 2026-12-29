"""协调器：判停滞、接手到期的例行任务、停掉闲置的 cell。

每个副本都有一个待命线程，抢到租约的那个当主（warden_lease.py），节奏见 pace.py。
只由服务启动时调 start()；import 本模块不起线程。
"""
import logging
import os
import threading
import time
import uuid

from agent import cells, db, edge_client, lg_client, pace, routines, subagents, tasks, warden_lease

_log = logging.getLogger(__name__)


def _refresh_cell_activity(names):
    """从各 cell 自己的记录里取最近活动时间，只增不减；取不到就保留旧值。"""
    inbox = (edge_client.request("/inbox", None, method="GET").get("inbox") or []
             if any(cell.startswith("peer-") for cell in names) else [])
    for cell in names:
        r = cells.probe(cell)
        if cell == "sandbox" or cell.startswith("fork-"):
            items = r.get("entries") or []
        else:
            name = cell.removeprefix("peer-")
            items = (r.get("received") or []) + [m for m in inbox if m.get("from") == name]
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


def _warden_loop():
    """常驻待命循环：每个副本都跑。抢到租约（warden_lease，见 warden_lease.py）就当主，
    跑 _warden_master；丢了租约（被别的副本接走 / 库长时间连不上）就退回待命，继续抢。
    持锁副本死了又没人重启时，租约过期后别的副本在一个 TTL 内接班。"""
    holder = f"pid{os.getpid()}-{uuid.uuid4().hex[:6]}"
    global _current_lease
    lease = _current_lease = warden_lease.Lease(db.connect, holder)
    while True:
        try:
            if lease.try_acquire():
                _log.warning("warden %s 拿到租约 epoch=%s，开始当主", holder, lease.epoch)
                try:
                    _warden_master(lease, holder)
                except Exception as exc:
                    _log.warning("warden 主循环异常退出：%s", exc)
                lease.release()
                _log.warning("warden %s 退位，回到待命", holder)
        except Exception as exc:
            _log.warning("warden 抢租约出错：%s", exc)
        time.sleep(max(1.0, lease.ttl / 3))


def _warden_master(lease, holder):
    """当主期间的协调器主体。节奏是三档自适应 pace
    （pace.py：busy 250ms / parked 10s / idle 1h，可配，状态见 GET /hub/pace）。
    每个 tick：观察条件 → 定档；重活按 PACE_SWEEP_MIN_S 节流：
    把 15 分钟无心跳的 running 子对话标 stalled、接手到期的 routine
    （游标只在简报成功后推进）。每 60 秒：刷新 cell 活动时间，停掉闲置的 cell。
    idle 睡眠被最近的 routine 到期 / cell 休眠判定封顶，并可被任一副本的 wake() 打断。
    每次动手前先看租约还在不在，不在就立刻返回（退位）。"""
    coord = pace.Coordinator(holder=holder)
    next_cells = 0.0
    tier = "busy"
    while True:
        if not lease.held():
            return
        deadline = None
        try:
            with db.connect() as c:
                conds = coord.observe(c, lg_client.interrupted)
                if coord.should_sweep():
                    stalled = c.execute(
                        "update subconversations set status='stalled', "
                        "result_summary=coalesce(result_summary, "
                        "'协调器判定：超过 15 分钟无心跳，执行端可能已消失。') "
                        "where status='running' and tick_at is not null "
                        "and tick_at < now() - interval '15 minutes' "
                        "returning id, parent_thread_id, agent_name, task, "
                        "result_summary").fetchall()
                    for s in stalled:
                        tasks.mirror(c, s[0])
                    c.commit()   # 送达线程要能看到 stalled 状态
                    for sid, ptid, ag, tk, rs in stalled:  # 失败也要回报到派发它的对话
                        threading.Thread(target=subagents.deliver, daemon=True, args=(
                            sid, ptid, ag or "", tk, "failed", rs, None)).start()
                    due = [r[0] for r in c.execute(
                        "select name from routines where enabled and next_due <= now()"
                    ).fetchall()]
                    for nm in due:
                        threading.Thread(target=routines.run, args=(nm,),
                                          daemon=True).start()
                # idle 睡眠的封顶：最近的 routine 到期、最近的 cell 休眠判定
                caps = []
                r = c.execute("select min(extract(epoch from next_due - now())) "
                              "from routines where enabled").fetchone()
                if r and r[0] is not None:
                    caps.append(float(r[0]))
                r = c.execute("select min(extract(epoch from coalesce(last_activity_at, now()) "
                              "- now())) from cell_activity where state='running'").fetchone()
                if r and r[0] is not None:
                    caps.append(float(r[0]) + cells.idle_minutes() * 60 + 1)
                deadline = min(caps) if caps else None
                tier = coord.update(c, conds)
        except Exception:
            pass
        if not lease.held():
            return
        if time.monotonic() >= next_cells:
            next_cells = time.monotonic() + 60
            try:
                cell_sleep_round()
            except Exception as exc:
                _log.warning("cell 休眠检查失败：%s", exc)
        coord.wait(tier, deadline)


_current_lease = None


def start() -> None:
    """由服务启动时调一次（server.py 的 lifespan）。import 本模块不会起线程、不会抢租约。"""
    threading.Thread(target=_warden_loop, daemon=True, name="warden").start()


def stop() -> None:
    """服务正常退出时主动交出租约，别的副本不用等它过期。"""
    if _current_lease:
        _current_lease.release()
