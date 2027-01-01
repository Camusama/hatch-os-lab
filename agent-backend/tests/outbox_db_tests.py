#!/usr/bin/env python3
"""同伴消息的发件箱：核销与入箱同一事务，对方不在就重试，重试不会送出两份。
真的库、真的 sentinel / edge / 收方代码走 HTTP，只有 authd 是替身，不碰任何在用的服务。由 tests/run_db.sh 调用。"""
import faulthandler
import hashlib
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

faulthandler.dump_traceback_later(60, exit=True)
DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN, "只许对着本地一次性库跑"
os.environ.update(SENTINEL_PG_DSN=DSN, EDGE_DELIVER_TOKEN="d", PEER_NAME="alice")
import psycopg  # noqa: E402

SERVICES = pathlib.Path(__file__).resolve().parents[2] / "services"
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def q(sql, *a):
    with psycopg.connect(DSN, autocommit=True) as c:
        cur = c.execute(sql, a)
        return cur.fetchall() if cur.description else None


def load(service, module):
    for name in ("httpjson", "transport", "upstream"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(SERVICES / service))
    spec = importlib.util.spec_from_file_location(f"{service}_{module}", SERVICES / service / f"{module}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    sys.path.pop(0)
    return loaded


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"


_makedirs = os.makedirs
os.makedirs = lambda p, *a, **k: None if str(p).startswith("/state") else _makedirs(p, *a, **k)
S = load("sentinel", "app")
store, outbox = S.approval_store, S.outbox
runtime, peer, edge = load("runtime", "app"), load("peer", "app"), load("edge", "app")
os.makedirs = _makedirs
S.policy_store.refresh()
box = tempfile.mkdtemp()
peer.RECEIVED = os.path.join(box, "received.log")
kept = []   # 收件箱真正怎么写进家目录，在 hatchos_disk_tests.py
runtime.homelog.append, runtime.homelog.read = lambda name, obj: kept.append(obj), lambda name: list(kept)
runtime.call = lambda url, obj, timeout=10: {"valid": True}
peer.proof_is_valid = lambda *a: True
edge.sign = lambda *a: "proof"
edge.RUNTIME, edge.PEERS["alice"] = serve(runtime.Handler), serve(peer.Handler)
outbox.forward.EDGE = serve(edge.Handler)
inbox, received = lambda: [m["payload"] for m in runtime.homelog.read("inbox.log")], lambda: [m["payload"] for m in peer.read_received()]
real_edge = outbox.forward.EDGE


def approved(text, to="user"):
    """主人批过的一条，核销并入箱。"""
    digest = hashlib.sha256(text.encode()).hexdigest()
    store.register(digest, text, "approve", to, None, "human")
    return store.spend(digest, "bob", to, text)


def row(mid): return q("select attempts, delivered_at is not null, failed_at is not null, last_error from outbox where id=%s", mid)[0]
def due(mid): q("update outbox set next_try_at = now() where id=%s", mid)


# ---- 正常
ok, mid = approved("早")
check("核销成功就有了消息编号", (ok, len(mid)), ("ok", 36))
check("投一次就到，记下送达", (bool(outbox.deliver(mid)), inbox(), row(mid)[:3]), (True, ["早"], (1, True, False)))
check("送到了的不会再投", (outbox.deliver(mid), inbox()), (None, ["早"]))
digest = hashlib.sha256("早".encode()).hexdigest()
check("批文只用一次：再核销没有，也不多出一封", (store.spend(digest, "bob", "user", "早"), q("select count(*) from outbox")), (("none", None), [(1,)]))

# ---- 同一事务
put, digest = outbox.put, hashlib.sha256("存不下".encode()).hexdigest()
store.register(digest, "存不下", "approve", "user", None, "human")
outbox.put = lambda *a: 1 / 0
try:
    store.spend(digest, "bob", "user", "存不下")
except ZeroDivisionError:
    pass
outbox.put = put
check("入箱失败，批文也没用掉", (q("select used from approvals where hash=%s", digest), store.spend(digest, "bob", "user", "存不下")[0]), ([(False,)], "ok"))
q("delete from outbox where payload='存不下'")

# ---- 对方不在：留着，之后补送
outbox.forward.EDGE = "http://127.0.0.1:9"
_, mid = approved("你在吗", "alice")
check("连不上：没送到，留在发件箱，写着原因", (outbox.deliver(mid), received(), row(mid)[:3], bool(row(mid)[3])), (None, [], (1, False, False), True))
check("没到时间不重试", (outbox.retry_due(lambda e: None), row(mid)[0])[1], 1)
due(mid), outbox.retry_due(lambda e: None), due(mid), outbox.retry_due(lambda e: None)
wait = q("select extract(epoch from next_try_at - now()) from outbox where id=%s", mid)[0][0]
check("间隔翻倍（5、10、20 秒）", (row(mid)[0], 15 < wait <= 20), (3, True))
outbox.forward.EDGE, trail = real_edge, []
due(mid), outbox.retry_due(trail.append)
check("对方回来了：后台补送到，记进审计", (received(), row(mid)[1], trail[0]["verdict"]), (["你在吗"], True, "delivered"))


# ---- 对方收下了，回执却丢了：重试不能变成两份
class LosesReceipt(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        urllib.request.urlopen(urllib.request.Request(real_edge + self.path, data=body, headers={"X-Deliver-Token": "d"})).read()
        self.connection.close()   # 收方已经落盘，这边没等到回话

    def log_message(self, *a): ...


for to, box_of in (("user", inbox), ("alice", received)):
    outbox.forward.EDGE = serve(LosesReceipt)
    _, mid = approved("只能有一份", to)
    n = len(box_of())
    lost = outbox.deliver(mid)
    outbox.forward.EDGE = real_edge
    due(mid), outbox.retry_due(lambda e: None)
    check(f"{to}：回执丢了会再投，收方按编号认出来，只记一份", (lost, row(mid)[:2], box_of()[n:]), (None, (2, True), ["只能有一份"]))
target = edge.RUNTIME + "/inbox"
send = lambda mid: json.loads(urllib.request.urlopen(urllib.request.Request(target, data=json.dumps({"payload": "同时", "message_id": mid}).encode())).read())  # noqa: E731
hits = []
threads = [threading.Thread(target=lambda: hits.append(send("m1")["duplicate"])) for _ in range(8)]
[t.start() for t in threads], [t.join() for t in threads]
check("同一条同时来八次也只记一份", (sorted(hits), inbox().count("同时")), ([False] + [True] * 7, 1))
send("m2")
check("内容一样、编号不同的是两条", inbox().count("同时"), 2)

# ---- 两处同时投同一条，只有一处真的发
_, mid = approved("抢着投")
got = []
threads = [threading.Thread(target=lambda: got.append(bool(outbox.deliver(mid)))) for _ in range(6)]
[t.start() for t in threads], [t.join() for t in threads]
check("六处同时投同一条：只投一次", (sum(got), row(mid)[0]), (1, 1))

# ---- 不再试
_, mid = approved("过期的")
q("update outbox set expires_at = now() - interval '1 second' where id=%s", mid)
check("过了一天没送到：作罢，不送", (outbox.deliver(mid), "过期的" in inbox(), row(mid)[2]), (None, False, True))
_, mid = approved("断开后的")
q("update connections set status='revoked' where alias='bob-link'")
S.policy_store.refresh()
check("发送方的连接断开了：批过的也不替它送", (outbox.deliver(mid), "断开后的" in inbox(), row(mid)[2]), (None, False, True))
q("update connections set status='active' where alias='bob-link'")
S.policy_store.refresh()
_, mid = approved("上一代批的")
q("update connections set generation = 2 where alias='bob-link'")   # 结束又重新邀请，赶在下一次重试之前
check("关系换了一代：上一代排着队的不再送", (outbox.deliver(mid), "上一代批的" in inbox(), row(mid)[2:]), (None, False, (True, "这条是上一段连接里批的")))
_, mid = approved("这一代批的")
check("新一代批的照常送", (bool(outbox.deliver(mid)), "这一代批的" in inbox()), (True, True))
_, mid = approved("记代次之前就在排的")
q("update outbox set sender_generation = null where id=%s", mid)
check("没记代次的老消息照常送", bool(outbox.deliver(mid)))
q("update connections set generation = 1 where alias='bob-link'")

# ---- 小模型这次扣下、下次可能放行：扣下过的就一直扣着，只有人能改
S.CALLER_TOKENS.update({"bob": "tok", "main-agent": "me"})
S.audit, S.from_sandbox = lambda e: None, lambda ip: False
sentinel = serve(S.Handler)


def post(path, body, token="tok"):
    r = urllib.request.Request(sentinel + path, headers={"X-Caller-Token": token}, data=json.dumps(body).encode())
    return json.loads(urllib.request.urlopen(r).read())


verdict, review = ["held"], S.forward.call_once
S.forward.call_once = lambda url, obj, timeout, headers=None: {"decision": verdict[0], "reason": "r"} if url.endswith("/review") else review(url, obj, timeout, headers)
text = "模型拿不准的"
digest = hashlib.sha256(text.encode()).hexdigest()
decide = lambda d: post("/human-decision", {"payload": text, "hash": digest, "decision": d}, "me")  # noqa: E731
first, verdict[0] = post("/propose", {"payload": text})["decision"], "approved"
check("扣下之后重跑，模型改口也还是扣下", (first, post("/propose", {"payload": text})["decision"]), ("held", "held"))
decide("reject")
check("主人拒绝过的，模型不能放行", post("/propose", {"payload": text})["decision"], "held")
decide("approve")
verdict[0] = "held"
post("/propose", {"payload": text})
check("主人刚批、还没发出去的，不被后来的扣下冲掉", store.spend(digest, "bob", "user", text)[0], "ok")
q("delete from outbox where payload=%s", text)
verdict[0] = "approved"
check("没扣过的照常由审查放行", post("/propose", {"payload": "晚上见"})["decision"], "approved")
S.forward.call_once = review

# ---- 走一遍 /send：没送到时照实说，后台线程自己补上
digest = hashlib.sha256("全程".encode()).hexdigest()
store.register(digest, "全程", "approve", "user", None, "human")
outbox.forward.EDGE = "http://127.0.0.1:9"
said = post("/send", {"payload": "全程", "approval_hash": digest})
check("/send：没送到就说在排着", (said["delivered"], said["queued"], said["receipt"]), (False, True, None))
outbox.forward.EDGE, outbox.POLL_S = real_edge, 0.1
due(said["message_id"]), outbox.start(lambda e: None)
end = time.time() + 5
while "全程" not in inbox() and time.time() < end:
    time.sleep(0.05)
check("后台线程自己补送到，只有一份", inbox().count("全程"), 1)
print("失败", BAD, flush=True)
os._exit(bool(BAD))
