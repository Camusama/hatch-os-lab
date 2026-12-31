#!/usr/bin/env python3
"""停止：取消得到确认才算停、停下后线程能接着聊。真的图和检查点，编排服务用替身，不连库。
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/stopping_tests.py
"""
import asyncio
import io
import os
import pathlib
import sys
import threading
import time
import urllib.error
import uuid

os.environ.pop("DATABASE_URL", None)
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull
sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(pathlib.Path(__file__).resolve().parents[1] / "src")]
from langchain_core.tools import tool  # noqa: E402
from langgraph.types import interrupt  # noqa: E402

import lg_fake  # noqa: E402
from integrations import lg_client
from agent.compute import live
from agent.nodes import engines, loop_callbacks
from agent.threads import conversations, stopping  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


bumps = []
conversations.bump_rev = bumps.append
conversations.exists = lambda tid: tid.startswith("t")
RUN = str(uuid.uuid4())
STOPPED = {"__error__": {"error": "UserInterrupt", "message": "interrupt requested"}}
answer = [STOPPED]     # 编排服务怎么答这次取消
cancels = []


def http_error(code):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b"{}"))


def fake_cancel(real):
    def request(method, path, obj=None, timeout=30):
        if "/cancel" not in path:
            return real(method, path, obj, timeout)
        cancels.append(path)
        if isinstance(answer[0], Exception):
            raise answer[0]
        return answer[0]
    return request


@tool
def risky(x: str) -> str:
    """要批准的工具。"""
    interrupt({"type": "approval_request", "hash": "h"})
    return "ok"


def reply(messages):
    last = messages[-1]
    return [("risky", {"x": "1"})] if last.type == "human" and "跑" in last.content else "好的"


def dangling(server, tid):
    """停在工具调用半路的线程：替身里用一张没人点的卡来造。"""
    server.request("POST", f"/threads/{tid}/runs", {"input": {"messages": [{"role": "human", "content": "跑一下"}]}})
    until = time.time() + 10
    while time.time() < until and not lg_client.pending_interrupts(lg_client.get(f"/threads/{tid}/state")):
        time.sleep(0.02)


def said(tid):
    return [(m["type"], m["content"]) for m in lg_client.messages(lg_client.get(f"/threads/{tid}/state"))]


for name in ("langgraph", "toolcall"):
    engines.ACTIVE = name
    server = lg_fake.FakeServer(engines.ENGINES[name], reply, [risky])
    lg_client.request = fake_cancel(server.request)
    answer[0] = STOPPED
    bumps.clear()
    dangling(server, "t1")
    check(f"{name}：停之前挂着卡、调用没有结果", len(stopping._calls_without_result(
        lg_client.messages(lg_client.get("/threads/t1/state")))), 1)
    check(f"{name}：后台确认停了才说停了", stopping.stop("t1", RUN), ({"stopped": True}, 200))
    check(f"{name}：取消时等结果，停的是指名的那一轮", cancels[-1], f"/threads/t1/runs/{RUN}/cancel?wait=1&action=interrupt")
    check(f"{name}：没有结果的调用补上说明，卡作废，通知别的页面",
          (said("t1")[-1], lg_client.pending_interrupts(lg_client.get("/threads/t1/state")), bumps),
          (("tool", stopping.STOPPED_NOTE), [], ["t1"]))
    server.request("POST", "/threads/t1/runs", {"input": {"messages": [{"role": "human", "content": "还在吗"}]}})
    time.sleep(0.5)
    check(f"{name}：停下后能接着聊", (server.runs["t1"][-1]["status"], said("t1")[-1]), ("success", ("ai", "好的")))
    n = len(server.posted)
    check(f"{name}：没有要补的就不写", (stopping.stop("t1", RUN)[0], len(server.posted)), ({"stopped": True}, n))

    dangling(server, "t2")
    before = said("t2")
    for label, reply_, want in (("已经自己结束（404）", http_error(404), ({"stopped": False}, 200)),
                                ("取消时刚好办完", {"messages": []}, ({"stopped": False}, 200)),
                                ("编排服务出错", http_error(500), ({"error": "后台没有确认停下"}, 502)),
                                ("等不到确认", TimeoutError(), ({"error": "后台没有确认停下"}, 502))):
        answer[0] = reply_
        check(f"{name}：{label}：照实说，不动对话", (stopping.stop("t2", RUN), said("t2")), (want, before))

