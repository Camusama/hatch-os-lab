#!/usr/bin/env python3
"""同伴加密通道：edge 的提问端对着真的 peer 服务走 HTTP，只有 authd 和推理是替身。不连任何真服务：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/transport_tests.py
"""
import importlib.util
import json
import os
import pathlib
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

SERVICES = pathlib.Path(__file__).resolve().parents[2] / "services"
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def load(service, module):
    """各服务都有同名的 transport / httpjson，各装各的。"""
    for name in ("httpjson", "transport", "upstream"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(SERVICES / service))
    spec = importlib.util.spec_from_file_location(f"{service}_{module}", SERVICES / service / f"{module}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    sys.path.pop(0)
    return loaded


os.environ.update(PEER_NAME="bob", PEER_REQUIRE_TRANSPORT="1")
peer, edge = load("peer", "app"), load("edge", "peer_session")
server = ThreadingHTTPServer(("127.0.0.1", 0), peer.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
edge.PEERS["bob"] = f"http://127.0.0.1:{server.server_port}"

used = []          # (哪一端, 密钥, 序号)
hellos = []
answering = [lambda text: f"答{text}"]


def ask_sentinel(path, obj):
    if obj["action"] == "infer":
        return {"reply": answering[0](obj["payload"]["text"])}
    if obj["action"] == "verify_ticket":
        hellos.append(1)
    return {"valid": True}


def recording(side, encrypt):
    return lambda key, seq, plain: used.append((side, key, seq)) or encrypt(key, seq, plain)


peer.ask_sentinel = ask_sentinel
edge.sign = lambda payload, connection: "proof"
edge._get_ticket = lambda connection: {"ticket": "t", "exp": 0, "nonce": "n", "generation": 1}
edge.AUTHD = "authd"
forge = peer.transport.aead_encrypt      # 测试自己伪造帧用，不记账
peer.transport.aead_encrypt = recording("答", peer.transport.aead_encrypt)
edge.transport.aead_encrypt = recording("问", edge.transport.aead_encrypt)


real_http = edge.call
real_call = edge.call = lambda url, obj=None, **k: ({"generation": 1} if url == "authd/generation"
                                                    else real_http(url, obj, **k))


def say(text):
    return edge.ask("bob", text)["bob_reply"]


def never_reused():
    return len({(key, seq) for _side, key, seq in used}) == len(used)


check("连问三句都答对，只握手一次", ([say(str(i)) for i in range(3)], len(hellos)), (["答0", "答1", "答2"], 1))
check("两个方向的密钥不同，序号各从 0 数", (
    len({k for s, k, _ in used if s == "问"} & {k for s, k, _ in used if s == "答"}),
    [q for s, _, q in used if s == "问"], [q for s, _, q in used if s == "答"]), (0, [0, 1, 2], [0, 1, 2]))

# ---- 同时问
answering[0] = lambda text: time.sleep(0.02) or f"答{text}"
with ThreadPoolExecutor(16) as pool:
    got = list(pool.map(say, [str(i) for i in range(40)]))
check("16 路同时问 40 句：各得各的答案，没有重新握手", (got, len(hellos)), ([f"答{i}" for i in range(40)], 1))
check("没有一把密钥的同一个序号用过两次", never_reused())

# ---- 重放
session = edge._sessions["bob"]
frame = edge.transport.aead_encrypt(session["ask_key"], session["seq"], b'{"text": "x"}')
session["seq"] += 1
session["rseq"] += 1


def post(body):
    req = urllib.request.Request(edge.PEERS["bob"] + "/transport/msg", data=json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


same = {"session_id": session["session_id"], "frame": frame}
with ThreadPoolExecutor(8) as pool:
    codes = sorted(pool.map(lambda _: post(same), range(8)))
check("同一帧同时送来 8 次：只收一次", codes, [200] + [403] * 7)
check("把对方的回答原样当问题送回去：密钥不同，解不开", post({"session_id": session["session_id"],
      "frame": forge(session["reply_key"], session["seq"], b'{"text": "x"}')}), 403)
check("之后照常", say("a"), "答a")

# ---- 失败就丢会话
broken = []


def flaky(url, obj=None, **k):
    if broken and url.endswith("/msg"):
        real_call(url, obj, **k)      # peer 收到也答了，回来的路上断了
        raise broken.pop()
    return real_call(url, obj, **k)


edge.call = flaky
n = len(hellos)
broken.append(TimeoutError("超时"))
try:
    say("b")
    failed = False
except TimeoutError:
    failed = True
check("发送超时：如实报错，会话丢掉", (failed, "bob" in edge._sessions), (True, False))
check("下一句重新握手，照常答", (say("c"), len(hellos)), ("答c", n + 1))
broken.append(ConnectionResetError("断了"))
check("连接断开：换新会话重试一次", (say("d"), len(hellos)), ("答d", n + 2))
peer.SESSIONS.clear()
check("peer 重启过、会话没了：重新握手", (say("e"), len(hellos)), ("答e", n + 3))
answering[0] = lambda text: 1 / 0
try:
    say("f")
    code = 200
except edge.UpstreamDenied as denied:
    code = denied.code
answering[0] = lambda text: f"答{text}"
check("peer 那边推理失败：502，会话丢掉，下一句照常", (code, say("g")), (502, "答g"))
check("这一路下来仍没有重用过序号", never_reused())

edge.BUSY_WAIT_S = 0.05
edge._locks["bob"].acquire()
try:
    say("h")
except edge.UpstreamDenied as denied:
    code = denied.code
edge._locks["bob"].release()
check("前一句一直没答完：不无限等，回 503", code, 503)

print("失败", BAD, flush=True)
os._exit(bool(BAD))
