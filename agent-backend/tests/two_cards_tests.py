#!/usr/bin/env python3
"""ask 档下让同伴发消息、内容又被扣下：先后两张卡，各认各的决定。两种引擎都走一遍，续跑和线上一样按卡的编号给答案。
不连 PG / Docker / 模型，同伴是替身，不会真发消息：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/two_cards_tests.py"""
import hashlib
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, DATABASE_URL="postgresql://x@127.0.0.1:9/x")
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.graph import START, StateGraph  # noqa: E402
from langgraph.prebuilt import ToolNode, create_react_agent  # noqa: E402
from langgraph.types import Command  # noqa: E402

from agent.common import runctx
from agent.nodes import toolcall_loop
from agent.policy import deny_ledger
from agent.policy import gate  # noqa: E402
from agent.threads import tasks  # noqa: E402
from agent.tools import peers  # noqa: E402
from agent.tools.registry import TOOLS  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


level, approved, calls, scope = "ask", set(), [], "once"
gate.effective_level = lambda: level
gate.standing_approval = lambda sha: sha in approved
gate.remember_approval = lambda sha, action, content, scope: (scope != "once" and approved.add(sha)) or 1   # 一次性的不留给下次
runctx.record_event = lambda *a, **k: None
tasks.task_start, tasks.task_update = lambda *a, **k: "", lambda *a, **k: None   # 任务面板的登记要连库，这里不测
peers.cells.ensure_awake = peers.cells.touch = lambda name: None


def edge(path, obj=None, main_agent=False, timeout=15):
    """核对码和真的 sentinel 一样是内容的 sha256，所以和闸门那张卡的相同。"""
    if path.startswith("/propose"):
        return {"decision": "held" if "密码" in obj["payload"] else "approved", "reason": "敏感",
                "hash": hashlib.sha256(obj["payload"].encode()).hexdigest()}
    if path == "/human-decision":
        calls.append(obj["decision"])
        return {"registered": obj["decision"] == "approve"}
    calls.append(f"发送 {path[6:]} {obj['payload']}")
    return {"delivered": True}


peers.edge_client.request = edge
tool = next(t for t in TOOLS if t.name == "message_peer")


class Model(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def react(model):
    return create_react_agent(model, tools=ToolNode([tool]), checkpointer=MemorySaver())


def toolcall(model):
    loop = toolcall_loop.ToolCallLoop(model, [tool], "")
    g = StateGraph(toolcall_loop.ToolCallState)
    g.add_node("model", lambda s: {"messages": [model.invoke(s["messages"])]})
    g.add_node("tool", loop.run_tool)
    g.add_edge(START, "model")
    g.add_conditional_edges("model", loop.next_step)
    g.add_edge("tool", "model")
    return g.compile(checkpointer=MemorySaver())


class Chat:
    def __init__(self, build, *messages, lvl="ask"):
        global level
        level = lvl
        approved.clear(), calls.clear(), deny_ledger._ledger.clear()
        asks = [{"name": "message_peer", "args": {"content": m, "peer": p}, "id": f"c{i}", "type": "tool_call"}
                for i, (m, p) in enumerate(messages)]
        self.app = build(Model(messages=iter([AIMessage(content="", tool_calls=asks), AIMessage(content="完")])))
        self.cfg = {"configurable": {"thread_id": "t"}}
        self.app.invoke({"messages": [("user", "go")]}, self.cfg)

    def cards(self):
        return self.app.get_state(self.cfg).interrupts

    def click(self, decision, card=None, **over):
        card = card or self.cards()[0]
        self.app.invoke(Command(resume={card.id: {"decision": decision, "hash": card.value["hash"], "scope": scope, **over}}), self.cfg)

    def results(self):
        return [m.content for m in self.app.get_state(self.cfg).values["messages"] if m.type == "tool"]


SECRET = ("密码是 1", "bob")
for name, build, scope in ((f"{n}·{said}：", b, s) for n, b in (("langgraph", react), ("toolcall", toolcall)) for said, s in (("只这一次", "once"), ("本对话内", "thread"))):
    c = Chat(build, SECRET)
    first = c.cards()[0]
    c.click("approve")
    second = c.cards()[0]
    check(name + "批了第一张，弹出第二张，这时什么都没登记、没发",
          (first.value.get("action"), second.value.get("peer"), calls), ("message_peer", "bob", []))
    check(name + "两张卡的编号和核对码都不同", (first.id != second.id, first.value["hash"] != second.value["hash"]), (True, True))
    c.click("reject")
    check(name + "第二张点拒绝：登记拒绝，没有发送，也没有第三张卡", (calls, c.cards()), (["reject"], ()))
    check(name + "给模型的结果写明没发", "用户拒绝了这条消息" in c.results()[0])

    c = Chat(build, SECRET)
    c.click("approve"), c.click("approve")
    check(name + "两张都批准：只登记一次、只发一次", (calls, c.cards()), (["approve", "发送 bob 密码是 1"], ()))

    c = Chat(build, SECRET)
    c.click("reject")
    check(name + "第一张点拒绝：到此为止，不弹第二张", (calls, c.cards(), "owner_denied" in c.results()[0]), ([], (), True))

    c = Chat(build, SECRET)
    c.click("approve"), c.click("approve", hash=first.value["hash"])
    check(name + "拿第一张的核对码批第二张：不算，再问一次，没有发", (calls, len(c.cards())), ([], 1))
    c.click("reject")
    check(name + "再问的这张点拒绝，照样停", calls, ["reject"])

    c = Chat(build, SECRET, lvl="approve-for-me")
    check(name + "单卡流程：默认档只弹扣下那一张", (len(c.cards()), c.cards()[0].value.get("peer")), (1, "bob"))
    c.click("approve")
    check(name + "单卡批准：发一次", calls, ["approve", "发送 bob 密码是 1"])
    c = Chat(build, SECRET, lvl="approve-for-me")
    c.click("reject")
    check(name + "单卡拒绝：没发", calls, ["reject"])

    c = Chat(build, ("你好", "bob"))
    c.click("approve")
    check(name + "内容不敏感：批一次就发，不弹第二张", (calls, c.cards()), (["发送 bob 你好"], ()))

    c = Chat(build, SECRET, ("密码是 2", "alice"))
    for _ in range(2):   # 两条的第一张都批
        c.click("approve", next(x for x in c.cards() if x.value.get("action")))
    held = {x.value["peer"]: x for x in c.cards()}
    c.click("reject", held["bob"])
    c.click("approve", next(x for x in c.cards() if x.value.get("peer") == "alice"))
    check(name + "同时两条，一条拒绝一条批准，各归各的", (sorted(calls), c.cards()), (["approve", "reject", "发送 alice 密码是 2"], ()))

    c = Chat(build, SECRET)
    c.click("approve")
    approved.clear()   # 等第二张时，第一张的批文被撤了
    c.click("reject")
    check(name + "中途批文没了，第二张点拒绝仍然不发", [x for x in calls if x.startswith("发送")], [])

sys.exit(bool(BAD))
