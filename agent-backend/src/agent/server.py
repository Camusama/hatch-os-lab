"""编排服务进程的入口：只有这里会启动后台线程和装配主 agent。

langgraph.json 指向两样东西：http.app = app，graphs.agent = graph。
别的模块（含 graph.py）import 都没有副作用，脚本和测试可以放心用。
"""
import contextlib

from agent.auth import AuthMiddleware
from agent.graph import build_graph, start_warden, stop_warden
from agent.hub import build_app


@contextlib.asynccontextmanager
async def lifespan(_app):
    start_warden()
    try:
        yield
    finally:
        stop_warden()


app = build_app(lifespan)
app.add_middleware(AuthMiddleware)
graph = build_graph()
