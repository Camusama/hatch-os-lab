#!/usr/bin/env python3
"""Sentinel 的教学版实现（仅用 Python 标准库）。

职责对照原图 Sentinel：
- 是 Peer cell 唯一的出口：peer 的每个请求都先到这里解码、审查
- 每个 conversation 一份 scope（policy.json），越权动作直接拒绝
- 审批卡与内容哈希绑定：peer 想对外发消息，必须先经 runtime 审查，
  审查通过的内容哈希被登记在这里；发送时哈希对不上（哪怕改一个字）就拒绝；
  哈希只能用一次（exactly once）
- 全量审计：每个请求都记一行到 /state/audit.log
"""
import hashlib
import json
import os
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOSTSVC = "http://hostsvc:8003"
AUTHD = "http://authd:8001"
RUNTIME = "http://runtime-cell:8004"
SANDBOX = "http://sandbox:8009"
EDGE = "http://edge:8006"
STATE_DIR = "/state"
os.makedirs(STATE_DIR, exist_ok=True)
APPROVALS_PATH = os.path.join(STATE_DIR, "approvals.json")
AUDIT_PATH = os.path.join(STATE_DIR, "audit.log")

with open(os.path.join(os.path.dirname(__file__), "policy.json")) as f:
    POLICY_FILE = json.load(f)

# 策略执法数据源（2026-12-25 接真）：优先托管 PG 的 grants/connections
# 表——云形态下系统状态住在数据库服务里，执法读库不读文件。每 5 秒
# 刷新，失败沿用上一份；每次成功把快照原子写进 /state/policy-cache.json，
# 重启时 PG 不可达先用快照，快照也没有才回落 policy.json 引导文件。
# connections 里 status != active 的 peer 一律清空权限（隔离即时生效）。
PG_DSN = os.environ.get("SENTINEL_PG_DSN", "")
POLICY_CACHE = os.path.join(STATE_DIR, "policy-cache.json")
PROVIDER = {"policy": POLICY_FILE, "source": "file-bootstrap"}


def _policy_from_pg():
    import psycopg
    pol = {}
    with psycopg.connect(PG_DSN, connect_timeout=5) as c:
        for caller, action, target in c.execute(
                "select caller, action, target from grants"):
            slot = pol.setdefault(
                caller, {"allowed_actions": [], "may_message": []})
            if action == "allowed_action":
                slot["allowed_actions"].append(target)
            elif action == "may_message":
                slot["may_message"].append(target)
        dead = {peer for _a, peer, status in c.execute(
            "select alias, peer, status from connections")
            if status != "active"}
    for peer in dead:
        pol[peer] = {"allowed_actions": [], "may_message": []}
    return pol


def _refresh_policy():
    try:
        pol = _policy_from_pg()
    except Exception as e:
        print(f"[policy] PG refresh failed, keeping last: {e}", flush=True)
        return
    PROVIDER["policy"] = pol
    PROVIDER["source"] = "pg"
    try:
        tmp = POLICY_CACHE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(pol, f)
        os.replace(tmp, POLICY_CACHE)
    except Exception:
        pass


def current_policy():
    return PROVIDER["policy"]


def _policy_loop():
    while True:
        time.sleep(5)
        _refresh_policy()


if PG_DSN:
    _refresh_policy()
    if PROVIDER["source"] != "pg" and os.path.exists(POLICY_CACHE):
        try:
            with open(POLICY_CACHE) as f:
                PROVIDER["policy"] = json.load(f)
            PROVIDER["source"] = "cache"
        except Exception:
            pass
    threading.Thread(target=_policy_loop, daemon=True).start()


def audit(event):
    with open(AUDIT_PATH, "a") as f:
        f.write(json.dumps({"ts": time.time(), **event}, ensure_ascii=False) + "\n")


def from_sandbox(handler):
    """sandbox 里跑的是 agent 写的任意代码，它没有资格对 sentinel 说话：
    sentinel 只主动调用它，永不接受它发起的请求（它伪造 caller 字段
    就能冒充别的 cell，这是本实验里最真实的一条攻击面）。
    教学版做法：按容器 IP 排除；原图靠内核盖章的调用方身份。"""
    try:
        import socket
        return handler.client_address[0] == socket.gethostbyname("sandbox")
    except Exception:
        return False


