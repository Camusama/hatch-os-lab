#!/usr/bin/env python3
"""忙的时候发的消息：排在库里，不冲掉审批卡，不重复、不丢。真的图、真的库，模型是脚本。由 tests/run_db.sh 调用，只许对一次性库跑。"""
import faulthandler
import os
import pathlib
import sys
import threading
import time
import uuid

faulthandler.dump_traceback_later(90, exit=True)
DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN, "只许对着本地一次性库跑"
os.environ.update(DATABASE_URL=DSN, AGENT_LOOP_EVENTS_FILE=os.devnull)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from langchain_core.tools import tool  # noqa: E402
from langgraph.types import interrupt  # noqa: E402
from lg_fake import FakeServer  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.responses import JSONResponse  # noqa: E402
from starlette.routing import Route  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from agent.clients import lg_client
from agent.common import db
from agent.nodes import engines, loop_callbacks
from agent.threads import conversations, message_queue as Q  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def q(sql, *a):
    with db.connect(autocommit=True) as c:
        cur = c.execute(sql, a)
        return cur.fetchall() if cur.description else None


def until(what, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if what():
            return True
        time.sleep(0.03)
    return False


did, go = [], threading.Event()


@tool
def risky(x: str) -> str:
    """要批准的事。"""
    if interrupt({"type": "approval_request", "content": x, "hash": "h"}).get("decision") != "approve":
        return "没批"
    did.append(x)
    return "批了"


def reply(ms):
    said = next(m for m in reversed(ms) if m.type == "human").content
    if ms[-1].type == "tool":
        return "办完 " + said
    if said.startswith("慢"):
        go.wait(10)
    return [("risky", {"x": said})] if said.startswith("要批") else "答 " + said


server = FakeServer(engines.ENGINES["langgraph"], reply, [risky])
say = lambda t, text, **kw: lg_client.post(f"/threads/{t}/runs", {"assistant_id": "agent", "input": {"messages": [{"role": "human", "content": text}]}, **kw})  # noqa: E731
cards = lambda t: lg_client.pending_interrupts(lg_client.get(f"/threads/{t}/state"))  # noqa: E731
idle = lambda t: until(lambda: not lg_client.has_active_run(t))  # noqa: E731
talk = lambda t: [m["content"] for m in lg_client.messages(lg_client.get(f"/threads/{t}/state")) if m["type"] in ("human", "ai") and m["content"]]  # noqa: E731
waiting = lambda t: [m["content"] for m in Q.snapshot().get(t, []) if not m["run_id"]]  # noqa: E731
put = lambda t, text, i=None: Q.add(t, i or str(uuid.uuid4()), text, None)  # noqa: E731


def new(t):
    q("insert into conversations (thread_id, kind, title) values (%s,'side',%s)", t, t)
    lg_client.post("/threads", {"thread_id": t})
    return t


# ---- 复现：直接用 enqueue，前一轮停在卡上，后一条把卡冲掉
t = new("直接enqueue")
say(t, "要批 删文件")
say(t, "顺便问一句", multitask_strategy="enqueue")
idle(t)
check("复现：直接 enqueue，审批卡被后面那条冲掉了", cards(t), [])

# ---- 排在库里：卡还在，批完才轮到
# 线上收尾是放到事件循环外面做的，这一轮不等它；替身是同步调的，所以另起一个线程
loop_callbacks.AFTER_RUN.append(lambda t: threading.Thread(target=Q.after_run, args=(t,), daemon=True).start())
t = new("有卡")
say(t, "要批 删文件")
until(lambda: cards(t))
idle(t)
check("停在卡上时发的：收下，排着，卡还在", (put(t, "第一条")[1], put(t, "第二条")[1], waiting(t), len(cards(t))), (200, 200, ["第一条", "第二条"], 1))
Q.sweep(), Q.pump(t), Q.after_run(t)
check("协调器、别处怎么推都不会冲掉卡", (waiting(t), len(cards(t))), (["第一条", "第二条"], 1))
lg_client.post(f"/threads/{t}/runs", {"assistant_id": "agent", "command": {"resume": {cards(t)[0]["id"]: {"decision": "approve", "hash": "h"}}}})
check("批完先把这一步做完，再按先后各答一次", (until(lambda: "答 第二条" in talk(t)), talk(t), did),
      (True, ["要批 删文件", "办完 要批 删文件", "第一条", "答 第一条", "第二条", "答 第二条"], ["要批 删文件"]))
until(lambda: not Q.snapshot().get(t))
Q.pump(t)
check("办完了队里就空了", Q.snapshot().get(t), None)

# ---- 在跑的时候排、排着的那条自己也会弹卡
t = new("在跑")
say(t, "慢 活")
first, card_msg, last = (str(uuid.uuid4()) for _ in range(3))
put(t, "要批 甲", card_msg), put(t, "最后", last), put(t, "最后", last)
check("同一条重复提交只算一次", waiting(t), ["要批 甲", "最后"])
go.set()
check("轮到的那条自己弹了卡：后面的接着等", (until(lambda: cards(t)), until(lambda: idle(t) and waiting(t) == ["最后"])), (True, True))
time.sleep(0.5)
Q.sweep()
check("再推也一样", (waiting(t), len(cards(t))), (["最后"], 1))
check("取消排着的", (Q.cancel(t, last), waiting(t), Q.cancel(t, last)[1]), (({"cancelled": True}, 200), [], 409))
go.clear()

# ---- 正在处理的取消不了；几处同时推只发一条
t = new("同时推")
put(t, "慢 一", first)
check("空着就马上发，页面看得到是哪一轮", bool(Q.snapshot()[t][0]["run_id"]))
check("已经轮到的取消不了", Q.cancel(t, first)[1], 409)
put(t, "二")
go.set()
threads = [threading.Thread(target=Q.after_run, args=(t,)) for _ in range(6)]
[x.start() for x in threads], [x.join() for x in threads]
until(lambda: "答 二" in talk(t))
check("六处同时推：每条只发一次", talk(t), ["慢 一", "答 慢 一", "二", "答 二"])

# ---- 打开对话时告诉页面哪几轮还在跑：已经结束的就别接回去
idle(t)   # 上一轮写完答复到真正收尾还有一小段，不等会把它也数进来
go.clear()
running = say(t, "慢 三")["run_id"]
check("在跑的列出来", conversations.ensure_conversation(t)["active_runs"], [running])
go.set()
idle(t)
check("结束了就没有；已删的对话是 None", (conversations.ensure_conversation(t)["active_runs"], conversations.ensure_conversation("没有")), ([], None))

# ---- 后台重启过：起了 run 却没了
t = new("重启")
lost = str(uuid.uuid4())
q("insert into queued_messages (id, thread_id, content, run_id, started_at) values (%s,%s,'\"丢了的\"','没有这一轮',now())", lost, t)
Q.pump(t)
check("刚起不久就查不到：先不动", len(Q.snapshot()[t]), 1)
q("update queued_messages set started_at=now() - interval '1 minute' where id=%s", lost)
Q.pump(t)
check("那一轮没了、消息也没进对话：重新发", until(lambda: talk(t) == ["丢了的", "答 丢了的"]))
idle(t)
q("delete from queued_messages where thread_id=%s", t)
q("insert into queued_messages (id, thread_id, content, run_id, started_at) values (%s,%s,'\"丢了的\"','没有这一轮',now() - interval '1 minute')", lost, t)
Q.pump(t)
check("那一轮没了、但消息已经在对话里：不重发", (talk(t), Q.snapshot().get(t)), (["丢了的", "答 丢了的"], None))

# ---- 页面直接发的也要过门
got = []


async def run(req):
    got.append(await req.json())
    return JSONResponse({})


app = Starlette(routes=[Route("/threads/{tid}/runs/stream", run, methods=["POST"])])
app.add_middleware(Q.SendWhenFree)
http = TestClient(app)
send = lambda tid, **m: http.post(f"/threads/{tid}/runs/stream", json={"input": {}, "checkpoint": {"checkpoint_id": "旧"}, **m})  # noqa: E731
NEW = {"metadata": {"send": "new"}}
check("空着：放行，接在最新位置后面，占着就不起", (send(t, **NEW).status_code, got.pop()), (200, {"input": {}, **NEW, "multitask_strategy": "reject"}))
t2 = new("挂卡")
say(t2, "要批 乙")
until(lambda: cards(t2)), idle(t2)
r = send(t2, **NEW)
check("挂着卡：不放行，叫页面去排队", (r.status_code, r.json()["error"], got), (409, "must_queue", []))
check("改旧消息、重新回答照旧", (send(t2).status_code, got.pop()["checkpoint"]), (200, {"checkpoint_id": "旧"}))
check("不存在的对话、空消息", (put("没有", "x")[1], Q.add(t, str(uuid.uuid4()), "", None)[1]), (404, 400))
put(t2, "删对话前排着的")
lg_client.request = lambda *a, **k: {}
conversations.delete_conversation(t2)
check("删对话：排着的一起删", q("select count(*) from queued_messages where thread_id=%s", t2), [(0,)])
print("失败", BAD, flush=True)
os._exit(bool(BAD))
