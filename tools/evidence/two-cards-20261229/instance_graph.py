"""一次性实例的图：真工具 message_peer、真闸门、真批文表；只有同伴出口（edge）是替身，调用记进 $RAN。"""
import hashlib, os
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from agent import toolcall_loop
from agent.tools import peers
from agent.tools.registry import TOOLS

def edge(path, obj=None, main_agent=False):
    if path.startswith("/propose"):
        return {"decision": "held", "reason": "敏感", "hash": hashlib.sha256(obj["payload"].encode()).hexdigest()}
    what = "登记 " + obj["decision"] if path == "/human-decision" else "发送"
    with open(os.environ["RAN"], "a") as f: f.write(f"{obj['payload']}|{what}\n")
    return {"registered": obj.get("decision") == "approve"}
peers.edge_client.request = edge
peers.cells.ensure_awake = peers.cells.touch = lambda n: None
loop = toolcall_loop.ToolCallLoop.__new__(toolcall_loop.ToolCallLoop)
loop.tools = {t.name: t for t in TOOLS}
def model(s):
    last = s["messages"][-1]
    if last.type == "tool": return {"messages": [AIMessage(content="完")]}
    return {"messages": [AIMessage(content="", tool_calls=[{"name": "message_peer", "args": {"content": last.content}, "id": "c1", "type": "tool_call"}])]}
g = StateGraph(toolcall_loop.State).add_node("model", model).add_node("tool", loop.run_tool).add_edge(START, "model")
g.add_conditional_edges("model", loop.next_step, ["tool", END]); g.add_edge("tool", "model")
graph = g.compile()
