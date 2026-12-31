#!/usr/bin/env python3
"""一张卡只决定一次。真的库、真的中间件，编排服务用替身。由 tests/run_db.sh 调用，只许对一次性库跑。"""
import datetime as dt
import faulthandler
import io
import json
import os
import pathlib
import sys
import threading
import urllib.error
from concurrent.futures import ThreadPoolExecutor

faulthandler.dump_traceback_later(60, exit=True)
DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN, "只许对着本地一次性库跑"
os.environ.update(DATABASE_URL=DSN, AGENT_LOOP_EVENTS_FILE=os.devnull)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from starlette.applications import Starlette  # noqa: E402
from starlette.responses import JSONResponse  # noqa: E402
from starlette.routing import Route  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from agent.clients import lg_client
from agent.common import db
from agent.policy import card_decisions
from agent.threads import conversations, tasks  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def q(sql, *a):
    with db.connect(autocommit=True) as c:
        cur = c.execute(sql, a)
        return cur.fetchall() if cur.description else None


ran = []            # 替身真正收下的续跑
answer = [200]      # 替身回什么码；"boom" = 直接抛异常
runs_seen = []      # 替身里这条线程最近的 run
hanging = []        # 替身里现在挂着的卡


async def create_run(req):
    body = await req.json()
    if answer[0] == "boom":
        raise RuntimeError("boom")
    if answer[0] == 200:
        ran.append((req.path_params["tid"], body, card_decisions.passed.get()))
    return JSONResponse({"run_id": "r"}, status_code=answer[0])


app = Starlette(routes=[Route("/threads/{tid}/runs" + tail, create_run, methods=["POST"]) for tail in ("", "/stream", "/wait")])
app.add_middleware(card_decisions.DecideOnce)
http = TestClient(app, raise_server_exceptions=False)
A, B, C = "a" * 32, "b" * 32, "c" * 32
hanging[:] = [A, B, C]


def server(path, timeout=30):
    if path.endswith("/state"):
        return {"tasks": [{"interrupts": [{"id": i} for i in hanging]}]}
    return list(runs_seen)


lg_client.get = server
YES, NO = {"decision": "approve", "hash": "h"}, {"decision": "reject", "hash": "h"}


def decide(resume, tid="t", tail="/stream", **more):
    return http.post(f"/threads/{tid}/runs{tail}", json={"assistant_id": "agent", "command": {"resume": resume}, **more})


# ---- 同一张卡
r1, r2 = decide({A: YES}), decide({A: YES}, checkpoint={"checkpoint_id": "旧位置"})
check("第一次照常放行，请求体原样到达", (r1.status_code, ran[0][1]["command"]["resume"], ran[0][2]), (200, {A: YES}, True))
check("第二次不执行，回明已经决定过", (r2.status_code, r2.json()["error"], r2.json()["decision"], len(ran)), (409, "already_decided", "approve", 1))
check("给人看的话", r2.json()["message"], "这张卡已经决定过了（批准），这次没有再执行")
check("批过再点拒绝：不改第一次的决定", (decide({A: NO}).json()["decision"], q("select decision from card_decisions where card_id=%s", A)), ("approve", [("approve",)]))
check("换个口子再来也一样", [decide({A: YES}, tail=t).status_code for t in ("", "/wait")], [409, 409])
check("下一张卡、别的线程照常", (decide({B: NO}).status_code, decide({A: YES}, tid="t2").status_code), (200, 200))
check("一次带两张、其中一张决定过：整次不收，另一张不受影响", (decide({A: YES, C: YES}).status_code, decide({C: YES}).status_code), (409, 200))
check("提问的答复同样只收一次", [decide({A: {"answer": "表格"}}, tid="ask").status_code for _ in range(2)], [200, 409])

