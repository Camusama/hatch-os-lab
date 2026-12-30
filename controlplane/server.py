#!/usr/bin/env python3
"""控制面（Muse 后端的教学版）：跑在宿主机上，不在 compose 里。

对照原图 Muse 后端：
- 只管连接的元数据：谁连着谁、走到哪一步、第几代、发过多少张票——永不接触消息内容
  （本文件没有任何读消息的接口；注册表与日志里只有连接名、时间、计数）
- 同伴关系的生命周期：邀请 → 待确认 → 激活 → 结束。规则在 lifecycle.py，核对短码在 pairing.py
- 发准入票：票据由 authd 铸（钥匙不出 authd），控制面只做登记与转交
- 隔离（quarantine）：把连接在 authd 里撤销，整条链即刻失效；恢复同理
- 唤醒/调度 VM 不在这里：那是宿主机上 docker compose 的事，控制面只记状态

两侧各走各的门，谁也替不了谁：
- 邀请方（主人）：/connections*，要主 agent 口令
- 被邀方：/peer/*，凭邀请串接受，之后凭接受时换到的那把口令确认、查看、结束

与 authd 的通道：只走宿主机回环上的管理面（127.0.0.1:18081 + 管理口令），
和用户本人客户端直写安全盒是同一条信任通道。

用法：先导入根 .env，再 python3 controlplane/server.py（监听 127.0.0.1:19090）
"""
import hmac
import json
import os
import re
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import lifecycle
from lifecycle import Rejected

HERE = os.path.dirname(os.path.abspath(__file__))
ADMIN = os.environ.get("AUTHD_ADMIN_URL", "http://127.0.0.1:18081")
PORT = int(os.environ.get("CONTROLPLANE_PORT", "19090"))
ADMIN_TOKEN = os.environ.get("VAULT_ADMIN_TOKEN", "")
MAIN_AGENT_TOKEN = os.environ.get("MAIN_AGENT_TOKEN", "")
SEED_PATH = os.path.join(HERE, "registry.json")   # 状态机上线前就有的两条连接，只在第一次启动时读
STATE_PATH = os.environ.get("CONTROLPLANE_STATE", os.path.join(HERE, "state", "registry.json"))
# 有 cell 的同伴才邀请得动。测试同伴平时不列，演练时用环境变量加上
PEERS = ["bob", "alice", *filter(None, os.environ.get("CONTROLPLANE_TEST_PEERS", "").split(","))]
CONNECTION = re.compile(r"^/connections/([a-z0-9-]{1,64})/([a-z-]+)$")

LOCK = threading.RLock()   # 读注册表、判断、通知 authd、落盘是一个整体


# ---------- 注册表 ----------

def load_registry():
    path = STATE_PATH if os.path.exists(STATE_PATH) else SEED_PATH
    with open(path, encoding="utf-8") as f:
        records = json.load(f)["connections"]
    return {r["id"]: lifecycle.settled(lifecycle.migrated(r), time.time()) for r in records}


def save(registry, record):
    registry[record["id"]] = record
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump({"connections": list(registry.values())}, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STATE_PATH)


def peer_of(connection):
    peer = re.sub("-link$", "", connection)
    if f"{peer}-link" != connection or peer not in PEERS:
        raise Rejected("unknown_connection", 404)
    return peer


def existing(registry, connection):
    peer_of(connection)
    if connection not in registry:
        raise Rejected("unknown_connection", 404)
    return registry[connection]


def listing():
    """每个能邀请的同伴一行；从没连过的，状态是 none。"""
    registry = load_registry()
    return [lifecycle.public(registry[f"{p}-link"]) if f"{p}-link" in registry
            else {"id": f"{p}-link", "peers": [p, "user"], "status": "none",
                  "generation": 0, "version": 0, "tickets_issued": 0} for p in PEERS]


def authd(path, record):
    """通知 authd。先让它真的办成，再改注册表；authd 那边重复办同一件事不出错，断在中间可以重来。"""
    req = urllib.request.Request(
        ADMIN + path, data=json.dumps({"connection": record["id"], "generation": record["generation"]}).encode(),
        headers={"Content-Type": "application/json", "X-Admin-Token": ADMIN_TOKEN})
    try:
        # authd 在 VM 里。整台睡着时平台层会接住这个连接、叫醒再送，冷启动要几十秒，所以等得久
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read())
    except Exception as e:
        print(f"authd {path} failed: {type(e).__name__} {getattr(e, 'code', '')}", flush=True)
        raise Rejected("authd_unreachable_or_refused", 502) from e


# ---------- 两侧共用的两步 ----------

def confirm(registry, record, side, data):
    lifecycle.check_generation(record, data.get("generation"))
    after = lifecycle.confirmed(record, side, data.get("code"), time.time())
    if after["status"] == "active":
        authd("/admin/connections/activate", after)
    save(registry, after)
    if after["status"] == "ended":
        raise Rejected("code_mismatch_ended")
    if after.get("code_tries", 0) > record.get("code_tries", 0):
        raise Rejected("code_mismatch")
    return after


def end(registry, record, reason, data):
    lifecycle.check_seen(record, data.get("generation"), data.get("version"))
    after = lifecycle.ended(record, reason, time.time())
    if record["status"] in lifecycle.LIVE:
        authd("/admin/connections/end", record)
    save(registry, after)
    return after


