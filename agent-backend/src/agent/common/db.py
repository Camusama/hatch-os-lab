"""短查询用的 PG 连接。

Supabase 的会话模式连接池（:5432）客户端名额很少，派单后主、子对话并发跑，
每个工具调用都要开一次短连接，名额一满就报 EMAXCONNSESSION，结果会送不回主对话
（2026-12-27 实测）。所以短查询走同一主机的事务模式（:6543），
会话模式只留给必须长驻的连接：checkpointer 与 pace 的 LISTEN。
事务模式下不能用会话级的东西：预备语句、pg_advisory_lock、LISTEN；
pg_advisory_xact_lock 与 NOTIFY 可以。

归属隔离也在这一层：鉴权中间件把登录者的 UID 放进 current_uid，此后同一请求里的
每条语句都以 app_user 角色 + auth.uid()=UID 执行，由 RLS 过滤（见 db/migrations/0004_owner_rls.sql），
业务查询不用、也不许自己写归属条件。后台进程没有 UID，按原连接角色执行，
新行的 owner_uid 由列默认值填成主人。
"""
import contextvars
import json
import os
import random
import time

import psycopg
from psycopg.pq import TransactionStatus

current_uid: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_uid", default=None)
_SCOPE = "select set_config('role', %s, true), set_config('request.jwt.claims', %s, true)"


class _ScopedCursor(psycopg.Cursor):
    """有 UID 时先切角色再执行。每条语句都重设，不记「已设过」：
    回滚到 savepoint 会把设置一起撤掉，记状态就可能漏成高权限执行。"""

    def execute(self, query, params=None, **kw):
        uid = current_uid.get()
        if uid is None:
            return super().execute(query, params, **kw)
        conn = self.connection

        def run():
            psycopg.Cursor(conn).execute(_SCOPE, ("app_user", json.dumps({"sub": uid})))
            return super(_ScopedCursor, self).execute(query, params, **kw)

        if conn.autocommit and conn.info.transaction_status == TransactionStatus.IDLE:
            with conn.transaction():
                return run()
        return run()

    def executemany(self, *a, **kw):
        if current_uid.get() is not None:
            raise NotImplementedError("请求内请用 execute：executemany 没有接归属隔离")
        return super().executemany(*a, **kw)


def short_url() -> str:
    url = os.environ["DATABASE_URL"]
    if ".pooler.supabase.com:5432" in url and os.environ.get("DATABASE_TXN_POOL", "on") != "off":
        return url.replace(".pooler.supabase.com:5432", ".pooler.supabase.com:6543")
    return url


# 事务级咨询锁的种类：同一种类 + 同一个 key 才互斥。编号不能重复，也不能改（几个副本要认同一个号）
LOCK_SPAWN = 1         # 同一父对话的派发登记
LOCK_TEAMMATE = 2      # 同名队友的常驻对话
LOCK_WAKE_PARENT = 3   # 唤醒同一父对话
LOCK_LEVEL = 4         # 改同一条对话的审批等级
LOCK_QUEUE = 5         # 同一条对话排着的消息


def lock_until_commit(c, kind: int, key: str) -> None:
    c.execute("select pg_advisory_xact_lock(%s::int, hashtext(%s))", (kind, key))


def connect(autocommit: bool = False, timeout: int = 10, tries: int = 4):
    """连不上（名额满、网络抖动）就退避重试；此时还没执行任何语句，重试是安全的。"""
    for i in range(tries):
        try:
            return psycopg.connect(short_url(), connect_timeout=timeout,
                                   autocommit=autocommit, prepare_threshold=None,
                                   cursor_factory=_ScopedCursor)
        except psycopg.OperationalError:
            if i == tries - 1:
                raise
            time.sleep(0.3 * 2 ** i + random.random() * 0.3)
