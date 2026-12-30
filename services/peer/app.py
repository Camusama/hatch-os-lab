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
  转问 authd 验明证明，验过才落盘到自己的信箱卷（/mail）
"""
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import transport
from httpjson import JsonHandler

SENTINEL = "http://sentinel:8002"
NAME = os.environ.get("PEER_NAME", "bob")
CONNECTION = f"{NAME}-link"
REQUIRE_TRANSPORT = os.environ.get("PEER_REQUIRE_TRANSPORT") == "1"
MAIL = "/mail"  # 自己的信箱卷（可写）；/share 是主人共享给它的文件，只读
RECEIVED = os.path.join(MAIL, "received.log")
RECEIVED_LOCK = threading.Lock()   # 查重和落盘是一步：同一条同时来两次也只收一次
SENTINEL_TIMEOUT_S = 18   # 逐跳时限见 sentinel 的 forward.py
SENTINEL_TOKEN = os.environ.get("SENTINEL_TOKEN", "")   # 本 cell 的身份口令，sentinel 凭它认人
# session_id -> {"generation", "ask_key"（问）, "reply_key"（答）, "expect_seq", "reply_seq", "lock"（动序号时拿着）}
SESSIONS = {}


class UpstreamDenied(Exception):
    def __init__(self, code, body):
        self.code = code
        self.body = body


def ask_sentinel(path, obj):
    """peer 对外的唯一一条路。"""
    req = urllib.request.Request(
        SENTINEL + path, data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json", "X-Caller-Token": SENTINEL_TOKEN})
    try:
        with urllib.request.urlopen(req, timeout=SENTINEL_TIMEOUT_S) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        # sentinel 的拒绝要能原样透传，不包装成 502
        raise UpstreamDenied(e.code, json.loads(e.read() or b"{}")) from e


def infer(text):
    answer = ask_sentinel("/call", {"action": "infer", "payload": {"text": text}})
    return answer.get("reply", "")


def verified(action, payload):
    """请 Sentinel 转问 authd：这张票 / 这份证明是不是真的。"""
    return bool(ask_sentinel("/call", {"action": action, "payload": payload}).get("valid"))


def proof_is_valid(payload, proof, connection):
    return verified("verify_proof", {"payload": payload, "proof": proof, "connection": connection})


def read_received():
    if not os.path.exists(RECEIVED):
        return []
    with open(RECEIVED) as f:
        return [json.loads(line) for line in f if line.strip()]


class Handler(JsonHandler):
    def do_GET(self):
        if self.path == "/received":
            self.send_json(200, {"peer": NAME, "received": read_received()})
        else:
            self.send_json(200, {"service": f"peer-{NAME}", "ok": True})

    def do_POST(self):
        data = self.read_json()
        if self.path == "/transport/hello":
            self._transport_hello(data)
        elif self.path == "/transport/msg":
            self._transport_message(data)
        elif self.path == "/ask":
            self._ask(data)
        elif self.path == "/propose":
            self._to_sentinel({"payload": data.get("payload", ""),
                               "to": data.get("to", "user")})
        elif self.path == "/send":
            self._to_sentinel({"payload": data.get("payload", ""),
                               "approval_hash": data.get("approval_hash", ""),
                               "to": data.get("to", "user")})
        elif self.path == "/deliver":
            self._receive(data)
        else:
            self.send_json(404, {"error": "not found"})

    def _silence(self):
        """对未知连接/无效证明的请求不回任何字节、直接关连接（原图的“静默”）。"""
        self.close_connection = True
        try:
            self.connection.close()
        except OSError:
            pass   # 对方已经先断了

    def _transport_hello(self, data):
        """Peer Transport 握手。没通过验证的一律静默——不给试探者任何信息。"""
        if not self._hello_is_genuine(data):
            self._silence()
            return
        priv, pub = transport.new_ephemeral()
        nonce_r = transport.new_nonce()
        shared = transport.shared_bytes(priv, data["e_pub"])
        transcript = transport.transcript_of(transport.relation_of(CONNECTION, data["generation"]), data["e_pub"],
                                             data["nonce_i"], pub, nonce_r)
        ask_key, reply_key = transport.session_keys(shared, transcript)
        session_id = transcript[:16]
        SESSIONS[session_id] = {"generation": data["generation"], "ask_key": ask_key, "reply_key": reply_key,
                                "expect_seq": 0, "reply_seq": 0, "lock": threading.Lock()}
        mac = hmac.new(reply_key, ("resp|" + session_id).encode(), hashlib.sha256).hexdigest()
        self.send_json(200, {"e_pub": pub, "nonce_r": nonce_r,
                             "session_id": session_id, "mac": mac})

    @staticmethod
    def _hello_is_genuine(data):
        """连接名对得上，票是 authd 为现在这一代签发且没过期，转录证明也验得过。查不了也算没通过。"""
        if data.get("connection") != CONNECTION:
            return False
        try:
            relation = transport.relation_of(CONNECTION, data.get("generation"))
            return (verified("verify_ticket", {"connection": CONNECTION, "generation": data.get("generation"),
                                               "ticket": data.get("ticket", ""),
                                               "exp": data.get("exp", 0),
                                               "nonce": data.get("tnonce", "")})
                    and proof_is_valid(f"{relation}|{data.get('e_pub')}|{data.get('nonce_i')}",
                                       data.get("proof", ""), CONNECTION))
        except Exception:
            return False

    def _transport_message(self, data):
        """会话里的一帧：序号必须正好是下一个，解得开才回答，回答也是密文帧。"""
        session = SESSIONS.get(data.get("session_id", ""))
        if session is None or not self._still_connected(session):
            SESSIONS.pop(data.get("session_id", ""), None)
            self._silence()
            return
        try:
            question = self._open_question(session, data.get("frame", {}))
        except ValueError as refused:
            self.send_json(403, {"error": str(refused)})
            return
        try:
            reply = infer(question.get("text", ""))
        except Exception as e:
            self.send_json(502, {"error": f"sentinel refused or unreachable: {e}"})
            return
        with session["lock"]:
            answer = transport.aead_encrypt(
                session["reply_key"], session["reply_seq"],
                json.dumps({"reply": reply}, ensure_ascii=False).encode())
            session["reply_seq"] += 1
        self.send_json(200, {"frame": answer})

    @staticmethod
    def _still_connected(session):
        """会话建好之后关系可能已经断开、甚至换了一代，所以每帧都核对。查不了也算断了。"""
        try:
            return verified("verify_generation", {"connection": CONNECTION, "generation": session["generation"]})
        except Exception:
            return False

    @staticmethod
    def _open_question(session, frame):
        """验序号、解密、序号加一是一步：同一帧同时送来两次也只收一次。"""
        with session["lock"]:
            if int(frame.get("seq", -1)) != session["expect_seq"]:
                raise ValueError("sequence mismatch (replay?)")
            try:
                question = json.loads(transport.aead_decrypt(session["ask_key"], frame))
            except Exception as e:
                raise ValueError("frame authentication failed") from e
            session["expect_seq"] += 1
            return question

    def _ask(self, data):
        """有人经 edge 明文问这个 peer：要回答就得经 Sentinel 用推理服务。"""
        if REQUIRE_TRANSPORT:
            self.send_json(403, {"error": "transport required: use /transport/hello + /transport/msg"})
            return
        try:
            self.send_json(200, {f"{NAME}_reply": infer(data.get("text", "")),
                                 "via": "sentinel -> hostsvc"})
        except Exception as e:
            self.send_json(502, {"error": f"sentinel refused or unreachable: {e}"})

    def _to_sentinel(self, body):
        """/propose 与 /send：原样送去 Sentinel 的同名入口，它的拒绝也原样透传。"""
        try:
            self.send_json(200, ask_sentinel(self.path, body))
        except UpstreamDenied as denied:
            self.send_json(denied.code, denied.body)
        except Exception as e:
            self.send_json(502, {"error": str(e)})

    def _receive(self, data):
        """另一个 peer 经 edge 中转来的消息：验明证明才落盘。"""
        payload, sender = data.get("payload", ""), data.get("from", "")
        try:
            valid = proof_is_valid(payload, data.get("proof", ""), f"{sender}-link")
        except Exception as e:
            self.send_json(502, {"error": f"verify failed: {e}"})
            return
        if not valid:
            self.send_json(403, {"error": "bad proof, delivery refused"})
            return
        message_id = data.get("message_id")
        with RECEIVED_LOCK:   # 发件箱会重试：编号见过就是同一条，回「收到」但不再记一遍
            seen = bool(message_id) and any(m.get("message_id") == message_id for m in read_received())
            if not seen:
                with open(RECEIVED, "a") as f:
                    f.write(json.dumps({"ts": time.time(), "from": sender, "payload": payload, "proof_ok": True,
                                        "message_id": message_id}, ensure_ascii=False) + "\n")
        self.send_json(200, {"received": True, "duplicate": seen})


if __name__ == "__main__":
    print(f"peer-{NAME} up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8005), Handler).serve_forever()
