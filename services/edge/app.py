#!/usr/bin/env python3
"""Edge + Peer Transport 的教学版实现（进程名对照原图 ingress-rev-proxy）。

对照原图：
- 是这台“VM”唯一的对外入口：compose 里只有它把端口发布到宿主机
- 它自己不做信任决定：投递前先请 authd 对内容签名（sign），
  收方再请 authd 验明（verify）；edge 本人不持有任何密钥
- 对应用层（宿主机上的 agent.py）提供 /chat（进 runtime）和 /ask-bob（进 peer）两个入口
"""
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import transport

AUTHD = "http://authd:8001"
RUNTIME = "http://runtime-cell:8004"
PEERS = {"bob": "http://peer-bob:8005", "alice": "http://peer-alice:8005"}
SENTINEL = "http://sentinel:8002"
# edge 自己的身份口令：sentinel 只认口令，不看请求体里自报的 caller。
# 验过主 agent 口令的请求才会带着它转过去，所以这把口令在 sentinel 那边就是 main-agent。
SENTINEL_TOKEN = os.environ.get("SENTINEL_TOKEN_EDGE", "")
DELIVER_TOKEN = os.environ.get("EDGE_DELIVER_TOKEN", "")   # 只有 sentinel 持有，见 /deliver
MAIN_AGENT_TOKEN = os.environ.get("MAIN_AGENT_TOKEN", "")
TRANSPORT_ON = os.environ.get("EDGE_TRANSPORT") == "1"
CHECKPOINT_ROUTE = re.compile(r"^/(sandbox|home)/checkpoints(?:/([A-Za-z0-9-]+)(/restore)?)?$")
_sessions = {}  # peer 名 -> 已建立的 transport 会话
_tickets = {}   # 连接名 -> 准入票缓存（到期前复用）


def _get_ticket(connection):
    cached = _tickets.get(connection)
    if cached and cached["exp"] > int(time.time()) + 20:
        return cached
    t = call(AUTHD + "/ticket", {"connection": connection})
    _tickets[connection] = t
    return t


def _handshake(name):
    connection = f"{name}-link"
    priv, pub = transport.new_ephemeral()
    nonce_i = transport.new_nonce()
    sign_input = f"{connection}|{pub}|{nonce_i}"
    proof = call(AUTHD + "/sign", {"payload": sign_input, "connection": connection})["proof"]
    ticket = _get_ticket(connection)
    hello = call(PEERS[name] + "/transport/hello",
                 {"connection": connection, "e_pub": pub, "nonce_i": nonce_i,
                  "proof": proof, "ticket": ticket["ticket"],
                  "exp": ticket["exp"], "tnonce": ticket["nonce"]})
    shared = transport.shared_bytes(priv, hello["e_pub"])
    tid = transport.transcript_of(connection, pub, nonce_i,
                                  hello["e_pub"], hello["nonce_r"])
    key = transport.hkdf(shared, tid.encode())
    expected = hmac.new(key, ("resp|" + hello["session_id"]).encode(),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, hello.get("mac", "")):
        raise UpstreamDenied(502, {"error": "transport handshake MAC mismatch"})
    _sessions[name] = {"key": key, "session_id": hello["session_id"], "seq": 0, "rseq": 0}


def _ask_via_transport(name, text):
    if name not in _sessions:
        _handshake(name)
    sess = _sessions[name]
    frame = transport.aead_encrypt(sess["key"], sess["seq"],
                                   json.dumps({"text": text}).encode())
    try:
        r = call(PEERS[name] + "/transport/msg",
                 {"session_id": sess["session_id"], "frame": frame})
    except (UpstreamDenied, ConnectionResetError) as d:
        if isinstance(d, UpstreamDenied) and d.code != 403:
            raise
        # peer 重启过（含休眠后被唤醒）、会话没了：重新握手再试一次。
        # peer 对不认识的会话是静默断连，不是回 403，所以两种都要认
        _handshake(name)
        sess = _sessions[name]
        frame = transport.aead_encrypt(sess["key"], sess["seq"],
                                       json.dumps({"text": text}).encode())
        r = call(PEERS[name] + "/transport/msg",
                 {"session_id": sess["session_id"], "frame": frame})
    sess["seq"] += 1
    plain = transport.aead_decrypt(sess["key"], r["frame"])
    if int(r["frame"]["seq"]) != sess["rseq"]:
        raise UpstreamDenied(502, {"error": "reply sequence mismatch"})
    sess["rseq"] += 1
    return {f"{name}_reply": json.loads(plain)["reply"],
            "via": "peer-transport(encrypted) -> sentinel -> hostsvc"}


