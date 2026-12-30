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
import re
import secrets
import threading
import time
import traceback
from http.server import ThreadingHTTPServer

from httpjson import JsonHandler
from store import AuditLog, Vault, generation_of

TOKEN_TTL = 120  # 秒，规格上限
TICKET_TTL = 300  # 秒；准入票 5 分钟，对照原图 admission ticket 的有效期
DEFAULT_CONNECTION = "peer-link"  # v1 只有一个 peer 时的连接名，不带名字的请求都算它
CONNECTION_NAME = re.compile(r"[a-z0-9]{1,32}-link")
ALLOWED_OPS = {"fill_login"}  # 默认拒绝：没列出来的用途一律不批

# 真系统靠进程身份/mTLS 认登录代理，这里用共享令牌是已声明的简化。
LOGIN_AGENT_TOKEN = os.environ.get("LOGIN_AGENT_TOKEN", "")
VAULT_ADMIN_TOKEN = os.environ.get("VAULT_ADMIN_TOKEN", "")

LOCK = threading.RLock()  # 判断、改状态、记审计必须是一个整体，否则撤销和兑换会赛跑
ROOT = os.environ.get("AUTHD_ROOT", "/secrets")   # 测试时换成临时目录
AUDIT = AuditLog(os.path.join(ROOT, "audit.log"))
VAULT = Vault(ROOT)
TOKENS = {}  # use_token -> {entry_id, origin, session, expires, spent}，只在内存


def _pg_set_connection(alias, status, generation):
    """激活/隔离/恢复/结束同步落到系统状态库（sentinel 的执法数据源）。
    没配 AUTHD_PG_DSN 时跳过（本地引导模式）。"""
    dsn = os.environ.get("AUTHD_PG_DSN", "")
    if not dsn:
        return
    import psycopg
    with psycopg.connect(dsn, connect_timeout=5) as c:
        c.execute("insert into connections (alias, peer, status, generation) values (%s, %s, %s, %s) "
                  "on conflict (alias) do update set status=excluded.status, generation=excluded.generation",
                  (alias, alias.removesuffix("-link"), status, generation))


class Denied(Exception):
    """拒绝时只给类别，不给可供试探的细节。"""

    def __init__(self, category, code=403):
        super().__init__(category)
        self.category = category
        self.code = code


def token_matches(given, expected):
    # expected 为空说明没配置：失败即关闭，而不是“空口令也算对”
    return bool(expected) and hmac.compare_digest((given or "").encode(), expected.encode())


def required_text(data, key):
    """取一个必填的非空字符串，不合格按 400 拒绝。"""
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise Denied(f"bad_request: {key} required", 400)
    return value


def connection_entry(name):
    entry = VAULT.connection(name or DEFAULT_CONNECTION)
    if entry is None:
        raise Denied("denied_unknown_connection")
    if entry["status"] != "active":
        # 连接被撤销（隔离）或已结束，签名与验签一律拒绝：即刻生效
        raise Denied("denied_revoked")
    return entry


def sign(payload, connection=DEFAULT_CONNECTION):
    key = VAULT.open_secret(connection_entry(connection))
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


def _ticket_mac(entry, connection, expires, nonce):
    """票面写明代次：同一条连接上一代的票，换了代就验不过。"""
    key = VAULT.open_secret(entry)
    material = f"{connection}|{generation_of(entry)}|{expires}|{nonce}"
    return hmac.new(key, material.encode(), hashlib.sha256).hexdigest()


def mint_ticket(connection):
    entry = connection_entry(connection)
    nonce = secrets.token_hex(8)
    expires = int(time.time()) + TICKET_TTL
    return {"ticket": _ticket_mac(entry, connection, expires, nonce),
            "exp": expires, "nonce": nonce, "connection": connection,
            "generation": generation_of(entry)}


def current_generation(data):
    """这条连接现在是第几代。不在激活状态就拒绝。edge 每次提问前都来核对。"""
    return {"generation": generation_of(connection_entry(required_text(data, "connection")))}


def verify_generation(data):
    """已建立的加密会话是不是还属于现在这段关系。peer 每收一帧都来核对。"""
    try:
        return {"valid": data.get("generation") == current_generation(data)["generation"]}
    except Denied:
        return {"valid": False}


def verify_ticket(data):
    connection = data.get("connection", "")
    try:
        entry = connection_entry(connection)
    except Denied:
        return {"valid": False}
    if data.get("generation") != generation_of(entry):   # 旧代次、没写代次的一律不认
        return {"valid": False}
    mac = _ticket_mac(entry, connection, data.get("exp"), data.get("nonce"))
    genuine = hmac.compare_digest(mac.encode(), str(data.get("ticket", "")).encode())
    return {"valid": genuine and int(data.get("exp", 0)) > int(time.time())}