# ---------- 邀请方 ----------

def owner_invite(registry, connection, _data):
    record, invite = lifecycle.invited(registry.get(connection), connection, peer_of(connection), time.time())
    save(registry, record)
    return {**lifecycle.public(record), "invite": invite}


def owner_confirm(registry, connection, data):
    return lifecycle.public(confirm(registry, existing(registry, connection), "inviter", data))


def owner_end(registry, connection, data):
    return lifecycle.public(end(registry, existing(registry, connection), "ended_by_inviter", data))


def owner_switch(status, authd_path):
    def act(registry, connection, data):
        record = existing(registry, connection)
        lifecycle.check_seen(record, data.get("generation"), data.get("version"))
        after = lifecycle.switched(record, status)
        authd(authd_path, record)
        save(registry, after)
        return lifecycle.public(after)
    return act


def owner_ticket(registry, connection, _data):
    record = existing(registry, connection)
    if record["status"] != "active":
        raise Rejected("not_active")
    ticket = authd("/admin/connections/ticket", record)
    # 票面值只转交，不落注册表；发票不算关系变化，版本不动
    save(registry, {**record, "tickets_issued": record["tickets_issued"] + 1})
    return ticket


def owner_peer_token(registry, connection, _data):
    record, token = lifecycle.given_side_token(existing(registry, connection))
    save(registry, record)
    return {**lifecycle.public(record), "side_token": token}


OWNER_ACTIONS = {"invite": owner_invite, "confirm": owner_confirm, "end": owner_end,
                 "quarantine": owner_switch("quarantined", "/admin/connections/revoke"),
                 "restore": owner_switch("active", "/admin/connections/restore"),
                 "ticket": owner_ticket, "peer-token": owner_peer_token}


# ---------- 被邀方 ----------

def _held(registry, data, hash_field):
    """按出示的口令认出是哪段关系。对不上、没这条、已结束，回的都一样，不给试探者信息。"""
    record = registry.get(str(data.get("connection", "")))
    if record is None or not lifecycle.holds(data.get("token"), record.get(hash_field)):
        raise Rejected("denied_token", 403)
    return record


def peer_accept(registry, data):
    record = _held(registry, data, "invite_hash")
    after, side_token = lifecycle.accepted(record, data.get("nonce"))
    save(registry, after)
    # 对方出了数，才亮出邀请方的数；被邀方拿它核对邀请里的承诺，自己算短码
    return {"connection": after["id"], "generation": after["generation"], "side_token": side_token,
            "inviter_nonce": after["inviter_nonce"], "expires_at": after["expires_at"]}


def _peer_view(record):
    """短码不给被邀方看：它得自己算，两边才算各算各的。"""
    return {k: v for k, v in lifecycle.public(record).items() if k != "code"}


def peer_state(registry, data):
    return _peer_view(_held(registry, data, "invitee_hash"))


def peer_confirm(registry, data):
    return _peer_view(confirm(registry, _held(registry, data, "invitee_hash"), "invitee", data))


def peer_end(registry, data):
    return _peer_view(end(registry, _held(registry, data, "invitee_hash"), "ended_by_invitee", data))


PEER_ACTIONS = {"/peer/accept": peer_accept, "/peer/state": peer_state,
                "/peer/confirm": peer_confirm, "/peer/end": peer_end}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _fmt, *_args):
        # 只记方法与路径，不记请求体：日志里永远不会有消息内容，也不会有口令
        print(f"cp {self.command} {self.path}", flush=True)

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise Rejected("bad_request", 400)
        return data

    def _owner_only(self):
        given = (self.headers.get("X-Main-Agent-Token") or "").encode()
        if not MAIN_AGENT_TOKEN or not hmac.compare_digest(given, MAIN_AGENT_TOKEN.encode()):
            raise Rejected("main_agent_token_required", 403)

    def _run(self, handle):
        try:
            self.send_json(200, handle())
        except Rejected as r:
            self.send_json(r.code, {"error": r.category})

    def do_GET(self):
        self._run(self._get)

    def do_POST(self):
        self._run(self._post)

    def _get(self):
        if self.path == "/health":
            return {"service": "control-plane", "ok": True}
        if self.path != "/connections":
            raise Rejected("not_found", 404)
        self._owner_only()
        with LOCK:
            return {"connections": listing()}

    def _post(self):
        data = self.read_json()
        if self.path in PEER_ACTIONS:
            with LOCK:
                return PEER_ACTIONS[self.path](load_registry(), data)
        self._owner_only()
        route = CONNECTION.match(self.path)
        if not route or route[2] not in OWNER_ACTIONS:
            raise Rejected("not_found", 404)
        with LOCK:
            return OWNER_ACTIONS[route[2]](load_registry(), route[1], data)


if __name__ == "__main__":
    missing = [n for n, t in (("VAULT_ADMIN_TOKEN", ADMIN_TOKEN), ("MAIN_AGENT_TOKEN", MAIN_AGENT_TOKEN)) if not t]
    if missing:
        raise SystemExit(f"缺口令，拒绝启动：{missing}")
    print(f"control-plane up on 127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
