#!/usr/bin/env python3
"""一次要调好几个工具时的先后：先写后读读得到新的，连着的只读仍一起跑，停下等批准再接着跑也不乱。两种引擎都走一遍。
不连 PG / Docker / 模型：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/call_order_tests.py"""
import os
import pathlib
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull)
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.graph import START, MessagesState, StateGraph  # noqa: E402
from langgraph.types import Command, interrupt  # noqa: E402

from agent.nodes import call_order, loop_omb, toolcall_loop  # noqa: E402
from agent.tools import registry, spec  # noqa: E402,F401

BAD, BOX, ASKED = 0, {"v": "旧"}, []


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


@tool
@spec.declare("write")
def put(v: str) -> str:
    """写。v=要批 时停下来等。"""
    if v == "要批":
        v = interrupt("可以吗")
    time.sleep(0.05)
    BOX["v"] = v
    return "写好"


meet = threading.Barrier(2, timeout=5)


@tool
@spec.declare("read")
def get(x: str = "") -> str:
    """读。x=一起 时要两个同时在跑才过得去。"""
    if x == "一起":
        meet.wait()
    return BOX["v"]


class Model(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        ASKED.append(len(messages))
        return super()._generate(messages, *a, **kw)


def calls(*wanted):
    return AIMessage(content="", tool_calls=[{"name": n, "args": a, "id": f"c{i}"} for i, (n, a) in enumerate(wanted)])


def run(kind, first, resume=None, stop_and_say=None):
    BOX["v"] = "旧"
    ASKED.clear()
    model = Model(messages=iter([first, AIMessage(content="好了"), AIMessage(content="又好了")]))
    inner = (loop_omb.build_agent(model, [put, get], "p", summary_llm=None) if kind == "omb" else
             toolcall_loop.ToolCallLoop(model, [put, get], "p").compile("t"))
    outer = StateGraph(MessagesState).add_node("a", inner).add_edge(START, "a").compile(checkpointer=MemorySaver())
    cfg = {"configurable": {"thread_id": "t"}}
    outer.invoke({"messages": [("user", "办")]}, cfg)
    if resume:
        outer.invoke(Command(resume=resume), cfg)
    if stop_and_say:
        outer.invoke({"messages": [("user", stop_and_say)]}, cfg)
    messages = outer.get_state(cfg).values["messages"]
    return [(m.name, m.content) for m in messages if m.type == "tool"], messages


for kind in ("omb", "toolcall"):
    got, messages = run(kind, calls(("put", {"v": "新"}), ("get", {}), ("put", {"v": "更新"}), ("get", {})))
    check(f"{kind}：写、读、写、读按顺序来", got, [("put", "写好"), ("get", "新"), ("put", "写好"), ("get", "更新")])
    check(f"{kind}：中间不多问模型", len(ASKED), 2)
    answered = {m.tool_call_id for m in messages if m.type == "tool"}
    check(f"{kind}：记录里每个调用都有结果", {c["id"] for m in messages if m.type == "ai" for c in m.tool_calls}, answered)
    got, _ = run(kind, calls(("get", {"x": "一起"}), ("get", {"x": "一起"}), ("put", {"v": "新"})))
    check(f"{kind}：连着的只读仍一起跑", got, [("get", "旧"), ("get", "旧"), ("put", "写好")])
    got, _ = run(kind, calls(("put", {"v": "要批"}), ("get", {})), resume="批了")
    check(f"{kind}：停下等批准，批完接着按顺序", got, [("put", "写好"), ("get", "批了")])

held = call_order.hold_back(calls(("put", {"v": "1"}), ("get", {})))
check("用户插了新话，没放行的就不跑了", call_order.next_batch([held, HumanMessage("别弄了")]), None)
check("只有一个调用的不动", call_order.hold_back(calls(("put", {"v": "1"}))).additional_kwargs, {})
check("派好几个任务照旧一起派", len(call_order.hold_back(calls(*[("spawn_subconversation", {})] * 3)).tool_calls), 3)

print("失败", BAD, flush=True)
sys.exit(bool(BAD))
