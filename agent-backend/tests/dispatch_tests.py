#!/usr/bin/env python3
"""派单模式的离线测试（护栏、批次唤醒条件、送达顺序）。不连 PG / 网络：
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/dispatch_tests.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from langchain_core.tools import StructuredTool, tool  # noqa: E402

from agent.subagents import dispatch as D  # noqa: E402

BAD = 0


def check(name, ok):
    global BAD
    BAD += not ok
    print(("PASS  " if ok else "FAIL  ") + name)


@tool
def sandbox_exec(command: str) -> str:
    """跑命令。"""
    return "ran:" + command


@tool
def list_skills() -> str:
    """列技能。"""
    return "skills"


async def _mcp(x: str):
    return "mcp:" + x, {"raw": x}


mcp = StructuredTool.from_function(coroutine=_mcp, name="mcp_probe", description="d",
                                   response_format="content_and_artifact")
scope = {"tid": "t1"}
blocked = []
D.guard_tools([sandbox_exec, list_skills, mcp], {"mcp_probe"}, lambda: scope["tid"],
              lambda: blocked.append(1))

D.turn_started("t1", "帮我算个数")
outs = [sandbox_exec.invoke({"command": str(i)}) for i in range(D.BUDGET + 1)]
check("预算内照常执行", outs[:D.BUDGET] == [f"ran:{i}" for i in range(D.BUDGET)])
check("超预算不执行并要求派单", "dispatch_required" in outs[-1] and "ran" not in outs[-1] and blocked == [1])
check("只读类工具不受限", list_skills.invoke({}) == "skills")
check("异步 MCP 工具同样受限", "dispatch_required" in asyncio.run(mcp.ainvoke({"x": "a"})))
D.turn_started("t1", "再来")
check("新一轮清零", sandbox_exec.invoke({"command": "x"}) == "ran:x")
check("异步 MCP 工具放行时返回原结果", asyncio.run(mcp.ainvoke({"x": "a"})) == "mcp:a")
D.turn_started("t1", "别派了，就在这里做")
check("用户说别派就不限", all(sandbox_exec.invoke({"command": "x"}) == "ran:x" for _ in range(9)))
D.turn_started("t1", "")
check("审批后续跑沿用豁免", all(sandbox_exec.invoke({"command": "x"}) == "ran:x" for _ in range(9)))
scope["tid"] = ""
check("子对话不受限", all(sandbox_exec.invoke({"command": "x"}) == "ran:x" for _ in range(9)))

ok = ("done", True, False, True)
check("全部结束且已写回 → 唤醒", D.batch_ready([ok, ("failed", True, False, True)]))
check("还有在跑的 → 不唤醒", not D.batch_ready([ok, ("running", False, False, True)]))
check("还有没写回的 → 不唤醒", not D.batch_ready([ok, ("done", False, False, True)]))
check("已唤醒过 → 不再唤醒", not D.batch_ready([("done", True, True, True)]))
check("全被叫停 → 不唤醒", not D.batch_ready([("cancelled", True, False, True)]))
check("都不要唤醒 → 不唤醒", not D.batch_ready([("done", True, False, False)]))
check("唤醒消息带前缀与结果", D.wake_text([("sub-1", "查", "done", "42")]).startswith(D.WAKE_PREFIX))
# ---- 收件箱：未读汇报附在主对话一轮的开头，两个引擎都一样
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from agent.nodes import engines
from agent.subagents import mailbox  # noqa: E402


class Fake(GenericFakeChatModel):
    seen: list = []

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        self.seen.append([m.content for m in messages])
        return super()._generate(messages, *a, **kw)


os.environ["DATABASE_URL"] = "fake"
_real_take = mailbox.take_reports, mailbox.take_questions
mailbox.take_questions = lambda parent: []
for engine in engines.ENGINES.values():
    unread = [("sub-9", "算乘法", "done", "391")]
    mailbox.take_reports = lambda parent: [unread.pop() for _ in unread[:]] if parent == "p" else []
    call = AIMessage(content="", tool_calls=[{"name": "list_skills", "args": {}, "id": "c1", "type": "tool_call"}])
    llm = Fake(messages=iter([call, AIMessage("好"), AIMessage("再答"), AIMessage("子")]), seen=[])
    graph = engine.build(llm, [list_skills], "提示")
    graph = getattr(graph, "bound", graph)
    graph.checkpointer = MemorySaver()
    conf = {"configurable": {"thread_id": "p"}, "recursion_limit": 30}
    out = graph.invoke({"messages": [("user", "在吗")]}, conf)["messages"]
    first, second = llm.seen
    check(f"{engine.name}：开口前先看到汇报，排在用户的话后面",
          first[-2] == "在吗" and first[-1].startswith(D.INBOX_PREFIX) and "391" in first[-1])
    check(f"{engine.name}：同一轮后面几步还看得到，只附一份", sum(D.INBOX_PREFIX in str(t) for t in second) == 1)
    graph.invoke({"messages": [("user", "再问")]}, conf)
    check(f"{engine.name}：下一轮在历史里，不重复附", sum(D.INBOX_PREFIX in str(t) for t in llm.seen[-1]) == 1)
    check(f"{engine.name}：界面不显示这条", [m.id for m in out if D.INBOX_PREFIX in str(m.content)][0].startswith("do-not-render-"))
    unread.append(("sub-8", "x", "done", "y"))
    graph.invoke({"messages": [("user", "子任务")]}, {"configurable": {"thread_id": "p", "subconversation_id": "s"}})
    check(f"{engine.name}：子对话不取主对话的信", len(unread) == 1)


def _down(parent):
    raise OSError("库断了")


mailbox.take_reports = _down
check("库断了：这一轮照常", mailbox.material([D and out[0]], {"thread_id": "p"}) == [])
mailbox.take_reports, mailbox.take_questions = _real_take
os.environ.pop("DATABASE_URL")

# ---- 「怎么通信」弹窗：数字跟着现行常量走，不写死
from agent.api import dispatch_info
from agent.policy import decisions  # noqa: E402
from agent.subagents import child_reports  # noqa: E402
_limits = {(decisions, "MAX_PARALLEL"): (71, "71 个"), (decisions, "WORK_LIMIT_S"): (72 * 60, "72 分钟"),
           (decisions, "APPROVAL_WAIT_S"): (73 * 86400, "73 天"), (child_reports, "PARENT_WAIT_S"): (74 * 3600, "74 小时"),
           (child_reports, "CARD_MAX_CHARS"): (7501, "7501 字"), (D, "RESULT_MAX_CHARS"): (7601, "7601 字"),
           (decisions, "MAX_QUESTIONS"): (77, "77 次")}
_real = {k: getattr(*k) for k in _limits}
for k, (value, _shown) in _limits.items():
    setattr(*k, value)
_text = str(dispatch_info.info())
for k, value in _real.items():
    setattr(*k, value)
check("弹窗里的上限跟着现行值变", all(shown in _text for _v, shown in _limits.values()))

# ---- 连续派单的轮数只跟着被唤醒的那一轮；用户的新请求从零数，对话里早先存下的旧计数不作数
from agent.clients import lg_client as _lg
from agent.common import runctx
from agent.subagents import child_reports as _reports  # noqa: E402
from langchain_core.runnables import RunnableLambda  # noqa: E402
from langgraph.graph import END, START, StateGraph  # noqa: E402
_sent, _post = [], _lg.post
_lg.post = lambda path, obj, **_k: _sent.append(obj) or {"run_id": "r"}
_reports._start_parent_run("p", "回报", 1)
_lg.post = _post
check("唤醒那一轮：轮数写在单次运行上，不写进对话", (_sent[0]["metadata"], "config" in _sent[0]) == ({"dispatch_round": 2}, False))
_seen = []
_g = StateGraph(dict)
_g.add_node("n", RunnableLambda(lambda s: _seen.append(runctx.turn_ref()[1]) or s))
_g.add_edge(START, "n"); _g.add_edge("n", END)
_g = _g.compile()
_g.invoke({"x": 1}, {"metadata": _sent[0]["metadata"]})
_g.invoke({"x": 1}, {"configurable": {"dispatch_chain": 3}})
check("唤醒那一轮接着数，新请求从零数", _seen == [2, 0])

# ---- 分层标记：派过活的那一轮，收尾那句是过程话；别的都是正式答复。两个引擎都走一遍
from langchain_core.tools import tool  # noqa: E402
from lg_fake import Scripted  # noqa: E402


@tool
def send_out(ok: bool) -> str:
    """派一件活。"""
    if ok:
        D.note_dispatched("标记")
    return "派了" if ok else "没派出去"


for e in engines.ENGINES.values():
    app = e.build(Scripted(reply=lambda ms: "收尾" if ms[-1].type == "tool" else "直接答" if ms[-1].content == "聊天" else [("send_out", {"ok": ms[-1].content == "派"})]), [send_out], "")

    def kinds(text):
        out = app.invoke({"messages": [("user", text)]}, {"configurable": {"thread_id": "标记"}})
        return [m.additional_kwargs.get("message_kind") for m in out["messages"] if m.type == "ai"]

    check(f"{e.name}：派出去了，收尾那句是过程话，发起调用的那条不标", kinds("派") == [None, "commentary"])
    check(f"{e.name}：下一轮正常答，不沿用上一轮的标记", kinds("聊天") == [None])
    check(f"{e.name}：没派出去的不标", kinds("没派成") == [None, None])

sys.exit(1 if BAD else 0)