def request_use(data):
    entry_id, origin, op = (required_text(data, k) for k in ("entry_id", "origin", "op"))
    with LOCK:
        entry = VAULT.get(entry_id)
        denied = _use_denial(entry, origin, op)
        if denied:
            # 请求里自称的 id / origin 是外来文本，不写进审计
            AUDIT.append("use_denied", entry, denied)
            raise Denied(denied)
        _forget_old_tokens()
        AUDIT.append("use_requested", entry)
        token = secrets.token_hex(16)  # 128 位
        session = secrets.token_hex(16)  # 本次填充会话的标识，由盒子发，兑换时必须原样带回
        TOKENS[token] = {"entry_id": entry_id, "origin": origin, "session": session,
                         "expires": time.monotonic() + TOKEN_TTL, "spent": False}
        return {"use_token": token, "session": session, "expires_in": TOKEN_TTL}


def _use_denial(entry, origin, op):
    """这条登录能不能拿去用：不能就返回拒绝类别，能就返回 None。"""
    if entry is None:
        return "denied_policy"
    if entry["status"] != "active":
        return "denied_revoked"
    if origin != entry["bound_origin"]:  # 精确一致：子域、相似域名、大小写变体都不认
        return "denied_origin_mismatch"
    if entry["kind"] != "password" or op not in ALLOWED_OPS:
        return "denied_policy"
    return None


def _forget_old_tokens():
    """用过/过期的令牌多留一个 TTL，好让重放尝试能对上是哪条。"""
    now = time.monotonic()
    for old in [t for t, record in TOKENS.items() if now > record["expires"] + TOKEN_TTL]:
        del TOKENS[old]


def redeem(data, agent_token):
    use_token, session = required_text(data, "use_token"), required_text(data, "session")
    with LOCK:
        grant = TOKENS.get(use_token)
        entry = VAULT.get(grant["entry_id"]) if grant else None
        first_try = grant is not None and not grant["spent"]
        if grant:
            grant["spent"] = True  # 先焚后验：身份、会话、时效任一不符，令牌也作废
        denied = _redeem_denial(grant if first_try else None, entry, session, agent_token)
        if denied:
            # 条目已删时仍按令牌里的 id 记账，好让这次尝试能对上是哪条
            AUDIT.append("use_denied", entry or (grant and {"id": grant["entry_id"], "label": None}), denied)
            raise Denied(denied)

        login = json.loads(VAULT.open_secret(entry))
        receipt = AUDIT.append("use_redeemed", entry)  # 先记账再交付：审计写不进去就不给
        return {"username": login["username"], "password": login["password"],
                "username_hint": entry["username_hint"], "receipt": receipt}


def _redeem_denial(grant, entry, session, agent_token):
    """能不能兑换：不能就返回拒绝类别。grant 为 None = 没有这张令牌，或已经用过。"""
    if not token_matches(agent_token, LOGIN_AGENT_TOKEN):
        return "denied_caller"
    if (grant is None or time.monotonic() > grant["expires"]
            or not hmac.compare_digest(session.encode(), grant["session"].encode())):
        return "denied_token"
    if entry is None or entry["status"] != "active":  # 发令牌之后才删除的，也要立即生效
        return "denied_revoked"
    if grant["origin"] != entry["bound_origin"]:
        return "denied_origin_mismatch"
    return None


def create_entry(data):
    label, username = required_text(data, "label"), required_text(data, "username")
    password, origin = required_text(data, "password"), required_text(data, "bound_origin")
    with LOCK:
        try:
            entry = VAULT.add_password(label, username, password, origin)
        except ValueError as e:
            raise Denied(f"bad_request: {e}", 400)
        AUDIT.append("entry_created", entry)
    return {"entry_id": entry["id"]}


def password_entry(data):
    """取一条可由用户管理的登录条目。调用方须持锁。"""
    entry = VAULT.get(required_text(data, "entry_id"))
    if entry is None:
        raise Denied("not_found", 404)
    if entry["kind"] != "password":
        # 内置的连接密钥没有轮换接口，动了它整套投递就永久断了，所以明确拒绝
        raise Denied("bad_request: builtin entry is read-only", 400)
    return entry


def update_entry(data):
    fields = ("label", "bound_origin", "username", "password")
    # 没传 = 不变；传了就必须是非空字符串
    changes = {k: required_text(data, k) for k in fields if k in data}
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


def switch_connection(data, target):
    """隔离（revoked）/恢复（active）一条连接：控制面的 quarantine 开关最终落在这里。
    已结束的连接不能靠恢复复活，只能重新邀请，走新的一代。"""
    name, generation = required_text(data, "connection"), required_generation(data)
    with LOCK:
        entry = VAULT.connection(name)
        if entry is None:
            raise Denied("not_found", 404)
        if generation != generation_of(entry):
            raise Denied("stale_generation", 409)
        if entry["status"] == "ended":
            raise Denied("already_ended", 409)
        if entry["status"] != target:
            _change_connection(name, {**entry, "status": target},
                               "connection_revoked" if target == "revoked" else "connection_restored")
    return {"connection": name, "status": target}


