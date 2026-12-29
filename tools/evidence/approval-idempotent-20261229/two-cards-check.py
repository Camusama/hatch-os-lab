"""离线：ask 档下 message_peer 先过闸门弹一张，被审查扣下再弹一张；第二张点拒绝，看会不会当成批准"""
import sys,os
S=sys.argv[1]; sys.path.insert(0,S); os.environ["AGENT_LOOP_EVENTS_FILE"]=os.devnull
from typing import TypedDict
from langgraph.graph import StateGraph,START,END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from agent.policy import gate
from agent import runctx,deny_ledger
from agent.tools import peers
ok=set(); gate.effective_level=lambda:"ask"; gate.is_approved=lambda s:s in ok; gate.remember_approval=lambda s,a:ok.add(s)
runctx.record_event=lambda *a,**k:None; deny_ledger.precheck=lambda *a:None; deny_ledger.record_denial=lambda *a:"闸门拒绝"
sent=[]
peers.cells.ensure_awake=lambda n:None; peers.cells.touch=lambda n:None
def req(path,obj=None,main_agent=False):
    if path.startswith("/propose"): return {"decision":"held","hash":"PEERHASH","reason":"敏感"}
    if path=="/human-decision": sent.append(("登记",obj["decision"])); return {"registered":True}
    sent.append(("真的发出",)); return {"ok":1}
peers.edge_client.request=req
class St(TypedDict,total=False): out:str
def node(s):
    no=gate.exec_gate("message_peer","你好","external")
    if no: return {"out":no}
    f=peers.message_peer.func; f=getattr(f,"__wrapped__",f)
    return {"out":f("你好","bob","user")}
g=StateGraph(St).add_node("n",node).add_edge(START,"n").add_edge("n",END).compile(checkpointer=MemorySaver())
c={"configurable":{"thread_id":"1"}}
g.invoke({"out":""},c); i=g.get_state(c).interrupts; print("第一张:",i[0].value.get("action") or i[0].value.get("peer"),i[0].id[:8])
g.invoke(Command(resume={i[0].id:{"decision":"approve","hash":i[0].value["hash"]}}),c); i=g.get_state(c).interrupts; print("第二张:",i and (i[0].value.get("peer"),i[0].value["reason"],i[0].id[:8]))
if i: g.invoke(Command(resume={i[0].id:{"decision":"reject","hash":i[0].value["hash"]}}),c)
print("第二张点了拒绝 →",sent,g.get_state(c).values)
