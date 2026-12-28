"""短查询用的 PG 连接。

Supabase 的会话模式连接池（:5432）客户端名额很少，派单后主、子对话并发跑，
每个工具调用都要开一次短连接，名额一满就报 EMAXCONNSESSION，结果会送不回主对话
（2026-12-27 实测）。所以短查询走同一主机的事务模式（:6543），
会话模式只留给必须长驻的连接：checkpointer 与 pace 的 LISTEN。
事务模式下不能用会话级的东西：预备语句、pg_advisory_lock、LISTEN；
pg_advisory_xact_lock 与 NOTIFY 可以。
"""
import os
import random
import time


def short_url() -> str:
    url = os.environ["DATABASE_URL"]
    if ".pooler.supabase.com:5432" in url and os.environ.get("DATABASE_TXN_POOL", "on") != "off":
        return url.replace(".pooler.supabase.com:5432", ".pooler.supabase.com:6543")
    return url


def connect(autocommit: bool = False, timeout: int = 10, tries: int = 4):
    """连不上（名额满、网络抖动）就退避重试；此时还没执行任何语句，重试是安全的。"""
    import psycopg
    for i in range(tries):
        try:
            return psycopg.connect(short_url(), connect_timeout=timeout,
                                   autocommit=autocommit, prepare_threshold=None)
        except psycopg.OperationalError:
            if i == tries - 1:
                raise
            time.sleep(0.3 * 2 ** i + random.random() * 0.3)
