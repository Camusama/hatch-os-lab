#!/usr/bin/env python3
"""Sentinel 的教学版实现：谁、能不能、做什么，都在这里裁决（除 psycopg 外仅用标准库）。

职责对照原图 Sentinel：
- 是 Peer cell 唯一的出口：peer 的每个请求都先到这里解码、审查
- 每个 conversation 一份 scope，越权动作直接拒绝（见 policy_store.py）
- 审批卡与内容哈希绑定：peer 想对外发消息，必须先经 runtime 审查，
  审查通过的内容哈希登记成一张批文；发送时哈希对不上（哪怕改一个字）就拒绝；
  批文只能用一次（见 approval_store.py），核销后进发件箱，送到为止（见 outbox.py）
- caller 维度的审批等级：/propose 与 /call 先过等级再过规则；
  thread 维度的闸在编排层，两层并存，裁决表是同一份（approval.py）
- 调用方身份只看口令（X-Caller-Token，每个调用方各持一把）：请求体里自报的 caller 一律忽略
- 全量审计：每个裁决都记一行到 /state/audit.log

本文件只装「路由 + 裁决」；转发在 forward.py，沙箱区的认定在 sandbox_zone.py。
"""
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer

import approval   # 与编排层 agent/policy/approval.py 逐字相同的一份
import approval_store
import forward
import outbox
import policy_store
from httpjson import JsonHandler
from sandbox_zone import MAIN_SANDBOX, from_sandbox, sandbox_base
from storage import PG_DSN, STATE_DIR

# 口令 → 调用方。edge 只在验过主 agent 口令之后才转发，所以它那把等于 main-agent
CALLER_TOKENS = {name: os.environ.get(var, "") for name, var in (
    ("main-agent", "SENTINEL_TOKEN_EDGE"), ("runtime", "SENTINEL_TOKEN_RUNTIME"),
    ("bob", "SENTINEL_TOKEN_BOB"), ("alice", "SENTINEL_TOKEN_ALICE"),
    ("carol", "SENTINEL_TOKEN_CAROL"))}
OPTIONAL_CALLERS = {"carol"}   # 内部测试同伴，没配口令就是没有它
AUDIT_PATH = os.path.join(STATE_DIR, "audit.log")
REFRESH_S = 5


def caller_of(token):
    """口令 → 调用方；对不上返回 None。没配的口令不参与匹配。"""
    given = (token or "").encode()
    return next((name for name, t in CALLER_TOKENS.items()
                 if t and hmac.compare_digest(given, t.encode())), None)


def audit(event):
    with open(AUDIT_PATH, "a") as f:
        f.write(json.dumps({"ts": time.time(), **event}, ensure_ascii=False) + "\n")


def read_audit():
    if not os.path.exists(AUDIT_PATH):
        return []
    with open(AUDIT_PATH) as f:
        return [json.loads(line) for line in f if line.strip()]


def audit_subject(caller, path, data):
    """这次请求在审计里的身份，拒绝与放行的记录都从它开头。
    /call 记具体动作；只有 sandbox_* 有环境之分，才带 env。"""
    if path != "/call":
        return {"caller": caller, "action": path[1:]}
    action = data.get("action", "")
    env = {"env": data.get("env", "main")} if action.startswith("sandbox_") else {}
    return {"caller": caller, "action": action, **env}


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Refused(Exception):
    """一次拒绝：回给调用方什么，审计里记什么。"""

    def __init__(self, code, body, verdict, **audit_fields):
        super().__init__(verdict)
        self.code, self.body = code, body
        self.audit_fields = {**audit_fields, "verdict": verdict}


def sealed(caller, action):
    return Refused(403, {"error": f"caller {caller} is sealed, {action} refused",
                         "reason": "denied_level_sealed"}, "DENY-level-sealed", level="sealed")


def level_unknown():
    return Refused(502, {"error": "approval levels unavailable, refusing (fail-closed)",
                         "reason": "level_unavailable"}, "DENY-level-unavailable")


def store_unavailable(action, exc):
    """查不了批文就当没有批文（fail-closed），绝不回落到文件。"""
    print(f"[approvals] PG unavailable during {action}: {exc}", flush=True)
    return Refused(502, {"error": "approval store (PG) unavailable, refusing (fail-closed)",
                         "reason": "approval_store_unavailable"}, "DENY-pg-unavailable")


def level_for_message(caller, action):
    """/propose 与 /send 用：封住的、查不到等级的，当场拒绝。"""
    level = policy_store.caller_level(caller)
    if level == "sealed":
        raise sealed(caller, action)
    if level is None:
        raise level_unknown()
    return level


