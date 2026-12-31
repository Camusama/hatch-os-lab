"""三档自适应 pace：协调器（warden.py）的运行节奏。

对照 OpenMausBot 的原值 {busy: 250, parked: 10000, idle: 3600000}（毫秒，见
docs/openmausbot-audit.md 附录）。原来我们是 20 秒定步；现在按条件在三档间切：

  busy    有 running 的子对话在干活，或 BUSY_LINGER 秒内刚有活动（run 开始 / 派发 / 手动触发 routine）
  parked  没有在干活的子对话，但有线程停着等批准或等答复（24 小时内的，更老的算遗弃）
  idle    以上都没有

间隔（毫秒，环境变量可调）：PACE_BUSY_MS=250  PACE_PARKED_MS=10000  PACE_IDLE_MS=3600000；
BUSY_LINGER：PACE_BUSY_LINGER_S=30；重活（卡死扫描 / routine 接手）最小间隔 PACE_SWEEP_MIN_S=2。

idle 的 1 小时不能延误新活动，靠两层保证：
  1. 唤醒：任何副本上有新事件（run 开始 / 派发子对话 / 触发 routine / 叫停）调 wake()，
     走 PG NOTIFY pace_wake；协调器所在副本一直 LISTEN 这个频道，等待被它打断，立刻回 busy。
  2. 睡眠上限：idle 睡眠 = min(idle 间隔, 距最近 routine 到期, 距最近 cell 休眠判定)，
     所以到点的 routine 与 cell 休眠不会被 1 小时吞掉。

状态（当前档、切换时间与原因、各档间隔、条件快照、最近唤醒）写进 PG 表 pace_state 单行，
任何副本经 GET /hub/pace 都能读到，不是黑盒。只在切档、被唤醒、或距上次写入超过
PACE_STATE_WRITE_S 秒时写，不是每个 tick 都写。
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import os
import threading
import time

import psycopg

from agent.clients import lg_client
from agent.common import db, loop_events
from agent.common.env import env_float

_log = logging.getLogger(__name__)
CHANNEL = "pace_wake"
APPROVAL_CACHE_S = 5   # 是否停在审批卡上要问编排服务，这么久才重问一次
HISTORY_MAX = 12       # pace_state 里只留最近几次切档


def intervals_ms() -> dict:
    return {"busy": env_float("PACE_BUSY_MS", 250), "parked": env_float("PACE_PARKED_MS", 10_000),
            "idle": env_float("PACE_IDLE_MS", 3_600_000)}


def busy_linger_s() -> float:
    return env_float("PACE_BUSY_LINGER_S", 30)


def sweep_min_s() -> float:
    return env_float("PACE_SWEEP_MIN_S", 2)


# ------------------------------------------------------------------ 唤醒（任何副本调用）
_notify_conn = None
_notify_lock = threading.Lock()


def _send_notify(payload: str) -> None:
    global _notify_conn
    if not os.environ.get("DATABASE_URL"):
        return
    with _notify_lock:
        try:
            if _notify_conn is None or _notify_conn.closed:
                _notify_conn = db.connect(autocommit=True, timeout=5, tries=1)
            _notify_conn.execute("select pg_notify(%s, %s)", (CHANNEL, payload))
        except Exception as exc:
            _log.warning("没叫醒协调器（%s），它到点会自己醒：%s", payload, exc)
            broken, _notify_conn = _notify_conn, None
            if broken is not None:
                with contextlib.suppress(Exception):   # 本来就坏了，关不掉也无所谓
                    broken.close()


def wake(reason: str) -> None:
    """有新活动：叫醒协调器回 busy。不阻塞调用方、永不抛。"""
    try:
        threading.Thread(target=_send_notify, args=(reason[:120],), daemon=True).start()
    except Exception as exc:   # 线程起不来（进程正在退出）
        _log.warning("没叫醒协调器（%s）：%s", reason, exc)


# ------------------------------------------------------------------ 协调器侧
def decide(running_active: int, waiting: int, since_activity_s: float,
           last_wake_reason: str | None) -> tuple[str, str]:
    """纯函数：条件 → (档位, 原因)。"""
    if running_active > 0:
        return "busy", f"有 {running_active} 个子对话在运行"
    if since_activity_s < busy_linger_s():
        return "busy", (f"刚有活动（{last_wake_reason or '?'}，{since_activity_s:.0f}s 前，"
                        f"余温 {busy_linger_s():.0f}s）")
    if waiting > 0:
        return "parked", f"有 {waiting} 个线程停着等批准或答复"
    return "idle", f"无运行/挂起的子对话，已 {since_activity_s:.0f}s 无活动"


def read_state() -> dict:
    """给 GET /hub/pace：协调器最近写下的状态。只读。"""
    with db.connect(autocommit=True) as c:
        r = c.execute(
            "select tier, extract(epoch from since)::float8, reason, intervals_ms, conditions, "
            "last_wake_reason, extract(epoch from last_wake_at)::float8, wakes, switches, ticks, "
            "extract(epoch from last_tick_at)::float8, history, holder, "
            "extract(epoch from updated_at)::float8, extract(epoch from now())::float8 "
            "from pace_state where id=1").fetchone()
    if not r:
        return {"tier": None, "note": "协调器尚未写入状态（无副本当选或刚启动）",
                "intervals_ms": intervals_ms()}
    return {"tier": r[0], "since": r[1], "reason": r[2], "intervals_ms": r[3],
            "conditions": r[4], "last_wake_reason": r[5], "last_wake_at": r[6],
            "wakes": r[7], "switches": r[8], "ticks": r[9], "last_tick_at": r[10],
            "history": r[11], "coordinator": r[12], "state_updated_at": r[13],
            "now": r[14], "busy_linger_s": busy_linger_s(),
            "sweep_min_s": sweep_min_s(),
            "rules": {"busy": "有 running 的子对话在干活，或刚有活动（余温内）",
                      "parked": "无在干活的子对话，但有线程停着等批准或等答复（24 小时内）",
                      "idle": "无运行/挂起的子对话且活动余温已过；新事件经 NOTIFY 唤醒回 busy"}}


class Coordinator:
    """协调器所在副本里的 pace 状态机（单例，warden 线程独占使用）。"""

    def __init__(self, holder: str):
        self.holder = holder
        self.tier = None
        self.since = time.time()
        self.last_activity = time.time()          # 启动算一次活动
        self.last_wake_reason = "startup"
        self.last_wake_at = time.time()
        self.wakes = 0
        self.switches = 0
        self.ticks = 0
        self.history: list[dict] = []
        self._written = 0.0
        self._listener = None
        self._child_paused: dict[str, tuple[float, bool]] = {}        # 子对话线程 → (查的时刻, 停在审批卡上没有)
        self._paused_threads: tuple[float, int] | None = None        # (查的时刻, 停在审批卡上的线程数)
        self._last_sweep = 0.0

    # -- PG 连接
    def _listen_conn(self):
        if self._listener is None or self._listener.closed:
            self._listener = psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10,
                                             autocommit=True)
            self._listener.execute(f"listen {CHANNEL}")
        return self._listener

    def _write_state(self, c, tier, reason, conditions, force=False):
        now = time.time()
        if not force and now - self._written < env_float("PACE_STATE_WRITE_S", 15):
            return
        self._written = now
        c.execute(
            "insert into pace_state (id, tier, since, reason, intervals_ms, conditions, "
            "last_wake_reason, last_wake_at, wakes, switches, ticks, last_tick_at, history, "
            "holder, updated_at) values (1,%s,to_timestamp(%s),%s,%s::jsonb,%s::jsonb,%s,"
            "to_timestamp(%s),%s,%s,%s,now(),%s::jsonb,%s,now()) "
            "on conflict (id) do update set tier=excluded.tier, since=excluded.since, "
            "reason=excluded.reason, intervals_ms=excluded.intervals_ms, "
            "conditions=excluded.conditions, last_wake_reason=excluded.last_wake_reason, "
            "last_wake_at=excluded.last_wake_at, wakes=excluded.wakes, "
            "switches=excluded.switches, ticks=excluded.ticks, last_tick_at=now(), "
            "history=excluded.history, holder=excluded.holder, updated_at=now()",
            (tier, self.since, reason, json.dumps(intervals_ms()),
             json.dumps(conditions, ensure_ascii=False, default=str),
             self.last_wake_reason, self.last_wake_at, self.wakes, self.switches,
             self.ticks, json.dumps(self.history[-HISTORY_MAX:], ensure_ascii=False), self.holder))

    # -- 一个 tick 的观察
    def _count_paused_threads(self) -> int:
        """挂起等主人的线程数：编排服务里 status=interrupted 且最近 PACE_PARKED_MAX_AGE_H（默认 24）
        小时内有动静的线程。更老的算被遗弃的审批，不让协调器永远停在 parked。查不到就沿用上次的数。"""
        now = time.time()
        last = self._paused_threads
        if last and now - last[0] < APPROVAL_CACHE_S:
            return last[1]
        try:
            rows = lg_client.post("/threads/search", {"status": "interrupted", "limit": 50}, timeout=5)
            cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=env_float("PACE_PARKED_MAX_AGE_H", 24))
            updated = {}
            for r in rows:
                updated.setdefault(r["thread_id"], r["updated_at"])
            count = sum(dt.datetime.fromisoformat(at) >= cutoff for at in updated.values())
        except Exception as exc:
            _log.debug("停在审批卡上的线程暂时查不到：%s", exc)
            count = last[1] if last else 0
        self._paused_threads = (now, count)
        return count

    def _is_paused(self, child: str | None, is_interrupted) -> bool:
        now = time.time()
        hit = self._child_paused.get(child)
        if hit is None or now - hit[0] > APPROVAL_CACHE_S:
            hit = (now, bool(child and is_interrupted(child)))
            self._child_paused[child] = hit
        return hit[1]

    def observe(self, c, is_interrupted) -> dict:
        """定档要看的条件。is_interrupted(thread_id)：这条线程是不是停在审批卡上。"""
        children = [r[0] for r in c.execute("select child_thread_id from subconversations "
                                            "where status='running'").fetchall()]
        now = time.time()
        active = sum(not self._is_paused(child, is_interrupted) for child in children)
        waiting = self._count_paused_threads()
        for gone in self._child_paused.keys() - set(children):
            del self._child_paused[gone]
        return {"running_subconversations": len(children), "running_active": active,
                "waiting_on_owner": waiting,
                "since_activity_s": round(now - self.last_activity, 1)}

    def should_sweep(self) -> bool:
        """卡死扫描 / routine 接手这类重活的节流（busy 档 250ms 不等于每 250ms 都扫）。"""
        now = time.monotonic()
        if now - self._last_sweep >= sweep_min_s():
            self._last_sweep = now
            return True
        return False

    def update(self, c, conds: dict) -> str:
        tier, reason = decide(conds["running_active"], conds["waiting_on_owner"],
                              conds["since_activity_s"], self.last_wake_reason)
        self.ticks += 1
        switched = tier != self.tier
        if switched:
            prev = self.tier
            self.tier, self.since = tier, time.time()
            self.switches += 1
            self.history.append({"at": round(self.since, 1), "from": prev, "to": tier,
                                 "reason": reason})
            # pace_state 只留最近几次切换；事件日志里长期留底，Debug 视图按时间对回某一轮
            loop_events.emit("pace_switch", None, **{"from": prev, "to": tier},
                             reason=reason, conditions=conds)
        try:
            self._write_state(c, tier, reason, conds, force=switched)
        except Exception as exc:   # 状态只给界面看，写不进不影响干活
            _log.warning("pace 状态没写进库：%s", exc)
        return tier

    def wait(self, tier: str, deadline_s: float | None) -> None:
        """按档睡；idle 睡眠被「最近到期事件」封顶；被 NOTIFY 打断就记为唤醒。"""
        sec = intervals_ms()[tier] / 1000.0
        if tier == "idle" and deadline_s is not None:
            sec = min(sec, max(deadline_s, 1.0))
        try:
            lc = self._listen_conn()
            for n in lc.notifies(timeout=sec, stop_after=1):
                self.last_activity = time.time()
                self.last_wake_reason = n.payload or "wake"
                self.last_wake_at = self.last_activity
                self.wakes += 1
                return
        except Exception as exc:
            _log.warning("唤醒频道断了，先按时间睡，下一轮重连：%s", exc)
            self._listener = None
            time.sleep(min(sec, 2.0))   # LISTEN 断了：退化为定时睡，下一轮重连
