"""自定义 checkpointer：本地 SQLite / 云端托管 Postgres 双模式。

langgraph.json 的 checkpointer.path 指向 generate_checkpointer，
Agent Server 启动时调用这个异步上下文管理器，拿到的 saver 用整个
服务生命周期。

- 设了环境变量 DATABASE_URL：用 AsyncPostgresSaver 连托管 Postgres
  （Supabase）。这时编排层进程本身无状态——thread 的每一步状态都写进
  云端 PG，任意副本（本机 4 副本 / 云上 N 个 pod）都能按 thread_id
  把任何一条线读出来续跑，杀掉哪个进程都不丢对话。
- 没设：回落到 langgraph-checkpoint-sqlite 的 AsyncSqliteSaver，
  状态写进 data/checkpoints.db（单机本地模式，M7 之前的形态）。

注意（官方明示）：自定义 checkpointer 仍是 alpha 特性；
两个实现接口同为 BaseCheckpointSaver，切换只动这个文件。
"""
import asyncio
import contextlib
import os
import time
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

DB_PATH = Path(__file__).resolve().parents[3] / "data" / "checkpoints.db"


IDLE_CHECK_S = 5       # 闲置超过这么久的连接，用之前先问一声还通不通
CHECK_TIMEOUT_S = 5    # 断过网的连接可能一直不回话，到点就当它死了


async def _mark_used(conn):
    conn.last_used = time.monotonic()


async def _check_alive(conn):
    """连接池借出前调用：抛错就换一条新连接。刚用过的不问，免得每次读写都多一个来回。"""
    if time.monotonic() - getattr(conn, "last_used", 0.0) < IDLE_CHECK_S:
        return
    async with asyncio.timeout(CHECK_TIMEOUT_S):
        await conn.execute("select 1")


@contextlib.asynccontextmanager
async def postgres_saver(url: str):
    """用连接池而不是一条固定连接：断网、睡眠、数据库重启之后，坏连接会自动换掉，不用重启服务。
    每个副本最多 2 条——托管库按会话给的名额一共只有十几个。"""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    pool = AsyncConnectionPool(url, min_size=1, max_size=2, open=False, timeout=20,
                               check=_check_alive, configure=_mark_used, reset=_mark_used,
                               kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row,
                                       "connect_timeout": 10})
    async with pool:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield saver


@contextlib.asynccontextmanager
async def generate_checkpointer():
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        async with postgres_saver(url) as saver:
            yield saver
        return
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(DB_PATH)) as saver:
        await saver.setup()
        yield saver