# ---- 每张卡只管自己那一步
ran.clear()
OLD = {"checkpoint_id": "旧位置", "checkpoint_ns": "", "checkpoint_map": {}}
r = decide({A: YES}, tid="pos", checkpoint=OLD, checkpoint_id="旧位置", context=dict(OLD), config={"configurable": {**OLD, "subconversation_id": "s"}, "recursion_limit": 9}, stream_mode=["values"])
check("带来的历史位置一概去掉，别的原样", (r.status_code, ran[0][1]), (200, {"assistant_id": "agent", "command": {"resume": {A: YES}}, "context": {}, "config": {"configurable": {"subconversation_id": "s"}, "recursion_limit": 9}, "stream_mode": ["values"]}))
http.post("/threads/pos/runs/stream", json={"input": {}, "checkpoint": OLD})
check("不是续跑的请求（改旧消息、重新回答）照旧带位置", ran[1][1], {"input": {}, "checkpoint": OLD})
hanging[:] = [B]
r = decide({A: YES}, tid="gone", checkpoint=OLD)
check("卡已经不在了：批准、拒绝都不执行", (r.status_code, r.json()["error"], decide({A: NO}, tid="gone").status_code, len(ran)), (409, "card_gone", 409, 2))
check("两张里有一张不在：整次不收", (decide({A: YES, B: YES}, tid="gone").status_code, len(ran)), (409, 2))
check("没执行就不留决定", q("select count(*) from card_decisions where thread_id='gone'"), [(0,)])
hanging[:], runs_seen[:] = [], [{"status": "running", "created_at": "2026-01-01T00:00:00+00:00"}]
threading.Timer(0.5, lambda: hanging.append(A)).start()
check("卡先到页面、还没落库：等它落好再放行", (decide({A: YES}, tid="early").status_code, len(ran)), (200, 3))
hanging[:], card_decisions._SETTLE_S = [], 0.3
check("一直在跑、卡一直没出现：不执行", (decide({A: YES}, tid="never").json()["error"], len(ran)), ("card_gone", 3))


def no_answer(path, timeout=30):
    raise OSError("查不到")


lg_client.get = no_answer
r = decide({A: YES}, tid="blind")
lg_client.get = server
hanging[:], runs_seen[:] = [A, B, C], []
check("卡在不在查不到：不执行，之后还能点", (r.status_code, r.json()["error"], decide({A: YES}, tid="blind").status_code), (503, "card_not_checked", 200))

# ---- 真的同时来
ran.clear()
gate = threading.Barrier(8)


def at_once(_):
    gate.wait()
    return decide({A: YES}, tid="race").status_code


with ThreadPoolExecutor(8) as pool:
    codes = sorted(pool.map(at_once, range(8)))
check("八个同时来，只放行一个", (codes, len(ran)), ([200] + [409] * 7, 1))

# ---- 没写明是哪张卡
ran.clear()
check("没有编号的不收", [decide(x).json()["error"] for x in (YES, {}, "approve", {"x": YES})], ["card_id_required"] * 4)
check("一个都没执行", ran, [])
check("普通消息不受影响", http.post("/threads/t/runs/stream", json={"input": {}}).status_code, 200)
check("坏的请求体交给编排服务去报", http.post("/threads/t/runs", content=b"{").status_code, 500)

# ---- 续跑没起来：决定撤回，卡还能点
old = {"created_at": (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)).isoformat()}
new = {"created_at": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)).isoformat()}
for name, code, seen, again in [("明确没收（4xx）", 409, [new], 200), ("出错且没有新的 run", 500, [old], 200),
                                ("抛异常且没有新的 run", "boom", [], 200), ("出错但 run 已经起了", 500, [new], 409)]:
    tid = f"undo-{code}-{again}"
    answer[0], runs_seen[:] = code, seen
    decide({A: YES}, tid=tid)
    answer[0] = 200
    check(f"{name} → 再点一次得 {again}", decide({A: YES}, tid=tid).status_code, again)


def broken(*a, **k):
    raise OSError("库连不上")


ran.clear()
real, db.connect = db.connect, broken
r = decide({A: YES}, tid="down")
db.connect = real
check("决定存不下就不放行", (r.status_code, r.json()["error"], ran), (503, "decision_not_saved", []))

