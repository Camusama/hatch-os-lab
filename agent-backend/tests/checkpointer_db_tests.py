#!/usr/bin/env python3
"""数据库连接断了之后，对话还读得出来、写得进去，不用重启服务。由 tests/run_db.sh 调用，只许对一次性库跑。"""
import asyncio
import os
import pathlib
import sys

import psycopg
from langgraph.checkpoint.base import empty_checkpoint

DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN, "只许对着本地一次性库跑"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from agent.common import checkpointer  # noqa: E402

CONFIG = {"configurable": {"thread_id": "t", "checkpoint_ns": ""}}
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def cut_connections():
    with psycopg.connect(DSN, autocommit=True) as c:
        return len(c.execute("select pg_terminate_backend(pid) from pg_stat_activity "
                             "where datname = current_database() and pid <> pg_backend_pid()").fetchall())


async def main():
    checkpointer.IDLE_CHECK_S = 0
    async with checkpointer.postgres_saver(DSN) as saver:
        first = empty_checkpoint()
        await saver.aput(CONFIG, first, {}, {})
        check("服务端把连接掐断", cut_connections() > 0)
        check("断线后第一次读就读得到", (await saver.aget_tuple(CONFIG)).checkpoint["id"], first["id"])
        cut_connections()
        second = empty_checkpoint()
        await saver.aput(CONFIG, second, {}, {})
        check("断线后第一次写就写得进", (await saver.aget_tuple(CONFIG)).checkpoint["id"], second["id"])
        got = await asyncio.gather(*(saver.aget_tuple(CONFIG) for _ in range(20)))
        check("同时来 20 个读，两条连接也够用", len(got), 20)

        class Silent:
            async def execute(self, _sql):
                await asyncio.sleep(60)

        checkpointer.CHECK_TIMEOUT_S = 0.05
        try:
            await checkpointer._check_alive(Silent())
            check("一直不回话的连接当作已断", False)
        except TimeoutError:
            check("一直不回话的连接当作已断", True)


asyncio.run(main())
sys.exit(bool(BAD))