def required_generation(data):
    value = data.get("generation")
    if type(value) is not int or value < 1:
        raise Denied("bad_request: generation required", 400)
    return value


def activate_connection(data):
    """双方都确认了：开始新的一代，换新钥匙。代次只增不减。
    同一代已经激活过就直接算成，控制面断在半路可以重来。"""
    name, generation = required_text(data, "connection"), required_generation(data)
    if not CONNECTION_NAME.fullmatch(name):
        raise Denied("bad_request: connection name", 400)
    with LOCK:
        entry = VAULT.connection(name)
        same = entry is not None and generation == generation_of(entry)
        if not (same and entry["status"] == "active"):
            if entry is not None and entry["status"] != "ended":
                raise Denied("still_connected", 409)
            if entry is not None and generation <= generation_of(entry):
                raise Denied("stale_generation", 409)
            _change_connection(name, VAULT.next_connection(name, generation), "connection_activated")
    return {"connection": name, "status": "active", "generation": generation}


def end_connection(data):
    """结束一代关系。报的代次必须就是现在这一代，免得迟到的「断开」断掉新关系。"""
    name, generation = required_text(data, "connection"), required_generation(data)
    with LOCK:
        entry = VAULT.connection(name)
        if entry is None:
            raise Denied("not_found", 404)
        if generation != generation_of(entry):
            raise Denied("stale_generation", 409)
        if entry["status"] != "ended":
            _change_connection(name, {**entry, "status": "ended"}, "connection_ended")
    return {"connection": name, "status": "ended", "generation": generation}


def _change_connection(name, entry, event):
    """条目和系统状态库要么都改，要么都不改；改成了才记审计。调用方须持锁。"""
    before = VAULT.get(entry["id"])
    VAULT.put(entry)
    try:
        _pg_set_connection(name, entry["status"], generation_of(entry))
    except Exception as e:
        if before is None:
            VAULT.delete(entry)
        else:
            VAULT.put(before)
        raise Denied("pg_sync_failed", 502) from e
    AUDIT.append(event, entry, f"generation {generation_of(entry)}")


class Base(JsonHandler):
    """两个面共用：把 get()/post() 的返回值或拒绝变成响应。"""

    def read_json(self):
        try:
            data = super().read_json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise Denied("bad_request: JSON object required", 400)
        return data

    def _run(self, handler):
        try:
            self.send_json(200, handler())
        except Denied as d:
            self.send_json(d.code, {"error": d.category})
        except Exception as e:
            # 异常文本可能带着数据，所以日志只记类型和位置，响应什么都不说
            where = traceback.extract_tb(e.__traceback__)[-1]
            print(f"internal error: {type(e).__name__} at {where.name}:{where.lineno}", flush=True)
            self.send_json(500, {"error": "internal_error"})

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
            return {"service": "authd", "secret_fingerprint": fingerprint()}
        if self.path == "/entries":
            with LOCK:
                return {"entries": VAULT.public_list()}
        raise Denied("no such operation", 404)

    def post(self):
        data = self.read_json()
        if self.path == "/sign":
            return {"proof": sign(data.get("payload", ""), data.get("connection", DEFAULT_CONNECTION))}
        if self.path == "/verify":
            try:
                good = sign(data.get("payload", ""), data.get("connection", DEFAULT_CONNECTION))
            except Denied:
                return {"valid": False}
            return {"valid": hmac.compare_digest(good.encode(), data.get("proof", "").encode())}
        if self.path == "/ticket":
            return mint_ticket(data.get("connection", ""))
        if self.path == "/verify-ticket":
            return verify_ticket(data)
        if self.path == "/generation":
            return current_generation(data)
        if self.path == "/verify-generation":
            return verify_generation(data)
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
        data = self.read_json()
        self._auth()
        if self.path == "/admin/entries":
            return create_entry(data)
        if self.path == "/admin/entries/update":
            return update_entry(data)
        if self.path == "/admin/entries/delete":
            return delete_entry(data)
        if self.path == "/admin/connections/ticket":
            # 控制面（VM 外）经这条管理通道领票，再交给 edge 用
            return mint_ticket(required_text(data, "connection"))
        if self.path == "/admin/connections/revoke":
            return switch_connection(data, "revoked")
        if self.path == "/admin/connections/restore":
            return switch_connection(data, "active")
        if self.path == "/admin/connections/activate":
            return activate_connection(data)
        if self.path == "/admin/connections/end":
            return end_connection(data)
        raise Denied("no such operation", 404)


if VAULT.created_peer_link:
    AUDIT.append("entry_created", VAULT.peer_link())


def fingerprint():
    return hashlib.sha256(VAULT.open_secret(VAULT.peer_link())).hexdigest()[:12]


if __name__ == "__main__":
    print(f"authd v2 up, secret fingerprint={fingerprint()}", flush=True)
    threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", 8007), AdminFace).serve_forever,
                     daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8001), UseFace).serve_forever()
