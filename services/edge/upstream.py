"""edge 身后的各个服务：地址，以及怎么调它们。"""
import json
import os
import urllib.error
import urllib.request

AUTHD = "http://authd:8001"
RUNTIME = "http://runtime-cell:8004"
SENTINEL = "http://sentinel:8002"
LOGINAGENT = "http://loginagent:8008"
MEMORY = "http://memory:8010"
PEERS = {"bob": "http://peer-bob:8005", "alice": "http://peer-alice:8005",
         "carol": "http://peer-carol:8005"}   # carol 是内部测试同伴，平时不起
# edge 自己的身份口令：sentinel 只认口令，不看请求体里自报的 caller。
# 验过主 agent 口令的请求才会带着它转过去，所以这把口令在 sentinel 那边就是 main-agent。
SENTINEL_TOKEN = os.environ.get("SENTINEL_TOKEN_EDGE", "")


class UpstreamDenied(Exception):
    """上游明确回了错误状态码（不是连不上）。"""

    def __init__(self, code, body):
        self.code = code
        self.body = body


def call(url, obj=None, timeout=10, headers=None):
    try:
        req = urllib.request.Request(
            url, data=None if obj is None else json.dumps(obj).encode(),
            headers={"Content-Type": "application/json", **(headers or {})})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise UpstreamDenied(e.code, json.loads(e.read() or b"{}")) from e


def ask_sentinel(path, obj=None, timeout=10):
    return call(SENTINEL + path, obj, timeout, {"X-Caller-Token": SENTINEL_TOKEN})


def sign(payload, connection):
    """请 authd 用这条连接的钥匙签名，返回证明。"""
    return call(AUTHD + "/sign", {"payload": payload, "connection": connection})["proof"]
