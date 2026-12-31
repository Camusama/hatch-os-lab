"""编排服务进程的入口：只有这里会启动后台线程和装配主 agent。

langgraph.json 指向两样东西：http.app = app，graphs.agent = graph。
别的模块（含 graph.py）import 都没有副作用，脚本和测试可以放心用。
"""
import asyncio
import contextlib
import os

from agent.api.auth import AuthMiddleware
from agent.api.hub import build_app
from agent.background import warden
from agent.common import schema
from agent.graph import build_graph
from agent.nodes import loop_callbacks
from agent.policy.card_decisions import DecideOnce
from agent.threads import message_queue


@contextlib.asynccontextmanager
async def lifespan(_app):
    if os.environ.get("DATABASE_URL"):
        await asyncio.to_thread(schema.check)   # 库的结构落后就不启动，不边跑边补
    warden.start()
    try:
        yield
    finally:
        warden.stop()


app = build_app(lifespan)
app.add_middleware(message_queue.SendWhenFree)
app.add_middleware(DecideOnce)
app.add_middleware(AuthMiddleware)   # 后加的在外层：先鉴权，再轮到上面那两道
loop_callbacks.AFTER_RUN.append(message_queue.after_run)   # 前一轮结束，轮到排着的消息
graph = build_graph()
