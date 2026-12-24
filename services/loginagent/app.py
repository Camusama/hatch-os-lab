#!/usr/bin/env python3
"""登录代理的教学版实现（仅用 Python 标准库），对照规格 6.2 的时序。

它是全系统唯一能从 authd 兑换到明文的组件：
  POST /fill {entry_id, origin} -> request-use -> redeem -> 填进模拟页面
调用方（agent / runtime）只收到 {filled, site, username_hint}。
明文不进响应、不进日志、不留在进程的长期状态里。
"""
import json
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AUTHD = "http://authd:8001"
# 真系统靠进程身份/mTLS 证明“我是登录代理”，这里用共享令牌是已声明的简化。
LOGIN_AGENT_TOKEN = os.environ.get("LOGIN_AGENT_TOKEN", "")


class UpstreamDenied(Exception):
    def __init__(self, code, body):
        super().__init__(code)
        self.code = code
        self.body = body


def call(path, obj=None):
    req = urllib.request.Request(
        AUTHD + path, data=json.dumps(obj).encode() if obj is not None else None,
        headers={"Content-Type": "application/json", "X-Login-Agent-Token": LOGIN_AGENT_TOKEN})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise UpstreamDenied(e.code, json.loads(e.read() or b"{}"))


def resolve(label, origin):
    """按标签找条目：只读 authd 使用面的公开列表（标签、打码账号、绑定 origin），
    不碰任何密文。返回 (entry_id, bound_origin)。"""
    entries = call("/entries")["entries"]
    candidates = [e for e in entries
                  if e["label"] == label and e["status"] == "active"]
    if origin:
        candidates = [e for e in candidates if e["bound_origin"] == origin]
    if not candidates:
        raise UpstreamDenied(404, {"error": "entry_not_found", "label": label})
    entry = candidates[0]
    return entry["id"], entry["bound_origin"]


def fill(entry_id, origin, label=None):
    if not entry_id:
        entry_id, origin = resolve(label, origin)
    grant = call("/request-use", {"entry_id": entry_id, "origin": origin, "op": "fill_login"})
    login = call("/redeem", {"use_token": grant["use_token"], "session": grant["session"]})
    # 模拟页面变量：真系统里这一步是往浏览器表单里注入值
    page = {"origin": origin, "username_field": login["username"],
            "password_field": login["password"]}
    filled = bool(page["username_field"] and page["password_field"])
    # receipt 是 authd 审计账里 use_redeemed 那条的哈希，调用方能拿它对账
    return {"filled": filled, "site": origin, "username_hint": login["username_hint"],
            "receipt": login.get("receipt")}
    # page / login 是局部变量，函数返回即释放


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

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"service": "loginagent", "ok": True})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/fill":
            self._json(404, {"error": "not found"})
            return
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            entry_id, origin, label = data.get("entry_id"), data.get("origin"), data.get("label")
            if not entry_id and not label:
                raise KeyError("entry_id or label")
            if entry_id and not origin:
                raise KeyError("origin")
        except (ValueError, KeyError, TypeError):
            self._json(400, {"error": "entry_id+origin, or label required"})
            return
        try:
            self._json(200, fill(entry_id, origin, label))
        except UpstreamDenied as d:
            self._json(d.code, d.body)  # authd 的拒绝只含类别，可以原样透传
        except Exception as e:
            # 只说类型：异常文本里可能带着上游响应的内容
            self._json(502, {"error": f"authd unavailable: {type(e).__name__}"})


if __name__ == "__main__":
    print("loginagent up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8008), H).serve_forever()
