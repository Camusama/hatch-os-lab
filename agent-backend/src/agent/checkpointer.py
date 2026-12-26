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
import contextlib
import os
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "checkpoints.db"


@contextlib.asynccontextmanager
async def generate_checkpointer():
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        async with AsyncPostgresSaver.from_conn_string(url) as saver:
            await saver.setup()
            yield saver
        return
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(DB_PATH)) as saver:
        await saver.setup()
        yield saver
