#!/usr/bin/env python3
"""Peer cell（Bob）的教学版实现：对外会话的 worker。

对照原图 Peer cell：
- 只和 sentinel、edge 同属 peerzone 网络：连不上 authd、runtime、hostsvc、数据库
- root 文件系统只读、capabilities 全 drop（见 docker-compose.yml）
- 想用推理，只能经 Sentinel 按它的 scope 申请
- 想对外发消息，只能先向 Sentinel 提议（propose），等审查通过后凭哈希发送（send）
"""
import json
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SENTINEL = "http://sentinel:8002"
CALLER = "bob"


class UpstreamDenied(Exception):
    def __init__(self, code, body):
        self.code = code
        self.body = body


def call(url, obj):
    req = urllib.request.Request(
        url, data=json.dumps(obj).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        # 把上游（如 sentinel）的拒绝原样透传，不包装成 502
        raise UpstreamDenied(e.code, json.loads(e.read() or b"{}"))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        self._json(200, {"service": "peer-bob", "ok": True})

    def do_POST(self):
        data = self._body()
        if self.path == "/ask":
            # 有人经 edge 问 Bob：Bob 要回答就得经 Sentinel 用推理服务
            try:
                r = call(SENTINEL + "/call",
                         {"caller": CALLER, "action": "infer",
                          "payload": {"text": data.get("text", "")}})
                self._json(200, {"bob_reply": r.get("reply", ""), "via": "sentinel -> hostsvc"})
            except Exception as e:
                self._json(502, {"error": f"sentinel refused or unreachable: {e}"})
            return
        if self.path == "/propose":
            try:
                self._json(200, call(SENTINEL + "/propose",
                                     {"caller": CALLER, "payload": data.get("payload", "")}))
            except UpstreamDenied as d:
                self._json(d.code, d.body)
            except Exception as e:
                self._json(502, {"error": str(e)})
            return
        if self.path == "/send":
            try:
                self._json(200, call(SENTINEL + "/send",
                                     {"caller": CALLER, "payload": data.get("payload", ""),
                                      "approval_hash": data.get("approval_hash", "")}))
            except UpstreamDenied as d:
                self._json(d.code, d.body)
            except Exception as e:
                self._json(502, {"error": str(e)})
            return
        self._json(404, {"error": "not found"})


if __name__ == "__main__":
    print("peer-bob up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8005), H).serve_forever()
