#!/usr/bin/env python3
"""编排层取数的离线测试：不出网，不连 PG / 模型；碰到 VM 就算失败。
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/fetch_tests.py
"""
import os
import socket
import sys

for k in ("DATABASE_URL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "FETCH_ALLOW"):
    os.environ.pop(k, None)
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull   # 别把模拟动作写进真的事件日志
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from integrations import fetch as F  # noqa: E402
from integrations.hatchos import edge_client
from agent.compute import cells  # noqa: E402
from agent.policy import gate  # noqa: E402
from agent.tools import home as G, registry  # noqa: E402,F401

BAD, vm, sent = 0, [], []
cells.ensure_awake = lambda *a, **k: vm.append(a) or "不许叫醒"
edge_client.request = lambda *a, **k: vm.append(a) or {"error": "不许碰"}
gate.exec_gate = lambda *a, **k: None
OK = "https://api.open-meteo.com/v1/forecast?latitude=1&current=temperature_2m,weather_code"


def check(name, ok, detail=""):
    global BAD
    BAD += not ok
    print(("PASS  " if ok else "FAIL  ") + name + (f"  —— {detail}" if detail and not ok else ""))


def dns(*ips):
    socket.getaddrinfo = lambda *a, **k: [(2, 1, 6, "", (ip, 443)) for ip in ips]


class Resp:
    def __init__(self, status=200, body=b'{"t": 5.4}', ctype="application/json; charset=utf-8"):
        self.status, self.body, self.ctype = status, body, ctype

    def read(self, n):
        return self.body[:n]

    def getheader(self, k):
        return self.ctype if k == "Content-Type" else "http://127.0.0.1/"


def serve(resp):
    class Conn:
        def __init__(self, host, ip):
            self.at = (host, ip)

        def request(self, method, target, headers):
            if isinstance(resp, Exception):
                raise resp
            sent.append((self.at, method, target, headers))

        def getresponse(self):
            return resp

        def close(self):
            pass
    F._PinnedHTTPS = Conn


def get(url=OK):
    return G.fetch_url.invoke({"url": url})


dns("51.81.167.44")
serve(Resp())
out = get()
check("取到：原文一字不改", out.startswith("已取到（") and out.split("\n", 1)[1] == '{"t": 5.4}', out)
check("连的是检查过的 IP，只发 GET", sent[0][0] == ("api.open-meteo.com", "51.81.167.44") and sent[0][1] == "GET", str(sent))
check("网址参数原样送出", sent[0][2] == OK.split(".com", 1)[1], sent[0][2])
check("不带凭证", not {"authorization", "cookie"} & {k.lower() for k in sent[0][3]})

n = len(sent)
for name, url in {
    "名单外的网站": "https://example.com/", "本机": "https://127.0.0.1/", "本机服务": "http://localhost:18083/read",
    "http": "http://api.open-meteo.com/", "别的端口": "https://api.open-meteo.com:8443/",
    "带账号": "https://a:b@api.open-meteo.com/", "拿白名单域名当前缀": "https://api.open-meteo.com.evil.com/",
    "file": "file:///etc/passwd", "坏网址": "https://[::1", "坏端口": "https://api.open-meteo.com:x/",
}.items():
    out = get(url)
    check(f"拒绝：{name}", out.startswith("没有取到："), out)
for ips in (["192.168.1.5"], ["127.0.0.1"], ["169.254.169.254"], ["51.81.167.44", "10.0.0.2"], ["::1"]):
    dns(*ips)
    check(f"域名解析到 {ips} → 拒绝", "非公网" in get())
check("以上都没有发出请求", len(sent) == n)

dns("51.81.167.44")
for name, resp in {"跳转不跟": Resp(302), "对方报错": Resp(500, b"boom"), "超大": Resp(body=b"1" * (F.MAX_BYTES + 1)),
                   "不是文本": Resp(ctype="image/png"), "超时": TimeoutError("timed out")}.items():
    serve(resp)
    out = get()
    check(f"算失败：{name}", out.startswith("没有取到："), out)

serve(Resp())
gate.exec_gate = lambda action, content, effect: f"拦下 {action} {content}"
n = len(sent)
check("审批闸门拦下就不发请求", get() == f"拦下 fetch_url {OK}" and len(sent) == n)
check("全程没有碰 VM", not vm, str(vm))
sys.exit(1 if BAD else 0)
