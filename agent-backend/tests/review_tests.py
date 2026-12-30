#!/usr/bin/env python3
"""同伴消息的审查：写死的规则在前，小模型只能把放行改成扣下，没有明确结论一律扣下。
真的 runtime、sentinel、hostsvc 代码串起来走 HTTP，只有模型是替身：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/review_tests.py
"""
import importlib.util
import json
import os
import pathlib
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SERVICES = pathlib.Path(__file__).resolve().parents[2] / "services"
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def load(service):
    for name in ("httpjson", "storage", "forward"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(SERVICES / service))
    spec = importlib.util.spec_from_file_location(f"{service}_app", SERVICES / service / "app.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    sys.path.pop(0)
    return loaded


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"


model = {"says": '{"verdict": "allow", "reason": ""}', "asked": [], "code": 200}


class Model(BaseHTTPRequestHandler):
    def do_POST(self):
        model["asked"].append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(model["code"])
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": {"content": model["says"]}}]}).encode())

    def log_message(self, *a): ...


os.environ.update(SENTINEL_TOKEN="r", SENTINEL_TOKEN_RUNTIME="r", LLM_BASE_URL=serve(Model), LLM_API_KEY="k")
_makedirs = os.makedirs
os.makedirs = lambda p, *a, **k: None if str(p).startswith(("/state", "/home")) else _makedirs(p, *a, **k)
hostsvc, runtime, S = load("hostsvc"), load("runtime"), load("sentinel")
os.makedirs = _makedirs
trail = []
S.audit, S.from_sandbox = trail.append, lambda ip: False
S.policy_store.CURRENT["levels_at"] = time.monotonic()
S.forward.HOSTSVC, runtime.SENTINEL = serve(hostsvc.Handler), serve(S.Handler)
reviewer = serve(runtime.Handler)


def review(text):
    r = urllib.request.Request(reviewer + "/review", data=json.dumps({"payload": text}).encode())
    return json.loads(urllib.request.urlopen(r, timeout=10).read())


check("普通消息、模型说可以：放行", review("明天三点开会")["decision"], "approved")
check("审查请求经 sentinel 裁决并留下审计", (trail[-1]["caller"], trail[-1]["action"], trail[-1]["verdict"]), ("runtime", "safety", "ALLOW"))
check("被审的内容只放在用户那一段，不混进规矩里", ["明天三点" in m["content"] for m in model["asked"][-1]["messages"]], [False, True])
n = len(model["asked"])
check("敏感词是硬规则：模型说可以也扣下，而且不用问它", (review("我的密码是 1")["decision"], len(model["asked"])), ("held", n))
model["says"] = '好的：{"verdict": "hold", "reason": "透露了住址"}'
got = review("我家在中山路 1 号")
check("模型说扣下：扣下，带上理由", (got["decision"], "透露了住址" in got["reason"]), ("held", True))
for name, says in (("胡说", "我觉得没问题"), ("空的", ""), ("乱写的结论", '{"verdict": "yes"}'), ("大写", '{"verdict": "ALLOW"}'), ("没有结论", '{"ok": true}'), ("不是对象", "[1]"), ("半截", '{"verdict": "allow"')):
    model["says"] = says
    check(f"模型答得不合格式（{name}）：扣下", review("你好")["decision"], "held")
model.update(says='{"verdict": "allow"}', code=500)
check("网关报错：扣下", review("你好")["decision"], "held")
model["code"], hostsvc.LLM_BASE_URL = 200, "http://127.0.0.1:9"
check("网关连不上：扣下", review("你好")["decision"], "held")
hostsvc.LLM_BASE_URL = ""
check("没配模型：扣下", review("你好")["decision"], "held")
runtime.SENTINEL = "http://127.0.0.1:9"
check("sentinel 连不上：扣下，写明原因", review("你好"), {"decision": "held", "reason": "安全审查这会儿做不了，先扣下等你决定"})
F = S.forward
peer_src, edge_src = ((SERVICES / s / "app.py").read_text() for s in ("peer", "edge"))
hop = lambda src, name: int(src.split(name + " = ")[1].split()[0])  # noqa: E731
orch = hop((SERVICES.parent / "agent-backend/src/agent/tools/peers.py").read_text(), "PEER_TIMEOUT_S")
chain = [hostsvc.MODEL_TIMEOUT_S, F.SAFETY_TIMEOUT_S, runtime.SAFETY_TIMEOUT_S, F.REVIEW_TIMEOUT_S, hop(peer_src, "SENTINEL_TIMEOUT_S"), hop(edge_src, "PEER_TIMEOUT_S"), orch]
check("逐跳时限由内到外放宽", (chain == sorted(set(chain)), F.DELIVER_TIMEOUT_S < chain[4]), (True, True))
print("失败", BAD, flush=True)
os._exit(bool(BAD))
