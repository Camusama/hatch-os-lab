"""自定义 checkpointer：SQLite 落盘（对照官方 custom checkpointer 指南）。

langgraph.json 的 checkpointer.path 指向 generate_checkpointer，
Agent Server 启动时调用这个异步上下文管理器，拿到的 saver 用整个
服务生命周期。默认的 inmem 实现重启即丢，这里换成
langgraph-checkpoint-sqlite 的 AsyncSqliteSaver：
thread 的每一步状态都写进 data/checkpoints.db，服务重启后可续。

注意（官方明示）：自定义 checkpointer 仍是 alpha 特性；
SQLite 适合本地开发与单机部署，多实例生产应换 Postgres 实现，
接口同为 BaseCheckpointSaver，换起来只动这个文件。
"""
import contextlib
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "checkpoints.db"


@contextlib.asynccontextmanager
async def generate_checkpointer():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(DB_PATH)) as saver:
        await saver.setup()
        yield saver
