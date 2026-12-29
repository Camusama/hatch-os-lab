"""python instance_check.py <地址>：第二张点拒绝 / 两张都批 / 第一张就拒 / 第二张同一瞬间点两下 / 默认档单卡"""
import json, os, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
import psycopg
U = sys.argv[1]
def call(m, p, b=None):
    r = urllib.request.Request(U + p, method=m, data=None if b is None else json.dumps(b).encode(), headers={"content-type": "application/json", "authorization": "Internal tok"})
    try:
        with urllib.request.urlopen(r, timeout=20) as x: return x.status, json.loads(x.read() or b"null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"null")
def settle(t):
    for _ in range(150):
        if all(r["status"] not in ("pending", "running") for r in call("GET", f"/threads/{t}/runs")[1]): return
        time.sleep(.1)
def cards(t): return [x for k in call("GET", f"/threads/{t}/state")[1]["tasks"] for x in k["interrupts"]]
def start(msg, level="ask"):
    t = call("POST", "/threads", {})[1]["thread_id"]
    with psycopg.connect(os.environ["DATABASE_URL"]) as c: c.execute("insert into approval_levels (subject, level, owner_uid) values (%s,%s,%s)" if OWN else "insert into approval_levels (subject, level) values (%s,%s)", (f"thread:{t}", level, os.environ["AUTH_OWNER_UID"])[:3 if OWN else 2])
    call("POST", f"/threads/{t}/runs", {"assistant_id": "agent", "input": {"messages": [{"type": "human", "content": msg}]}}); settle(t); return t
def click(t, d, times=1):
    i = cards(t)[0]; b = {"assistant_id": "agent", "command": {"resume": {i["id"]: {"decision": d, "hash": i["value"]["hash"]}}}}
    with ThreadPoolExecutor(times) as p: codes = sorted(r[0] for r in p.map(lambda _: call("POST", f"/threads/{t}/runs", b), range(times)))
    settle(t); return codes
def ran(msg): return [l.strip().split("|")[1] for l in open(os.environ["RAN"]) if l.startswith(msg + "|")] if os.path.exists(os.environ["RAN"]) else []
with psycopg.connect(os.environ["DATABASE_URL"]) as c:
    OWN = bool(c.execute("select 1 from information_schema.columns where table_name='approval_levels' and column_name='owner_uid'").fetchone())
def show(name, msg, t, codes): print(f"{name}：回应 {codes} → {ran(msg) or '什么都没发生'}，剩余卡 {len(cards(t))}", flush=True)
P_ = sys.argv[2]
m = P_ + "甲"; t = start(m); a = click(t, "approve"); show("第一张批准、第二张拒绝", m, t, a + click(t, "reject"))
m = P_ + "乙"; t = start(m); a = click(t, "approve"); show("两张都批准", m, t, a + click(t, "approve"))
m = P_ + "丙"; t = start(m); show("第一张就拒绝", m, t, click(t, "reject"))
m = P_ + "丁"; t = start(m); a = click(t, "approve"); show("第二张同一瞬间批准两下", m, t, a + click(t, "approve", 2))
m = P_ + "戊"; t = start(m, "approve-for-me"); show("默认档只有一张，拒绝", m, t, click(t, "reject"))
