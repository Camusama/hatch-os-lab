"""warden 的租约锁：替代原先的「抢一次 PG advisory lock，抢不到线程就退出」。

旧做法的缺口：持锁副本进程死了锁会释放，但其他副本的 warden 线程早在启动时因
抢不到锁而退出，没有人再去抢——持锁副本死了又没人重启，协调器就空了。

现在：每个副本的 warden 线程是常驻的「待命→当主→丢租约→待命」循环。
租约是 warden_lease 表里的一行：holder、epoch（每次易主 +1，隔离旧主）、expires_at。
- 抢：行不存在、或已过期、或本来就是自己，才能写入；易主时 epoch+1。
- 续：持有者每 TTL/3 由独立心跳线程续一次（warden 主循环在 idle 档会睡很久，不能靠它续）。
  续不上（行被别人拿走 / 库连不上超过 TTL）就把 lost 置位，主循环在下一次动手前看到并退位。
- 持锁副本死了：租约不再被续，TTL 过后其他副本的待命循环就能抢到，不需要人重启。
- 不会双主：同一时刻只有一行、写入带条件；时间一律用 PG 的 now()，不比较各副本本地时钟。
  已知边界：旧主若被整体冻结超过 TTL 再醒来，在它下一次「动手前检查」之前不会做任何事；
  检查与动手之间仍有毫秒级窗口，所以 warden 的动作（标 stalled、到期 routine 推进游标）
  本来就写成幂等/条件更新。
"""
from __future__ import annotations

import logging
import os
import threading
import time

_log = logging.getLogger(__name__)

TTL_S = float(os.environ.get("WARDEN_LEASE_TTL_S", "15"))
NAME = "warden"

DDL = """
create table if not exists warden_lease (
  name text primary key,
  holder text not null,
  epoch bigint not null default 1,
  expires_at timestamptz not null,
  acquired_at timestamptz not null default now(),
  renewed_at timestamptz not null default now()
);
alter table warden_lease enable row level security;
"""


class Lease:
    def __init__(self, connect, holder: str, ttl_s: float | None = None):
        self._connect = connect          # 无参，返回一个 psycopg 连接（用作 with）
        self.holder = holder
        self.ttl = ttl_s or TTL_S
        self.epoch: int | None = None
        self._lost = threading.Event()
        self._stop = threading.Event()
        self._hb: threading.Thread | None = None

    def ensure_table(self) -> None:
        with self._connect() as c:
            c.execute(DDL)

    def try_acquire(self) -> bool:
        """抢租约。成功返回 True 并起心跳线程。"""
        with self._connect() as c:
            row = c.execute(
                "insert into warden_lease (name, holder, epoch, expires_at) "
                "values (%s, %s, 1, now() + make_interval(secs => %s)) "
                "on conflict (name) do update set "
                "  holder = excluded.holder, "
                "  epoch = case when warden_lease.holder = excluded.holder "
                "               then warden_lease.epoch else warden_lease.epoch + 1 end, "
                "  expires_at = excluded.expires_at, "
                "  acquired_at = case when warden_lease.holder = excluded.holder "
                "                     then warden_lease.acquired_at else now() end, "
                "  renewed_at = now() "
                "where warden_lease.holder = excluded.holder "
                "   or warden_lease.expires_at < now() "
                "returning epoch", (NAME, self.holder, self.ttl)).fetchone()
        if not row:
            return False
        self.epoch = row[0]
        self._lost.clear()
        self._stop.clear()
        self._hb = threading.Thread(target=self._heartbeat, daemon=True,
                                    name="warden-lease-hb")
        self._hb.start()
        return True

    def _renew_once(self) -> bool:
        with self._connect() as c:
            row = c.execute(
                "update warden_lease set expires_at = now() + make_interval(secs => %s), "
                "renewed_at = now() where name=%s and holder=%s and epoch=%s returning 1",
                (self.ttl, NAME, self.holder, self.epoch)).fetchone()
        return bool(row)

    def _heartbeat(self) -> None:
        last_ok = time.monotonic()
        while not self._stop.wait(self.ttl / 3):
            try:
                if self._renew_once():
                    last_ok = time.monotonic()
                    continue
                _log.warning("warden 租约被别的副本拿走，退位（epoch %s）", self.epoch)
                self._lost.set()
                return
            except Exception as exc:     # 库暂时连不上：撑到 TTL 为止，再久就自己退位
                if time.monotonic() - last_ok > self.ttl:
                    _log.warning("warden 租约续不上超过 %gs，自行退位：%s", self.ttl, exc)
                    self._lost.set()
                    return

    def held(self) -> bool:
        return not self._lost.is_set()

    def release(self) -> None:
        """主动让位（正常退出时）：把到期时间拨到过去，别人立刻能接。"""
        self._stop.set()
        try:
            with self._connect() as c:
                c.execute("update warden_lease set expires_at = now() - interval '1 second' "
                          "where name=%s and holder=%s and epoch=%s",
                          (NAME, self.holder, self.epoch))
        except Exception:
            pass
