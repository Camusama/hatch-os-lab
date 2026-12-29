#!/usr/bin/env python3
"""Peer cell 的教学版实现：对外会话的 worker。同一份代码跑出 Bob 和 Alice
两个 cell，身份由环境变量 PEER_NAME 决定，各自的 scope 与连接钥匙都不同。

对照原图 Peer cell：
- 只和 sentinel、edge 同属自己的 peerzone 网络：连不上 authd、runtime、
  hostsvc、数据库，也连不上另一个 peer（peer 之间不直连）
- root 文件系统只读、capabilities 全 drop（见 docker-compose.yml）
- 想用推理，只能经 Sentinel 按它的 scope 申请
- 想对外发消息，只能先向 Sentinel 提议（propose），等审查通过后凭哈希发送（send）
- 收到别的 peer 经中转来的消息时，本地没有 authd 可问，只能请 Sentinel
  转问 authd 验明证明，验过才落盘到自己的 share 卷
"""
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import transport

SENTINEL = "http://sentinel:8002"
NAME = os.environ.get("PEER_NAME", "bob")
CONNECTION = f"{NAME}-link"
REQUIRE_TRANSPORT = os.environ.get("PEER_REQUIRE_TRANSPORT") == "1"
MAIL = "/mail"  # 自己的信箱卷（可写）；/share 是主人共享给它的文件，只读
RECEIVED = os.path.join(MAIL, "received.log")
SESSIONS = {}  # session_id -> {"key": bytes, "expect_seq": int, "reply_seq": int}


class UpstreamDenied(Exception):
    def __init__(self, code, body):
        self.code = code
        self.body = body


SENTINEL_TOKEN = os.environ.get("SENTINEL_TOKEN", "")   # 本 cell 的身份口令，sentinel 凭它认人