def authorize_call(caller, action, env, payload, grant_id=None):
    """/call 的裁决：等级与范围 → 目标沙箱 → 批文。放行返回 (等级, 沙箱地址)，
    否则抛 Refused。与沙箱无关的动作，沙箱地址是 None。"""
    level = policy_store.caller_level(caller)
    allowed = policy_store.scope_of(caller).get("allowed_actions", [])
    verdict, reason = approval.decide_call(level, allowed, action)
    if reason == "sealed":
        raise sealed(caller, action)
    if reason == "scope":
        raise Refused(403, {"error": f"scope violation: {caller} may not do {action}"}, "DENY-scope")
    if reason == "level_unavailable":
        raise level_unknown()

    sandbox = locate_sandbox(action, env) if action.startswith("sandbox_") else None
    if verdict == "ask":
        require_approved(caller, level, allowed, action, env, payload, grant_id)
    return level, sandbox


def locate_sandbox(action, env):
    try:
        sandbox = sandbox_base(action, env)
    except Exception as e:
        raise store_unavailable(action, e) from e
    if sandbox is None:
        raise Refused(403, {"error": f"sandbox env {env} is not available for "
                                     f"{action} (unknown, dropped or unsupported)",
                            "reason": "denied_env"}, "DENY-env")
    return sandbox


def require_approved(caller, level, allowed, action, env, payload, grant_id):
    """该问主人的动作：sentinel 自己弹不了卡，拿不出有效批文就是拒绝。"""
    digest = approval.digest(approval.action_content(action, payload, env))
    try:
        verdict, _ = approval.decide_call(level, allowed, action, approval_store.spend_command(grant_id, digest))
    except Exception as e:
        raise store_unavailable(action, e) from e
    if verdict != "allow":
        raise Refused(403, {"error": f"caller {caller} is at level ask and "
                                     f"this {action} was never approved",
                            "reason": "level_ask_unapproved", "hash": digest},
                      "DENY-level-ask-unapproved", level=level, hash=digest)


