import json, os, sys, time, urllib.request, urllib.error
U=sys.argv[1]
def call(m,p,b=None):
    r=urllib.request.Request(U+p,method=m,data=None if b is None else json.dumps(b).encode(),headers={"content-type":"application/json","authorization":"Internal tok"})
    try:
        with urllib.request.urlopen(r,timeout=20) as x: return x.status, json.loads(x.read() or b"null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"null")
def settle(t):
    for _ in range(80):
        if all(r["status"] not in("pending","running") for r in call("GET",f"/threads/{t}/runs")[1]): return
        time.sleep(.1)
def card(t):
    s=call("GET",f"/threads/{t}/state")[1]; i=[x for k in s["tasks"] for x in k["interrupts"]]; return s["checkpoint"], i
def ran(t): return [l.split(" ",1)[1].strip() for l in open(os.environ["RAN"]) if l.startswith(t)] if os.path.exists(os.environ["RAN"]) else []
def fresh():
    t=call("POST","/threads",{})[1]["thread_id"]; call("POST",f"/threads/{t}/runs",{"assistant_id":"agent","input":{"log":[]}}); settle(t); return t
def go(t,cp,resume): return call("POST",f"/threads/{t}/runs",{"assistant_id":"agent","checkpoint":{k:v for k,v in cp.items() if k!="thread_id"},"command":{"resume":resume}})
t=fresh(); cp,i=card(t); y={i[0]["id"]:{"decision":"approve","hash":"第一步"}}
a=go(t,cp,y); settle(t); b=go(t,cp,y); settle(t)
print("旧卡再点一次（带旧位置）:",a[0],b[0],b[1] if b[0]!=200 else "", "执行:",ran(t),"现在的卡:",[x["value"]["content"] for x in card(t)[1]])
t=fresh(); cp,i=card(t); y={i[0]["id"]:{"decision":"approve","hash":"第一步"}}
from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor(2) as p: r=list(p.map(lambda _:go(t,cp,y)[0],range(2)))
settle(t); print("两次同时到:",sorted(r),"执行:",ran(t))
cp,i=card(t); print("第二张卡照常拒绝:",go(t,cp,{i[0]["id"]:{"decision":"reject"}})[0]); settle(t); print(call("GET",f"/threads/{t}/state")[1]["values"]["log"], ran(t))
t=fresh(); cp,i=card(t); print("别的口子（事件流协议）:", call("POST",f"/threads/{t}/commands",{"id":1,"method":"input.respond","params":{"namespace":[],"interrupt_id":i[0]["id"],"response":{"decision":"approve"}}})); settle(t); print("执行:",ran(t))