def call(url, obj):
    headers = {"Content-Type": "application/json"}
    if url.startswith(SENTINEL + "/"):
        headers["X-Caller-Token"] = SENTINEL_TOKEN
    req = urllib.request.Request(url, data=json.dumps(obj).encode(), headers=headers)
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
        if self.path == "/received":
            items = []
            if os.path.exists(RECEIVED):
                with open(RECEIVED) as f:
                    items = [json.loads(x) for x in f if x.strip()]
            self._json(200, {"peer": NAME, "received": items})
            return
        self._json(200, {"service": f"peer-{NAME}", "ok": True})

    def _silence(self):
        # 对未知连接/无效证明的请求不回任何字节、直接关连接（原图的“静默”）
        self.close_connection = True
        try:
            self.connection.close()
        except OSError:
            pass

    def _infer(self, text):
        r = call(SENTINEL + "/call",
                 {"action": "infer", "payload": {"text": text}})
        return r.get("reply", "")

    def _sentinel_verify(self, action, payload):
        r = call(SENTINEL + "/call", {"action": action, "payload": payload})
        return bool(r.get("valid"))

    def do_POST(self):
        data = self._body()
        if self.path == "/transport/hello":
            # Peer Transport 握手：先验票（authd 签发、5 分钟），再验转录证明；
            # 连接名对不上或任一验证不过，一律静默——不给试探者任何信息
            if data.get("connection") != CONNECTION:
                self._silence()
                return
            try:
                if not self._sentinel_verify("verify_ticket",
                                             {"connection": CONNECTION,
                                              "ticket": data.get("ticket", ""),
                                              "exp": data.get("exp", 0),
                                              "nonce": data.get("tnonce", "")}):
                    self._silence()
                    return
                sign_input = f"{CONNECTION}|{data.get('e_pub')}|{data.get('nonce_i')}"
                if not self._sentinel_verify("verify_proof",
                                             {"payload": sign_input,
                                              "proof": data.get("proof", ""),
                                              "connection": CONNECTION}):
                    self._silence()
                    return
            except Exception:
                self._silence()
                return
            priv, pub = transport.new_ephemeral()
            nonce_r = transport.new_nonce()
            shared = transport.shared_bytes(priv, data["e_pub"])
            tid = transport.transcript_of(CONNECTION, data["e_pub"],
                                          data["nonce_i"], pub, nonce_r)
            key = transport.hkdf(shared, tid.encode())
            session_id = tid[:16]
            SESSIONS[session_id] = {"key": key, "expect_seq": 0, "reply_seq": 0}
            mac = hmac.new(key, ("resp|" + session_id).encode(), hashlib.sha256).hexdigest()
            self._json(200, {"e_pub": pub, "nonce_r": nonce_r,
                             "session_id": session_id, "mac": mac})
            return
        if self.path == "/transport/msg":
            sess = SESSIONS.get(data.get("session_id", ""))
            if sess is None:
                self._silence()
                return
            frame = data.get("frame", {})
            if int(frame.get("seq", -1)) != sess["expect_seq"]:
                self._json(403, {"error": "sequence mismatch (replay?)"})
                return
            try:
                plain = transport.aead_decrypt(sess["key"], frame)
                payload = json.loads(plain)
            except Exception:
                self._json(403, {"error": "frame authentication failed"})
                return
            sess["expect_seq"] += 1
            try:
                reply = self._infer(payload.get("text", ""))
            except Exception as e:
                self._json(502, {"error": f"sentinel refused or unreachable: {e}"})
                return
            out = transport.aead_encrypt(
                sess["key"], sess["reply_seq"],
                json.dumps({"reply": reply}, ensure_ascii=False).encode())
            sess["reply_seq"] += 1
            self._json(200, {"frame": out})
            return
        if self.path == "/ask":
            if REQUIRE_TRANSPORT:
                self._json(403, {"error": "transport required: use /transport/hello + /transport/msg"})
                return
            # 有人经 edge 问这个 peer：要回答就得经 Sentinel 用推理服务
            try:
                self._json(200, {f"{NAME}_reply": self._infer(data.get("text", "")),
                                 "via": "sentinel -> hostsvc"})
            except Exception as e:
                self._json(502, {"error": f"sentinel refused or unreachable: {e}"})
            return
        if self.path == "/propose":
            try:
                self._json(200, call(SENTINEL + "/propose",
                                     {"payload": data.get("payload", ""),
                                      "to": data.get("to", "user")}))
            except UpstreamDenied as d:
                self._json(d.code, d.body)
            except Exception as e:
                self._json(502, {"error": str(e)})
            return
        if self.path == "/send":
            try:
                self._json(200, call(SENTINEL + "/send",
                                     {"payload": data.get("payload", ""),
                                      "approval_hash": data.get("approval_hash", ""),
                                      "to": data.get("to", "user")}))
            except UpstreamDenied as d:
                self._json(d.code, d.body)
            except Exception as e:
                self._json(502, {"error": str(e)})
            return
        if self.path == "/deliver":
            # 另一个 peer 经 edge 中转来的消息：先请 Sentinel 向 authd 验明证明
            payload, proof, sender = (data.get("payload", ""), data.get("proof", ""),
                                      data.get("from", ""))
            try:
                v = call(SENTINEL + "/call",
                         {"action": "verify_proof",
                          "payload": {"payload": payload, "proof": proof,
                                      "connection": f"{sender}-link"}})
            except Exception as e:
                self._json(502, {"error": f"verify failed: {e}"})
                return
            if not v.get("valid"):
                self._json(403, {"error": "bad proof, delivery refused"})
                return
            with open(RECEIVED, "a") as f:
                f.write(json.dumps({"ts": time.time(), "from": sender,
                                    "payload": payload, "proof_ok": True},
                                   ensure_ascii=False) + "\n")
            self._json(200, {"received": True})
            return
        self._json(404, {"error": "not found"})


if __name__ == "__main__":
    print(f"peer-{NAME} up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8005), H).serve_forever()
