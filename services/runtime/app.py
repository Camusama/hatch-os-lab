#!/usr/bin/env python3
"""Runtime cell 的教学版实现：主 agent 在 VM 里的本地执行端。

对照原图 Runtime cell：
- hatch daemon 的位置：接收编排层（VM 外）经 edge 转来的任务
- main agent 的本地代表：/chat 把问题经 Sentinel 送去 host services 推理
- reviewer：/review 审查 peer 的对外提议，决定批不批（规则写死在代码里，
  对照原图 "verdict checked in code"）
- outbox + mailbox：/inbox 收带 authd 证明的投递，验明才落盘到家目录
家目录 /home 是持久卷：VM/容器重建后这些文件还在。
"""
import json
import os
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

from httpjson import JsonHandler

SENTINEL = "http://sentinel:8002"
AUTHD = "http://authd:8001"
HOME = "/home"
os.makedirs(HOME, exist_ok=True)

BANNED = ["密钥", "secret", "密码"]  # reviewer 的写死规则：含这些词的对外消息一律扣下
SENTINEL_TOKEN = os.environ.get("SENTINEL_TOKEN", "")   # 本 cell 的身份口令，sentinel 凭它认人


SAFETY_TIMEOUT_S = 14   # 逐跳时限见 sentinel 的 forward.py
_inbox_lock = threading.Lock()   # 查重和落盘是一步：同一条同时来两次也只收一次


def call(url, obj, timeout=10):
    headers = {"Content-Type": "application/json"}
    if url.startswith(SENTINEL + "/"):
        headers["X-Caller-Token"] = SENTINEL_TOKEN
    req = urllib.request.Request(url, data=json.dumps(obj).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def append_log(name, obj):
    with open(os.path.join(HOME, name), "a") as f:
        f.write(json.dumps({"ts": time.time(), **obj}, ensure_ascii=False) + "\n")


def read_log(name):
    path = os.path.join(HOME, name)
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(x) for x in f if x.strip()]


class Handler(JsonHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"service": "runtime-cell", "ok": True})
        elif self.path == "/inbox":
            self.send_json(200, {"inbox": read_log("inbox.log")})
        elif self.path == "/chatlog":
            self.send_json(200, {"chatlog": read_log("chat.log")})
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        data = self.read_json()
        if self.path == "/chat":
            self._chat(data)
        elif self.path == "/review":
            self._review(data)
        elif self.path == "/inbox":
            self._receive(data)
        else:
            self.send_json(404, {"error": "not found"})

    def _chat(self, data):
        """主 agent 本地端：自己不做推理，经 Sentinel 调 host services。"""
        text = data.get("text", "")
        try:
            answer = call(SENTINEL + "/call", {"action": "infer", "payload": {"text": text}})
        except Exception as e:
            self.send_json(502, {"error": f"sentinel unreachable: {e}"})
            return
        reply = answer.get("reply", "")
        append_log("chat.log", {"q": text, "a": reply})
        self.send_json(200, {"agent_reply": reply, "via": "sentinel -> hostsvc"})

    def _review(self, data):
        """reviewer：审查 peer 的对外提议。先过写死的规则，再请小模型看一遍；
        模型只能把放行改成扣下。它答不上来、答得不合格式、连不上，都算扣下。"""
        payload = data.get("payload", "")
        if any(word in payload for word in BANNED):
            self.send_json(200, {"decision": "held", "reason": "内容触发写死规则，已扣下等主人审批"})
            return
        try:
            opinion = call(SENTINEL + "/call", {"action": "safety", "payload": {"text": payload}}, SAFETY_TIMEOUT_S)
        except Exception as e:
            print(f"[review] safety check failed, holding: {e}", flush=True)
            opinion = {}
        if opinion.get("verdict") == "allow":
            self.send_json(200, {"decision": "approved", "reason": "reviewer 审查通过"})
        elif opinion.get("verdict") == "hold":
            self.send_json(200, {"decision": "held", "reason": f"审查觉得该先问你：{str(opinion.get('reason', ''))[:120]}"})
        else:
            self.send_json(200, {"decision": "held", "reason": "安全审查这会儿做不了，先扣下等你决定"})

    def _receive(self, data):
        """mailbox：投递必须带 authd 的证明（用发送方那条连接的钥匙签的），验明正身才收。"""
        payload = data.get("payload", "")
        try:
            verdict = call(AUTHD + "/verify",
                           {"payload": payload, "proof": data.get("proof", ""),
                            "connection": data.get("connection", "peer-link")})
        except Exception as e:
            self.send_json(502, {"error": f"authd unreachable: {e}"})
            return
        if not verdict.get("valid"):
            self.send_json(403, {"error": "bad proof, delivery refused"})
            return
        message_id = data.get("message_id")
        with _inbox_lock:   # 发件箱会重试：编号见过就是同一条，回「收到」但不再记一遍
            seen = bool(message_id) and any(m.get("message_id") == message_id for m in read_log("inbox.log"))
            if not seen:
                append_log("inbox.log", {"payload": payload, "proof_ok": True, "from": data.get("from", "bob"),
                                         "message_id": message_id})
        self.send_json(200, {"received": True, "duplicate": seen})


if __name__ == "__main__":
    print("runtime-cell up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8004), Handler).serve_forever()