n = len(cancels)
check("不是界面上的对话 → 404，没写明哪一轮 → 400，都不去取消",
      (stopping.stop("x", RUN)[1], stopping.stop("t1", "")[1], stopping.stop("t1", "../../threads/x" + "a" * 21)[1], len(cancels)),
      (404, 400, 400, n))

# ---- 正在机器里跑的命令也一起停
asked = []
real_stop, live.vmops.stop_command = live.vmops.stop_command, lambda env, run_id: asked.append((env, run_id)) or {"stopped": env != "cloud"}
real_where, live.computes.where = live.computes.where, lambda tid, sub_id, env: env
CALLS = [{"id": "c1", "name": "sandbox_exec", "args": {"command": "x"}}, {"id": "c2", "name": "run_skill", "args": {"env": "cloud"}},
         {"id": "c3", "name": "write_file", "args": {}}]
check("只停在机器里跑命令的那几次，返回确实停下的", (live.stop_all("t1", CALLS), sorted(asked)),
      ({"c1"}, sorted([("main", live.run_id("t1", "c1")), ("cloud", live.run_id("t1", "c2"))])))
check("编号每条对话、每次调用各不相同，机器里认得", (live.run_id("t1", "c1") != live.run_id("t2", "c1"), live.run_id("t1", "c1").isalnum()), (True, True))
live.vmops.stop_command = lambda env, run_id: {"error": "连不上"}
check("没停成：不说停下了", live.stop_all("t1", CALLS), set())
live.vmops.stop_command, live.computes.where = real_stop, real_where
sent = []
real_post, lg_client.post = lg_client.post, lambda path, body, **k: sent.append([m["content"] for m in body["values"]["messages"]])
stopping.close_unanswered("t1", {"values": {"messages": [{"type": "ai", "tool_calls": CALLS[:2]}]}}, stopping.STOPPED_NOTE, {"c1"})
check("命令确实停下的，和不确定的，说法不同", sent, [[stopping.COMMAND_STOPPED_NOTE, stopping.STOPPED_NOTE]])
lg_client.post = real_post


def broken(*a, **k):
    raise OSError("写不进")


stopping.time = type("T", (), {"sleep": staticmethod(lambda s: None)})
stopping.close_unanswered = broken
answer[0] = STOPPED
check("停了但没收拾成：仍然如实说停了，机器里的命令不敢说", stopping.stop("t1", RUN), ({"stopped": True, "command_unsure": True}, 200))

# ---- 一轮结束，不管怎么结束，都通知别的页面；连库不占事件循环
where = []
conversations.bump_rev = lambda tid: where.append((tid, threading.current_thread() is threading.main_thread()))
h, kinds = loop_callbacks.LoopEventHandler("x"), []
loop_callbacks.loop_events.emit = lambda kind, tid, **p: kinds.append(p.get("outcome"))


async def ends():
    for end in (lambda r: h.on_chain_end({}, run_id=r), lambda r: h.on_chain_error(asyncio.CancelledError("停"), run_id=r),
                lambda r: h.on_chain_error(ValueError("坏"), run_id=r)):
        h._root["r"] = "t9"
        end("r")
    h.on_chain_end({}, run_id="子步骤")
    await asyncio.sleep(0.3)


asyncio.run(ends())
check("没配库就不去连", where, [])
os.environ["DATABASE_URL"] = "x"
asyncio.run(ends())
check("办完、被叫停、出错各通知一次，子步骤不通知，不在事件循环里连库", where, [("t9", False)] * 3)
check("被叫停记成 cancelled，不算失败", kinds[:3], ["succeeded", "cancelled", "failed"])

print("失败", BAD, flush=True)
os._exit(bool(BAD))