def load_approvals():
    if os.path.exists(APPROVALS_PATH):
        try:
            with open(APPROVALS_PATH) as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            # 状态文件被硬杀（SIGKILL）截断过：留底改名，从空表恢复。
            # 审批登记丢了只是要重新批，审计链在 audit.log 里另存，不受影响。
            try:
                os.replace(APPROVALS_PATH, APPROVALS_PATH + ".corrupt")
            except OSError:
                pass
            return {}
    return {}


def save_approvals(d):
    # 原子写：先写临时文件并落盘，再 rename 替换。进程在任意时刻被杀，
    # 磁盘上留下的要么是旧文件要么是新文件，永远不会是写一半的。
    tmp = APPROVALS_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, APPROVALS_PATH)


def call(url, obj):
    # Colima 的容器 DNS 在重建/高负载时会间歇性解析失败（Errno -2，
    # 重试即好）；对幂等调用做有界重试，是这类环境下的常规硬化。
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url, data=json.dumps(obj).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())
        except Exception as e:
            last = e
            if attempt < 2:
                time.sleep(0.6)
    raise last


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
        if from_sandbox(self):
            self._json(403, {"error": "sandbox may not call sentinel"})
        elif self.path == "/health":
            self._json(200, {"service": "sentinel", "ok": True})
        elif self.path == "/audit":
            lines = []
            if os.path.exists(AUDIT_PATH):
                with open(AUDIT_PATH) as f:
                    lines = [json.loads(x) for x in f if x.strip()]
            self._json(200, {"audit": lines})
        elif self.path == "/policy":
            # 给设置页「权限」看的只读视图：每个 caller 的 scope 原样公布
            self._json(200, {"policy": current_policy(), "source": PROVIDER["source"]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if from_sandbox(self):
            audit({"caller": "sandbox", "action": "call-sentinel",
                   "verdict": "DENY-sandbox-initiated"})
            self._json(403, {"error": "sandbox may not call sentinel"})
            return
        data = self._body()
        caller = data.get("caller", "?")

        if self.path == "/call":
            # 通用受控调用：查 scope -> 记审计 -> 转发给 host services
            action = data.get("action", "")
            scope = current_policy().get(caller, {"allowed_actions": []})
            if action not in scope["allowed_actions"]:
                audit({"caller": caller, "action": action, "verdict": "DENY-scope"})
                self._json(403, {"error": f"scope violation: {caller} may not do {action}"})
                return
            audit({"caller": caller, "action": action, "verdict": "ALLOW"})
            try:
                if action == "infer":
                    self._json(200, call(HOSTSVC + "/infer", data.get("payload", {})))
                elif action == "safety":
                    self._json(200, call(HOSTSVC + "/safety", data.get("payload", {})))
                elif action == "verify_proof":
                    # peer 收到别的 peer 的投递时，自己够不着 authd，
                    # 只能请 sentinel 转问 authd 验明证明（连接钥匙在 authd 手里）
                    p = data.get("payload", {})
                    self._json(200, call(AUTHD + "/verify",
                                         {"payload": p.get("payload", ""),
                                          "proof": p.get("proof", ""),
                                          "connection": p.get("connection", "")}))
                elif action == "verify_ticket":
                    p = data.get("payload", {})
                    self._json(200, call(AUTHD + "/verify-ticket", p))
                elif action.startswith("sandbox_"):
                    # 主 agent 的手伸进 sandbox：每次执行都过这道审计与 scope
                    p = data.get("payload", {})
                    routes = {
                        "sandbox_exec": ("/exec", True),
                        "sandbox_skills": ("/skills", False),
                        "sandbox_skill_save": ("/skills", True),
                        "sandbox_skill_run": ("/skills/run", True),
                        "sandbox_files": ("/files", False),
                        "sandbox_journal": ("/journal", False),
                        "sandbox_sessions": ("/sessions", False),
                        "sandbox_processes": ("/processes", False),
                    }
                    path, is_post = routes[action]
                    if is_post:
                        self._json(200, call(SANDBOX + path, p))
                    else:
                        import urllib.request as u
                        with u.urlopen(SANDBOX + path, timeout=10) as r:
                            self._json(200, json.loads(r.read()))
                else:
                    self._json(400, {"error": "unknown action"})
            except Exception as e:
                self._json(502, {"error": f"host service unreachable: {e}"})
            return

        if self.path == "/propose":
            # peer 提议对外发一条消息：先送 runtime 审查（reviewer 在那边）
            payload = data.get("payload", "")
            digest = hashlib.sha256(payload.encode()).hexdigest()
            try:
                review = call(RUNTIME + "/review", {"payload": payload, "hash": digest})
            except Exception as e:
                self._json(502, {"error": f"runtime unreachable: {e}"})
                return
            audit({"caller": caller, "action": "propose", "hash": digest,
                   "verdict": review.get("decision")})
            if review.get("decision") == "approved":
                approvals = load_approvals()
                approvals[digest] = {"payload": payload, "used": False,
                                     "caller": caller, "to": data.get("to", "user")}
                save_approvals(approvals)
            self._json(200, {"decision": review.get("decision"), "hash": digest,
                             "reason": review.get("reason", "")})
            return

        if self.path == "/human-decision":
            # 主 agent 通道：用户本人在主聊天里对被扣下提议的决定（审批卡的后端）。
            # 只认 edge 注入的 caller=main-agent；peer 自己报这个名字不算数，
            # 因为 edge 不给 peer 转发这个路径（真系统靠进程身份钉死调用方）。
            if data.get("caller") != "main-agent":
                audit({"caller": caller, "action": "human-decision", "verdict": "DENY-caller"})
                self._json(403, {"error": "human decision only via main-agent channel"})
                return
            payload = data.get("payload", "")
            digest = data.get("hash", "")
            if hashlib.sha256(payload.encode()).hexdigest() != digest:
                audit({"caller": caller, "action": "human-decision", "verdict": "DENY-hash-mismatch"})
                self._json(403, {"error": "hash does not match payload"})
                return
            if data.get("decision") == "approve":
                approvals = load_approvals()
                approvals[digest] = {"payload": payload, "used": False,
                                     "to": data.get("to", "user")}
                save_approvals(approvals)
                audit({"caller": caller, "action": "human-decision", "hash": digest,
                       "verdict": "human-approved"})
                self._json(200, {"registered": True, "hash": digest})
            else:
                audit({"caller": caller, "action": "human-decision", "hash": digest,
                       "verdict": "human-rejected"})
                self._json(200, {"registered": False, "hash": digest})
            return

        if self.path == "/send":
            # peer 拿着审批哈希来发送：哈希必须已登记、未用过，且与内容一致
            payload = data.get("payload", "")
            digest = hashlib.sha256(payload.encode()).hexdigest()
            if data.get("approval_hash") != digest:
                audit({"caller": caller, "action": "send", "verdict": "DENY-hash-mismatch"})
                self._json(403, {"error": "approval hash does not match payload (content changed after approval)"})
                return
            approvals = load_approvals()
            rec = approvals.get(digest)
            if not rec or rec.get("used"):
                audit({"caller": caller, "action": "send", "verdict": "DENY-no-or-spent-approval"})
                self._json(403, {"error": "no unused approval for this content"})
                return
            to = data.get("to", "user")
            scope = current_policy().get(caller, {})
            if rec.get("caller") not in (None, caller) or rec.get("to", "user") != to:
                audit({"caller": caller, "action": "send", "verdict": "DENY-approval-binding"})
                self._json(403, {"error": "approval was issued to a different caller or target"})
                return
            if to != "user" and to not in scope.get("may_message", []):
                audit({"caller": caller, "action": "send", "verdict": "DENY-scope-target"})
                self._json(403, {"error": f"scope violation: {caller} may not message {to}"})
                return
            rec["used"] = True
            save_approvals(approvals)
            audit({"caller": caller, "action": "send", "verdict": "ALLOW"})
            try:
                receipt = call(EDGE + "/deliver",
                               {"payload": payload, "from": caller, "to": to})
            except Exception as e:
                self._json(502, {"error": f"edge unreachable: {e}"})
                return
            self._json(200, {"delivered": True, "receipt": receipt})
            return

        self._json(404, {"error": "not found"})


if __name__ == "__main__":
    print("sentinel up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8002), H).serve_forever()
