"""python replay_instance.py <地址> <标记>：真闸门、真循环上走卡片序列，数每条命令真正执行了几次。"""
import json, os, sys, time, urllib.error, urllib.request
import psycopg
U, P = sys.argv[1], sys.argv[2]
def call(m, p, b=None):
    r = urllib.request.Request(U + p, method=m, data=None if b is None else json.dumps(b).encode(), headers={"content-type": "application/json", "authorization": "Internal tok"})
    try:
        with urllib.request.urlopen(r, timeout=20) as x: return x.status, json.loads(x.read() or b"null")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"null")
def settle(t):
    for _ in range(200):
        if all(r["status"] not in ("pending", "running") for r in call("GET", f"/threads/{t}/runs")[1]): return
        time.sleep(.05)
def look(t):
    s = call("GET", f"/threads/{t}/state")[1]
    return {k: v for k, v in s["checkpoint"].items() if k != "thread_id"}, [x for k in s["tasks"] for x in k["interrupts"]]
def start(msg, level="ask"):
    t = call("POST", "/threads", {})[1]["thread_id"]
    with psycopg.connect(os.environ["DATABASE_URL"]) as c: c.execute("insert into approval_levels (subject, level) values (%s,%s)", (f"thread:{t}", level))
    say(t, msg); return t
def say(t, msg): call("POST", f"/threads/{t}/runs", {"assistant_id": "agent", "input": {"messages": [{"type": "human", "content": msg}]}}); settle(t)
def click(t, card, d="approve", where=None, how="checkpoint"):
    """where = 页面手里的历史位置；how = 位置放在请求的哪一处"""
    b = {"assistant_id": "agent", "command": {"resume": {card["id"]: {"decision": d, "hash": card["value"]["hash"]}}}}
    if where: b |= {"checkpoint": {"checkpoint": where}, "id": {"checkpoint_id": where["checkpoint_id"]}, "config": {"config": {"configurable": where}}, "context": {"context": where}}[how]
    code, body = call("POST", f"/threads/{t}/runs", b); settle(t); return code if code < 400 else f"{code} {body.get('error') or body.get('detail')}"
def ran(msg):
    n = {}
    for l in open(os.environ["RAN"]) if os.path.exists(os.environ["RAN"]) else []:
        if l.startswith(msg + "-"): n[l.strip()[len(msg) + 1:]] = n.get(l.strip()[len(msg) + 1:], 0) + 1
    return n
def show(name, msg, t, codes): print(f"{name}：回应 {codes} → 每条命令执行次数 {ran(msg) or '没有执行'}，剩余卡 {[c['value']['content'] for c in look(t)[1]]}", flush=True)

for where, level in (("沙箱", "ask"), ("本地", "approve-for-me")):
    m = f"{P}{where}序列"; t = start(m, level)
    old, [a] = look(t); codes = [click(t, a, where=old)]
    now, [b] = look(t); codes.append(click(t, b, where=old))          # 新卡刚弹出，页面还拿着旧位置
    for c in look(t)[1]: codes.append(click(t, c, where=now))
    show(f"{where}：第二、三张卡都带着上一张的旧位置批准", m, t, codes)
for how in ("id", "config", "context"):
    m = f"{P}{how}"; t = start(m); old, [a] = look(t); codes = [click(t, a)]; _, [b] = look(t)
    codes.append(click(t, b, where=old, how=how)); show(f"旧位置放在 {how} 里", m, t, codes)
m = P + "拒"; t = start(m); old, [a] = look(t); codes = [click(t, a, where=old)]; _, [b] = look(t)
codes.append(click(t, b, "reject", where=old)); show("第二张带旧位置点拒绝", m, t, codes)
m = P + "连点"; t = start(m); old, [a] = look(t); codes = [click(t, a, where=old), click(t, a, where=old)]; show("同一张卡再点一次", m, t, codes)
m = P + "过时"; t = start(m); old, [a] = look(t); say(t, m + "换话题"); codes = [click(t, a, where=old)]; show("卡没点就换了话题，再回头点旧卡", m, t, codes)
m = "并排" + P; t = start(m); at, cs = look(t); codes = [click(t, cs[0], where=at)]; codes += [click(t, c, where=at) for c in look(t)[1]]; show("两张卡同时挂着，各批各的", m, t, codes)
m = P + "免问"; t = start(m); _, [a] = look(t); codes = [click(t, a)]; t2 = start(m); show("批过的同一条命令在别的对话里不再问（再执行一次是正常的）", m, t2, codes)