# ---- 范围和决定写在同一行；过期、没给的范围不放行
now = dt.datetime.now(dt.timezone.utc)
face = {"type": "approval_request", "hash": "h", "expires_at": (now + dt.timedelta(minutes=5)).isoformat(), "options": [{"scope": "once"}, {"scope": "thread"}]}
faces = {A: face, B: {**face, "expires_at": (now - dt.timedelta(seconds=1)).isoformat()}, C: {"type": "approval_request", "hash": "h"}}
lg_client.get = lambda path, timeout=30: {"tasks": [{"interrupts": [{"id": i, "value": v} for i, v in faces.items()]}]} if path.endswith("/state") else []
ran.clear()
wide = lambda s: {**YES, "scope": s}  # noqa: E731
check("卡上没给的范围不收", ([decide({A: wide(s)}, tid="f").json()["error"] for s in ("always", "乱写")], ran), (["scope_not_offered"] * 2, []))
check("给了的范围收下，和决定在同一行", (decide({A: wide("thread")}, tid="f").status_code, q("select decision, scope from card_decisions where thread_id='f'")), (200, [("approve", "thread")]))
check("没写范围就是只这一次；拒绝没有范围", (decide({A: YES}, tid="f1").status_code, decide({A: NO}, tid="f2").status_code, q("select thread_id, scope from card_decisions where thread_id in ('f1','f2') order by 1")), (200, 200, [("f1", "once"), ("f2", None)]))
r = decide({B: wide("once")}, tid="f")
check("过期的卡批不动，决定不留下", (r.status_code, r.json()["error"], q("select 1 from card_decisions where card_id=%s and thread_id='f'", B)), (409, "card_expired", []))
check("过期的卡还能拒绝，好让对话接着走", decide({B: NO}, tid="f").status_code, 200)
check("改版前弹的旧卡：能批一次，不能批更宽", (decide({C: wide("always")}, tid="f").json()["error"], decide({C: YES}, tid="f").status_code), ("scope_not_offered", 200))
check("一共放行了这几次", len(ran), 5)

# ---- 右侧面板
q("insert into conversations (thread_id, kind, title) values ('p','side','侧聊')")
q("insert into subconversations (id, parent_thread_id, child_thread_id, task, status) values ('s1','p','child','算数','running')")
lg_client.get = lambda path, timeout=30: {"interrupts": [{"id": A, "value": {"type": "approval_request", "hash": "h"}}]} if path.endswith("/state") else []


def through_the_door(method, path, obj=None, timeout=30):
    r = http.request(method, path, json=obj)
    if r.status_code >= 400:
        raise urllib.error.HTTPError(path, r.status_code, "", {}, io.BytesIO(r.content))
    return r.json()


lg_client.request = through_the_door
ran.clear()
with ThreadPoolExecutor(2) as pool:
    got = sorted(pool.map(lambda _: tasks.decide_task("s1", A, "approve"), range(2)), key=lambda x: x[1])
check("面板连点两次：只执行一次，第二次说已经决定过", (got[0], got[1][1], got[1][0]["code"], len(ran)), (({"ok": True}, 200), 409, "already_decided", 1))
lg_client.get = lambda path, timeout=30: {"interrupts": []} if path.endswith("/state") else []
check("卡已经没了再点：也说已经决定过", tasks.decide_task("s1", A, "approve")[0]["code"], "already_decided")
check("没决定过、卡换了：还是原来的说法", tasks.decide_task("s1", B, "approve"), ({"error": "这张审批卡已经处理过或换了内容，请看最新的"}, 409))

# ---- 清理
lg_client.request = lambda *a, **k: {}
q("update subconversations set status='done' where id='s1'")
conversations.delete_conversation("p")
check("删对话时决定一起清，别的不动", (q("select count(*) from card_decisions where thread_id='child'"), q("select count(*) from card_decisions where thread_id='race'")), ([(0,)], [(1,)]))
print(json.dumps({"失败": BAD}, ensure_ascii=False))
sys.exit(bool(BAD))
