#!/usr/bin/env python3
"""hatch-authd v2 的教学版实现（仅用 Python 标准库）：条目化的安全盒。

对照 docs/secure-vault-spec.md，两个面、两套凭据，互不通用：
- 使用面 :8001  /entries /request-use /redeem，以及 v1 的 /sign /verify /info /health
- 写入面 :8007  /admin/*，只给用户本人的客户端用（compose 只映射到宿主机回环）

“用，而不是读”：全系统只有 /redeem 会返回明文，而且只给登录代理。

已声明的简化：
- 加密是教学版 AEAD 替代构造（见 crypto.py），真系统用 AES-256-GCM / XChaCha20-Poly1305
- KEK 是卷里的一个文件，真系统放 HSM / KMS
- 登录代理的身份靠共享令牌，真系统靠进程身份（cgroup / pidfd）或 mTLS
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from store import AuditLog, Vault

TOKEN_TTL = 120  # 秒，规格上限
ALLOWED_OPS = {"fill_login"}  # 默认拒绝：没列出来的用途一律不批

# 真系统靠进程身份/mTLS 认登录代理，这里用共享令牌是已声明的简化。
LOGIN_AGENT_TOKEN = os.environ.get("LOGIN_AGENT_TOKEN", "")
VAULT_ADMIN_TOKEN = os.environ.get("VAULT_ADMIN_TOKEN", "")

LOCK = threading.RLock()  # 判断、改状态、记审计必须是一个整体，否则撤销和兑换会赛跑
AUDIT = AuditLog("/secrets/audit.log")
VAULT = Vault("/secrets")
TOKENS = {}  # use_token -> {entry_id, origin, session, expires, spent}，只在内存


def _pg_set_connection_status(alias, status):
    """隔离/恢复同步落到系统状态库（sentinel 的执法数据源）。
    没配 AUTHD_PG_DSN 时跳过（本地引导模式）。"""
    dsn = os.environ.get("AUTHD_PG_DSN", "")
    if not dsn:
        return
    import psycopg
    with psycopg.connect(dsn, connect_timeout=5) as c:
        c.execute("update connections set status=%s where alias=%s",
                  (status, alias))


class Denied(Exception):
    """拒绝时只给类别，不给可供试探的细节。"""

    def __init__(self, category, code=403):
        super().__init__(category)
        self.category = category
        self.code = code


def token_matches(given, expected):
    # expected 为空说明没配置：失败即关闭，而不是“空口令也算对”
    return bool(expected) and hmac.compare_digest((given or "").encode(), expected.encode())


def text(data, key):
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise Denied(f"bad_request: {key} required", 400)
    return value


def connection_entry(name):
    entry = VAULT.connection(name or "peer-link")
    if entry is None:
        raise Denied("denied_unknown_connection")
    if entry["status"] != "active":
        # 连接被撤销（隔离）后，签名与验签一律拒绝：撤销即刻生效
        raise Denied("denied_revoked")
    return entry


def sign(payload, connection="peer-link"):
    key = VAULT.open_secret(connection_entry(connection))
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


TICKET_TTL = 300  # 准入票 5 分钟，对照原图 admission ticket 的有效期


def mint_ticket(connection):
    entry = connection_entry(connection)
    key = VAULT.open_secret(entry)
    nonce = secrets.token_hex(8)
    exp = int(time.time()) + TICKET_TTL
    mac = hmac.new(key, f"{connection}|{exp}|{nonce}".encode(), hashlib.sha256).hexdigest()
    return {"ticket": mac, "exp": exp, "nonce": nonce, "connection": connection}


def verify_ticket(data):
    connection = data.get("connection", "")
    try:
        entry = connection_entry(connection)
    except Denied:
        return {"valid": False}
    key = VAULT.open_secret(entry)
    mac = hmac.new(key, f"{connection}|{data.get('exp')}|{data.get('nonce')}".encode(),
                   hashlib.sha256).hexdigest()
    ok = hmac.compare_digest(mac.encode(), str(data.get("ticket", "")).encode())
    return {"valid": bool(ok and int(data.get("exp", 0)) > int(time.time()))}


def request_use(data):
    entry_id, origin, op = text(data, "entry_id"), text(data, "origin"), text(data, "op")
    with LOCK:
        entry = VAULT.get(entry_id)
        if entry is None:
            denied = "denied_policy"
        elif entry["status"] != "active":
            denied = "denied_revoked"
        elif origin != entry["bound_origin"]:  # 精确一致：子域、相似域名、大小写变体都不认
            denied = "denied_origin_mismatch"
        elif entry["kind"] != "password" or op not in ALLOWED_OPS:
            denied = "denied_policy"
        else:
            denied = None
        if denied:
            # 请求里自称的 id / origin 是外来文本，不写进审计
            AUDIT.append("use_denied", entry, denied)
            raise Denied(denied)

        now = time.monotonic()
        for old in [t for t, r in TOKENS.items() if now > r["expires"] + TOKEN_TTL]:
            del TOKENS[old]  # 用过/过期的多留一个 TTL，好让重放尝试能对上是哪条
        AUDIT.append("use_requested", entry)
        token = secrets.token_hex(16)  # 128 位
        session = secrets.token_hex(16)  # 本次填充会话的标识，由盒子发，兑换时必须原样带回
        TOKENS[token] = {"entry_id": entry_id, "origin": origin, "session": session,
                         "expires": now + TOKEN_TTL, "spent": False}
        return {"use_token": token, "session": session, "expires_in": TOKEN_TTL}


def redeem(data, agent_token):
    use_token, session = text(data, "use_token"), text(data, "session")
    with LOCK:
        rec = TOKENS.get(use_token)
        entry = VAULT.get(rec["entry_id"]) if rec else None
        already_spent = rec is None or rec["spent"]
        if rec:
            rec["spent"] = True  # 先焚后验：身份、会话、时效任一不符，令牌也作废

        if not token_matches(agent_token, LOGIN_AGENT_TOKEN):
            denied = "denied_caller"
        elif (already_spent or time.monotonic() > rec["expires"]
              or not hmac.compare_digest(session.encode(), rec["session"].encode())):
            denied = "denied_token"
        elif entry is None or entry["status"] != "active":  # 发令牌之后才删除的，也要立即生效
            denied = "denied_revoked"
        elif rec["origin"] != entry["bound_origin"]:
            denied = "denied_origin_mismatch"
        else:
            denied = None
        if denied:
            # 条目已删时仍按令牌里的 id 记账，好让这次尝试能对上是哪条
            AUDIT.append("use_denied", entry or (rec and {"id": rec["entry_id"], "label": None}), denied)
            raise Denied(denied)

        login = json.loads(VAULT.open_secret(entry))
        receipt = AUDIT.append("use_redeemed", entry)  # 先记账再交付：审计写不进去就不给
        return {"username": login["username"], "password": login["password"],
                "username_hint": entry["username_hint"], "receipt": receipt}


def create_entry(data):
    label, username = text(data, "label"), text(data, "username")
    password, origin = text(data, "password"), text(data, "bound_origin")
    with LOCK:
        try:
            entry = VAULT.add_password(label, username, password, origin)
        except ValueError as e:
            raise Denied(f"bad_request: {e}", 400)
        AUDIT.append("entry_created", entry)
    return {"entry_id": entry["id"]}


def password_entry(data):
    """取一条可由用户管理的登录条目。调用方须持锁。"""
    entry = VAULT.get(text(data, "entry_id"))
    if entry is None:
        raise Denied("not_found", 404)
    if entry["kind"] != "password":
        # 内置的连接密钥没有轮换接口，动了它整套投递就永久断了，所以明确拒绝
        raise Denied("bad_request: builtin entry is read-only", 400)
    return entry


def update_entry(data):
    fields = ("label", "bound_origin", "username", "password")
    # 没传 = 不变；传了就必须是非空字符串
    changes = {k: text(data, k) for k in fields if k in data}
    if not changes:
        raise Denied("bad_request: nothing to update", 400)
    with LOCK:
        entry = password_entry(data)
        try:
            entry = VAULT.update_password(entry, **changes)
        except ValueError as e:
            raise Denied(f"bad_request: {e}", 400)
        AUDIT.append("entry_updated", entry, "changed: " + ",".join(changes))  # 只记改了哪几项
    return {"entry_id": entry["id"]}


def delete_entry(data):
    """撤销即删除：条目立即消失，已发出的令牌随之作废，只在审计里留墓碑。"""
    with LOCK:
        entry = password_entry(data)
        VAULT.delete(entry)
        AUDIT.append("entry_deleted", entry)
    return {"entry_id": entry["id"], "deleted": True}


class Base(BaseHTTPRequestHandler):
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
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise Denied("bad_request: JSON object required", 400)
        return data

    def _run(self, handler):
        try:
            self._json(200, handler())
        except Denied as d:
            self._json(d.code, {"error": d.category})
        except Exception as e:
            # 异常文本可能带着数据，所以日志只记类型和位置，响应什么都不说
            where = traceback.extract_tb(e.__traceback__)[-1]
            print(f"internal error: {type(e).__name__} at {where.name}:{where.lineno}", flush=True)
            self._json(500, {"error": "internal_error"})

    def do_GET(self):
        self._run(self.get)

    def do_POST(self):
        self._run(self.post)


class UseFace(Base):
    """使用面 :8001。这里没有任何写入接口。"""

    def get(self):
        if self.path == "/health":
            return {"service": "authd", "ok": True}
        if self.path == "/info":
            # 只给指纹（用来核对“还是同一把钥匙”），永不给出密钥本身
            return {"service": "authd", "secret_fingerprint": FINGERPRINT}
        if self.path == "/entries":
            with LOCK:
                return {"entries": VAULT.public_list()}
        raise Denied("no such operation", 404)

    def post(self):
        data = self._body()
        if self.path == "/sign":
            return {"proof": sign(data.get("payload", ""), data.get("connection", "peer-link"))}
        if self.path == "/verify":
            try:
                good = sign(data.get("payload", ""), data.get("connection", "peer-link"))
            except Denied:
                return {"valid": False}
            return {"valid": hmac.compare_digest(good.encode(), data.get("proof", "").encode())}
        if self.path == "/ticket":
            return mint_ticket(data.get("connection", ""))
        if self.path == "/verify-ticket":
            return verify_ticket(data)
        if self.path == "/request-use":
            return request_use(data)
        if self.path == "/redeem":
            return redeem(data, self.headers.get("X-Login-Agent-Token"))
        raise Denied("no such operation", 404)


class AdminFace(Base):
    """写入面 :8007。模拟“用户本人在客户端直写”，每个请求都要管理口令。"""

    def _auth(self):
        if not token_matches(self.headers.get("X-Admin-Token"), VAULT_ADMIN_TOKEN):
            raise Denied("denied_admin")

    def get(self):
        self._auth()
        with LOCK:
            if self.path == "/admin/entries":
                return {"entries": VAULT.public_list()}
            if self.path == "/admin/audit":
                return AUDIT.read()
        raise Denied("no such operation", 404)

    def post(self):
        data = self._body()
        self._auth()
        if self.path == "/admin/entries":
            return create_entry(data)
        if self.path == "/admin/entries/update":
            return update_entry(data)
        if self.path == "/admin/entries/delete":
            return delete_entry(data)
        if self.path == "/admin/connections/ticket":
            # 控制面（VM 外）经这条管理通道领票，再交给 edge 用
            return mint_ticket(text(data, "connection"))
        if self.path in ("/admin/connections/revoke", "/admin/connections/restore"):
            # 隔离/恢复一条连接：控制面的 quarantine 开关最终落在这里
            entry = VAULT.connection(text(data, "connection"))
            if entry is None:
                raise Denied("not_found", 404)
            target = "revoked" if self.path.endswith("revoke") else "active"
            with LOCK:
                if entry["status"] != target:
                    prev = entry["status"]
                    VAULT.set_status(entry, target)
                    try:
                        _pg_set_connection_status(data["connection"], target)
                    except Exception:
                        VAULT.set_status(entry, prev)
                        raise Denied("pg_sync_failed", 502)
                    AUDIT.append("connection_revoked" if target == "revoked"
                                 else "connection_restored",
                                 {**entry, "status": target})
            return {"connection": data["connection"], "status": target}
        raise Denied("no such operation", 404)


if VAULT.created_peer_link:
    AUDIT.append("entry_created", VAULT.peer_link())
FINGERPRINT = hashlib.sha256(VAULT.open_secret(VAULT.peer_link())).hexdigest()[:12]

if __name__ == "__main__":
    print(f"authd v2 up, secret fingerprint={FINGERPRINT}", flush=True)
    threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", 8007), AdminFace).serve_forever,
                     daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8001), UseFace).serve_forever()
