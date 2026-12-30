import time,uuid,json,urllib.error,threading,sys
from agent import lg_client as L, db, computes, approval_levels as A
T0=time.time()
def log(*a): print("%5.1f"%(time.time()-T0),*a,flush=True)
def side(host=True):
    t=L.post("/hub/conversations/side",{})["thread_id"]
    if host: L.post(f"/hub/conversations/{t}/compute",{"compute":"host"})
    return t
def run(t,text,**kw): return L.post(f"/threads/{t}/runs",{"assistant_id":"agent","input":{"messages":[{"type":"human","id":str(uuid.uuid4()),"content":text}]},**kw})
st=lambda t:L.get(f"/threads/{t}/state")
cards=lambda t:L.pending_interrupts(st(t))
def until(f,s=45):
    e=time.time()+s
    while time.time()<e:
        if f(): return True
        time.sleep(.3)
    return False
def msgs(t): return [(m["type"],(m["content"] if isinstance(m["content"],str) else str(m["content"]))[:110],(m.get("additional_kwargs")or{}).get("message_kind")) for m in L.messages(st(t))]
def q(t,text):
    i=str(uuid.uuid4()); L.post(f"/hub/conversations/{t}/queue",{"id":i,"content":text}); return i
def snap(t): return [(m["content"],bool(m["run_id"])) for m in __import__("agent.message_queue",fromlist=["x"]).snapshot().get(t,[])]
def decide(t,d="approve",scope="once"):
    k=cards(t)[0]; return L.post(f"/threads/{t}/runs",{"assistant_id":"agent","command":{"resume":{k["id"]:{"decision":d,"scope":scope,"hash":k["value"]["hash"]}}}})
ASK="在我电脑上运行这条命令，把结果原样给我，不要派任务：echo $((40+2)) >> n.txt; wc -l < n.txt"
def plain():   # 对照：直接 enqueue
    t=side(); run(t,ASK); until(lambda:cards(t)); 
    until(lambda:not L.has_active_run(t)); log("对照 有卡",len(cards(t))); run(t,"法国的首都是哪里？",multitask_strategy="enqueue"); until(lambda:not L.has_active_run(t)); log("对照：直接 enqueue 之后卡还剩",len(cards(t)))
def main():
    t=side(); run(t,ASK); log("弹卡",until(lambda:cards(t)))
    v=cards(t)[0]["value"]; log(json.dumps({k:v.get(k) for k in("where","origin","requested_at","expires_at","options","timeout_s","reason")},ensure_ascii=False))
    a=q(t,"法国的首都是哪里？一个词回答"); b=q(t,"德国的首都是哪里？一个词回答"); c=q(t,"取消我"); time.sleep(4)
    log("停在卡上排三条：卡还在",len(cards(t)),snap(t)); L.request("DELETE",f"/hub/conversations/{t}/queue/{c}"); log("取消一条",snap(t))
    try: L.post(f"/threads/{t}/runs/stream",{"assistant_id":"agent","input":{"messages":[]},"metadata":{"send":"new"}})
    except urllib.error.HTTPError as e: log("别的页面直接发：",e.code,e.read().decode()[:90])
    try: decide(t,scope="always")
    except urllib.error.HTTPError as e: log("本机卡硬选以后都允许：",e.code,e.read().decode()[:120])
    decide(t); log("排着的都办完",until(lambda:not snap(t) and not L.has_active_run(t),60))
    for m in msgs(t): log("  ",m)
    run(t,"再运行一遍刚才那条命令"); log("同一条再跑，重新弹卡",until(lambda:cards(t)))
    decide(t,scope="thread"); until(lambda:not L.has_active_run(t)); run(t,"再运行一遍刚才那条命令"); time.sleep(1); until(lambda:not L.has_active_run(t)); log("批到本对话内后再跑：卡",len(cards(t)),"文件",open("/tmp/iso/ws/n.txt").read().split())
    g=L.get("/hub/approvals")["approvals"]; log("清单",[(x["scope"],x["place"],x["conversation"]) for x in g]); log("撤销",L.post(f"/hub/approvals/{g[0]['id']}/revoke",{}))
    run(t,"再运行一遍刚才那条命令"); log("撤销后再跑，重新弹卡",until(lambda:cards(t)))
    with db.connect() as c: log("决定与范围",c.execute("select decision,scope from card_decisions order by decided_at").fetchall()); log("核销",c.execute("select scope,spent,revoked_at is not null from approved_commands order by id").fetchall())
th=threading.Thread(target=plain); th.start(); main(); th.join()