class Handler(JsonHandler):
    def do_GET(self):
        if from_sandbox(self.client_address[0]):
            self.send_json(403, {"error": "sandbox may not call sentinel"})
        elif self.path == "/health":
            self.send_json(200, {"service": "sentinel", "ok": True})
        elif caller_of(self.headers.get("X-Caller-Token")) != "main-agent":
            self.send_json(403, {"error": "caller token required"})
        elif self.path == "/audit":
            self.send_json(200, {"audit": read_audit()})
        elif self.path == "/status":
            # 给「架构状态」弹窗：命令实际转发到哪里
            url = urllib.parse.urlsplit(MAIN_SANDBOX)
            self.send_json(200, {"sandbox": {"host": url.hostname, "port": url.port}})
        elif self.path == "/policy":
            # 给设置页「权限」看的只读视图：每个 caller 的 scope 原样公布
            self.send_json(200, {k: policy_store.CURRENT[k]
                                 for k in ("policy", "source", "levels", "levels_source")})
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        if from_sandbox(self.client_address[0]):
            audit({"caller": "sandbox", "action": "call-sentinel",
                   "verdict": "DENY-sandbox-initiated"})
            self.send_json(403, {"error": "sandbox may not call sentinel"})
            return
        data = self.read_json()
        caller = caller_of(self.headers.get("X-Caller-Token"))
        if caller is None:   # 自报的名字只留进审计，不参与任何判断
            audit({"caller": "?", "action": self.path, "claimed": str(data.get("caller"))[:40],
                   "verdict": "DENY-caller-token"})
            self.send_json(403, {"error": "caller token required"})
            return
        route = self.POST_ROUTES.get(self.path)
        if route is None:
            self.send_json(404, {"error": "not found"})
            return
        subject = audit_subject(caller, self.path, data)
        try:
            route(self, caller, subject, data)
        except Refused as refusal:
            audit({**subject, **refusal.audit_fields})
            self.send_json(refusal.code, refusal.body)

    def _call(self, caller, subject, data):
        """通用受控调用：裁决 -> 记审计 -> 转发给上游。"""
        action, payload = subject["action"], data.get("payload", {})
        level, sandbox = authorize_call(caller, action, data.get("env", "main"), payload, data.get("approval"))
        audit({**subject, "level": level, "verdict": "ALLOW"})
        try:
            if "_checkpoint_" in action:
                self.send_json(*forward.call_checkpoint(action, payload))
            elif sandbox:
                self.send_json(*forward.call_sandbox_action(action, sandbox, payload))
            else:
                result = forward.call_host_action(action, payload)
                if result is None:
                    self.send_json(400, {"error": "unknown action"})
                else:
                    self.send_json(200, result)
        except Exception as e:
            self.send_json(502, {"error": f"host service unreachable: {e}"})

    def _propose(self, caller, subject, data):
        """peer 提议对外发一条消息：先送 runtime 审查（reviewer 在那边）。"""
        payload = data.get("payload", "")
        digest = sha256(payload)
        level = level_for_message(caller, "propose")
        if level == "ask":
            # 不问内容敏不敏感，一律等人审；批准走同一条 /human-decision
            audit({**subject, "hash": digest, "level": level, "verdict": "held"})
            self.send_json(200, {"decision": "held", "hash": digest,
                                 "reason": f"level_ask：{caller} 的审批等级为 ask，"
                                           "任何消息都需主人审批"})
            return
        try:
            settled = approval_store.only_human_may_pass(digest)
        except Exception as e:
            raise store_unavailable("propose", e) from e
        if settled:
            audit({**subject, "hash": digest, "level": level, "verdict": "held"})
            self.send_json(200, {"decision": "held", "hash": digest, "reason": "这条内容之前被扣下过，要你来决定"})
            return
        try:
            review = forward.call_once(forward.RUNTIME + "/review", {"payload": payload, "hash": digest},
                                       forward.REVIEW_TIMEOUT_S)
        except Exception as e:
            self.send_json(502, {"error": f"runtime unreachable: {e}"})
            return
        if review.get("decision") == "approved":
            self._register(subject, digest, payload, "approve", data.get("to", "user"), caller, "reviewer")
        else:
            self._stored(subject, approval_store.hold, digest, payload, data.get("to", "user"), caller)
        audit({**subject, "hash": digest, "level": level, "verdict": review.get("decision")})
        self.send_json(200, {"decision": review.get("decision"), "hash": digest,
                             "reason": review.get("reason", "")})

    def _human_decision(self, caller, subject, data):
        """主 agent 通道：用户本人在主聊天里对被扣下提议的决定（审批卡的后端）。
        只认 edge 那把口令；peer 手里没有，自报名字也没用。"""
        if caller != "main-agent":
            raise Refused(403, {"error": "human decision only via main-agent channel"}, "DENY-caller")
        payload, digest = data.get("payload", ""), data.get("hash", "")
        if sha256(payload) != digest:
            raise Refused(403, {"error": "hash does not match payload"}, "DENY-hash-mismatch")
        approve = data.get("decision") == "approve"
        # 主人的批文不绑定是谁来发（caller 为空）
        self._register(subject, digest, payload, "approve" if approve else "reject",
                       data.get("to", "user"), None, "human:main-agent")
        audit({**subject, "hash": digest, "verdict": "human-approved" if approve else "human-rejected"})
        self.send_json(200, {"registered": approve, "hash": digest})

    def _send(self, caller, subject, data):
        """peer 拿着审批哈希来发送：哈希必须已登记、未用过，且与内容一致。"""
        payload = data.get("payload", "")
        digest = sha256(payload)
        level_for_message(caller, "send")
        if data.get("approval_hash") != digest:
            raise Refused(403, {"error": "approval hash does not match payload (content changed after approval)"},
                          "DENY-hash-mismatch")
        to = data.get("to", "user")
        if to != "user" and to not in policy_store.scope_of(caller).get("may_message", []):
            raise Refused(403, {"error": f"scope violation: {caller} may not message {to}"}, "DENY-scope-target")
        # 核销和放进发件箱是一步；这一次没送到也不丢，后台接着试
        try:
            spent, message_id = approval_store.spend(digest, caller, to, payload)
        except Exception as e:
            raise store_unavailable("send", e) from e
        if spent == "binding":
            raise Refused(403, {"error": "approval was issued to a different caller or target"},
                          "DENY-approval-binding")
        if spent != "ok":
            raise Refused(403, {"error": "no unused approval for this content"}, "DENY-no-or-spent-approval")
        audit({**subject, "message_id": message_id, "verdict": "ALLOW"})
        try:
            receipt = outbox.deliver(message_id)
        except Exception as e:   # 已经在发件箱里了
            print(f"[outbox] first try of {message_id} failed: {e}", flush=True)
            receipt = None
        self.send_json(200, {"delivered": bool(receipt), "queued": not receipt,
                             "message_id": message_id, "receipt": receipt})

    def _register(self, subject, *decision):
        self._stored(subject, approval_store.register, *decision)

    @staticmethod
    def _stored(subject, write, *row):
        try:
            write(*row)
        except Exception as e:
            raise store_unavailable(subject["action"], e) from e

    POST_ROUTES = {"/call": _call, "/propose": _propose,
                   "/human-decision": _human_decision, "/send": _send}


def start_policy_refresh():
    """先同步读一次再开门接客，之后每 REFRESH_S 秒刷新。没配库就只用引导文件。"""
    if not PG_DSN:
        return
    policy_store.refresh()
    if policy_store.CURRENT["source"] != "pg":
        policy_store.load_cache()
    approval_store.import_legacy()
    threading.Thread(target=_refresh_loop, daemon=True).start()
    outbox.start(audit)


def _refresh_loop():
    while True:
        time.sleep(REFRESH_S)
        policy_store.refresh()
        approval_store.import_legacy()


if __name__ == "__main__":
    missing = [n for n, t in {**CALLER_TOKENS, "edge-deliver": outbox.EDGE_DELIVER_TOKEN}.items()
               if not t and n not in OPTIONAL_CALLERS]
    if missing:
        raise SystemExit(f"缺口令，拒绝启动：{missing}")
    start_policy_refresh()
    print("sentinel up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8002), Handler).serve_forever()