class UpstreamDenied(Exception):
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
        raise UpstreamDenied(e.code, json.loads(e.read() or b"{}"))


def ask_sentinel(path, obj=None, timeout=10):
    return call(SENTINEL + path, obj, timeout, {"X-Caller-Token": SENTINEL_TOKEN})


def same(given, expected):
    """常量时间比较；没配口令 = 一律不通过。"""
    return bool(expected) and hmac.compare_digest((given or "").encode(), expected.encode())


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

    def _main_agent(self):
        """主 agent 专属的路由先过这里；不是就回 403 并返回 False。"""
        if same(self.headers.get("X-Main-Agent-Token"), MAIN_AGENT_TOKEN):
            return True
        self._json(403, {"error": "main-agent token required"})
        return False

    def _take_env(self):
        """/sandbox/* 可带 ?env=fork-<id> 选目标沙箱，不带就是 main。
        这里只摘出来转交，合不合法由 sentinel 查 forks 表判定。"""
        self.env = "main"
        if self.path.startswith("/sandbox/"):
            self.path, _, qs = self.path.partition("?")
            self.env = urllib.parse.parse_qs(
                qs, keep_blank_values=True).get("env", ["main"])[0]

    def _checkpoints(self, method, data=None):
        """/sandbox/checkpoints* 与 /home/checkpoints*：主 agent 专属，经
        sentinel 转发。不是这类路径（或方法不对）返回 False，交回原路由。"""
        m = CHECKPOINT_ROUTE.match(self.path)
        verb = m and {("GET", False, False): "list",
                      ("POST", False, False): "create",
                      ("POST", True, True): "restore",
                      ("DELETE", True, False): "delete",
                      }.get((method, bool(m[2]), bool(m[3])))
        if not verb:
            return False
        if not self._main_agent():
            return True
        payload = {"checkpoint_id": m[2]} if m[2] else {"name": (data or {}).get("name", "")}
        try:
            self._json(200, ask_sentinel("/call",
                                 {"action": f"{m[1]}_checkpoint_{verb}",
                                  "env": self.env,
                                  "payload": payload}, timeout=130))
        except UpstreamDenied as d:
            self._json(d.code, d.body)
        except Exception as e:
            self._json(502, {"error": str(e)})
        return True

    def do_DELETE(self):
        self._take_env()
        if not self._checkpoints("DELETE"):
            self._json(404, {"error": "not found"})

    def do_GET(self):
        self._take_env()
        if self._checkpoints("GET"):
            return
        if self.path == "/health":
            self._json(200, {"service": "edge", "ok": True})
        elif self.path == "/inbox":
            try:
                self._json(200, call(RUNTIME + "/inbox"))
            except Exception as e:
                self._json(502, {"error": str(e)})
        elif self.path == "/sandbox/skills":
            if not self._main_agent():
                return
            try:
                self._json(200, ask_sentinel("/call",
                                     {"action": "sandbox_skills",
                                      "env": self.env, "payload": {}}))
            except UpstreamDenied as d:
                self._json(d.code, d.body)
            except Exception as e:
                self._json(502, {"error": str(e)})
        elif self.path in ("/sandbox/journal", "/sandbox/sessions", "/sandbox/processes"):
            if not self._main_agent():
                return
            try:
                action = "sandbox_" + self.path.rsplit("/", 1)[-1]
                self._json(200, ask_sentinel("/call",
                                     {"action": action,
                                      "env": self.env, "payload": {}}))
            except UpstreamDenied as d:
                self._json(d.code, d.body)
            except Exception as e:
                self._json(502, {"error": str(e)})
        elif self.path == "/status":
            if not self._main_agent():
                return
            try:
                self._json(200, ask_sentinel("/status"))
            except Exception as e:
                self._json(502, {"error": str(e)})
        elif self.path == "/loginagent-health":
            try:
                self._json(200, call("http://loginagent:8008/health"))
            except Exception as e:
                self._json(502, {"error": str(e)})
        elif self.path == "/policy":
            try:
                self._json(200, ask_sentinel("/policy"))
            except Exception as e:
                self._json(502, {"error": str(e)})
        elif self.path == "/audit":
            try:
                self._json(200, ask_sentinel("/audit"))
            except Exception as e:
                self._json(502, {"error": str(e)})
        elif self.path.startswith("/received-"):
            name = self.path[len("/received-"):]
            if name not in PEERS:
                self._json(404, {"error": f"unknown peer {name}"})
                return
            try:
                self._json(200, call(PEERS[name] + "/received"))
            except Exception as e:
                self._json(502, {"error": str(e)})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        self._take_env()
        data = self._body()
        if self._checkpoints("POST", data):
            return
        try:
            if self.path == "/chat":
                self._json(200, call(RUNTIME + "/chat", data))
            elif self.path.startswith(("/ask-", "/propose-", "/send-")):
                # /ask-bob、/propose-alice 这类：按名字路由到对应的 peer cell
                action, name = self.path[1:].split("-", 1)
                if name not in PEERS:
                    self._json(404, {"error": f"unknown peer {name}"})
                    return
                if action == "ask" and TRANSPORT_ON:
                    # 问答走 Peer Transport：握手（票+证明）后全程密文帧
                    self._json(200, _ask_via_transport(name, data.get("text", "")))
                else:
                    self._json(200, call(PEERS[name] + "/" + action, data))
            elif self.path == "/human-decision":
                # 审批卡的决定从主 agent 通道进来，edge 带自己的口令转给 sentinel。
                # 注意：peer 与 edge 同在 peerzone，网络层它够得着这个入口，
                # 所以必须验主 agent 口令（只有 VM 外的主 agent 持有；
                # 真系统靠 cgroup/进程身份钉死调用方，这里用口令是已声明的简化）。
                if not self._main_agent():
                    return
                self._json(200, ask_sentinel("/human-decision", data))
            elif self.path.startswith("/sandbox"):
                # 主 agent 专属：token 不对连 sentinel 的门都摸不到
                if not self._main_agent():
                    return
                routes = {"/sandbox/exec": "sandbox_exec",
                          "/sandbox/skills": "sandbox_skill_save",
                          "/sandbox/skills/run": "sandbox_skill_run"}
                action = routes.get(self.path)
                if not action:
                    self._json(404, {"error": "unknown sandbox route"})
                    return
                # 比 sentinel 等 sandbox 的时间再多 5 秒（见 sentinel 的 call_sandbox）
                try:
                    t = max(1, min(int(data.get("timeout", 15)), 60))
                except (TypeError, ValueError):
                    t = 15
                self._json(200, ask_sentinel("/call",
                                     {"action": action,
                                      "env": self.env, "payload": data}, timeout=t + 10))
            elif self.path == "/deliver":
                # 内部投递：先请 authd 用发送方那条连接的钥匙签名；
                # 收方（runtime 或另一个 peer）会再向 authd 验一次。
                # to=user 进 runtime 的 mailbox；to=<peer> 经这里中转到那个 peer，
                # peer 之间永远不直连。
                # 只认 sentinel：peer 与 edge 同网，不验的话它能跳过审批直接投递、还能冒名
                if not same(self.headers.get("X-Deliver-Token"), DELIVER_TOKEN):
                    self._json(403, {"error": "deliver only via sentinel"})
                    return
                payload = data.get("payload", "")
                sender = data["from"]
                to = data.get("to", "user")
                connection = f"{sender}-link"
                proof = call(AUTHD + "/sign",
                             {"payload": payload, "connection": connection})["proof"]
                if to == "user":
                    call(RUNTIME + "/inbox",
                         {"payload": payload, "proof": proof,
                          "connection": connection, "from": sender})
                elif to in PEERS:
                    call(PEERS[to] + "/deliver",
                         {"payload": payload, "proof": proof, "from": sender})
                else:
                    self._json(404, {"error": f"unknown target {to}"})
                    return
                self._json(200, {"receipt": "delivered-with-valid-proof", "proof": proof[:16] + "…"})
            else:
                self._json(404, {"error": "not found"})
        except UpstreamDenied as d:
            self._json(d.code, d.body)
        except Exception as e:
            self._json(502, {"error": str(e)})


if __name__ == "__main__":
    print("edge up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8006), H).serve_forever()
