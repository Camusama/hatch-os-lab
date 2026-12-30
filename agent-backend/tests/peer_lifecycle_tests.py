#!/usr/bin/env python3
"""同伴关系的生命周期，从头走到尾：真的控制面、authd、peer 和 edge 会话，走 HTTP；只有推理和 sentinel 的转发是替身。
不连任何真服务：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/peer_lifecycle_tests.py
"""
import importlib.util
import json
import os
import pathlib
import stat
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[2]
TMP = tempfile.mkdtemp()
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def load(folder, module):
    for name in ("httpjson", "transport", "upstream", "store", "crypto"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(ROOT / folder))
    spec = importlib.util.spec_from_file_location(f"{folder.replace('/', '_')}_{module}", ROOT / folder / f"{module}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    sys.path.pop(0)
    return loaded


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"


def http(url, body=None, headers=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


os.environ.update(AUTHD_ROOT=TMP + "/vault", VAULT_ADMIN_TOKEN="admin", MAIN_AGENT_TOKEN="main", PEER_NAME="carol",
                  PEER_REQUIRE_TRANSPORT="1", CONTROLPLANE_TEST_PEERS="carol", HATCH_PEER_HOME=TMP + "/peer",
                  CONTROLPLANE_STATE=TMP + "/state/registry.json")
authd = load("services/authd", "app")
db = {}
authd._pg_set_connection = lambda alias, status, generation: db.__setitem__(alias, (status, generation))
use, os.environ["AUTHD_ADMIN_URL"] = serve(authd.UseFace), serve(authd.AdminFace)
cp = load("controlplane", "server")
clock = [cp.time.time()]
cp.time = type("Clock", (), {"time": staticmethod(lambda: clock[0])})
cp_url = os.environ["CONTROLPLANE_URL"] = serve(cp.Handler)
side = load("tools", "peer_side")
peer, edge = load("services/peer", "app"), load("services/edge", "peer_session")
edge.AUTHD = use
edge.PEERS["carol"] = serve(peer.Handler)
edge.sign = lambda payload, connection: edge.call(use + "/sign", {"payload": payload, "connection": connection})["proof"]
ROUTES = {"verify_ticket": "/verify-ticket", "verify_proof": "/verify", "verify_generation": "/verify-generation"}
peer.ask_sentinel = lambda path, obj: ({"reply": "答" + obj["payload"]["text"]} if obj["action"] == "infer"
                                       else http(use + ROUTES[obj["action"]], obj["payload"])[1])
MAIN = {"X-Main-Agent-Token": "main"}


def owner(action, connection="carol-link", **body):
    code, answer = http(f"{cp_url}/connections/{connection}/{action}", body, MAIN)
    return answer if code == 200 else (code, answer["error"])


def now(connection="carol-link"):
    return next(c for c in http(cp_url + "/connections", headers=MAIN)[1]["connections"] if c["id"] == connection)


def seen(connection="carol-link"):
    return {k: now(connection)[k] for k in ("generation", "version")}


def refused(call, *args):
    try:
        call(*args)
        return "通过了"
    except side.Refused as e:
        return str(e)


def ask(name="carol"):
    try:
        return edge.ask(name, "在吗")[f"{name}_reply"]
    except edge.UpstreamDenied as e:
        return e.code, e.body["error"]


def connect():
    peer_name, code = side.accept(owner("invite")["invite"])
    side.confirm(peer_name, now()["code"])
    return owner("confirm", generation=now()["generation"], code=code)


# ---- 1 写死的两位迁进来
check("alice / bob 迁成已激活、第 1 代；没连过的同伴是 none",
      {c["id"]: (c["status"], c["generation"]) for c in http(cp_url + "/connections", headers=MAIN)[1]["connections"]},
      {"bob-link": ("active", 1), "alice-link": ("active", 1), "carol-link": ("none", 0)})
key_before = authd.fingerprint()
check("隔离：authd、状态库、注册表三处一致", (owner("quarantine", "bob-link", **seen("bob-link"))["status"], db["bob-link"],
      http(use + "/generation", {"connection": "bob-link"})), ("quarantined", ("revoked", 1), (403, {"error": "denied_revoked"})))
check("恢复：同一代、同一把钥匙", (owner("restore", "bob-link", **seen("bob-link"))["generation"], db["bob-link"],
      authd.fingerprint() == key_before), (1, ("active", 1), True))
check("领票还能用，发票不动版本", (owner("ticket", "alice-link")["generation"], now("alice-link")["version"],
      now("alice-link")["tickets_issued"]), (1, 1, 1))

# ---- 2 两侧的门
check("邀请方的门：不带口令一律 403", {http(cp_url + p, b)[0] for p, b in (
      ("/connections", None), *((f"/connections/carol-link/{a}", {}) for a in cp.OWNER_ACTIONS))}, {403})
check("不认识的同伴邀请不了", (owner("invite", "dave-link"), owner("invite", "peer-link")), ((404, "unknown_connection"),) * 2)
check("已经连着的不能再邀请", owner("invite", "bob-link"), (409, "already_connected"))

# ---- 3 邀请：7 天、只能用一次
first = owner("invite")
check("邀请期 7 天", first["expires_at"] - int(clock[0]), 7 * 24 * 3600)
check("没激活之前 authd 里没有这条连接，问不了", (authd.VAULT.connection("carol-link"), ask()), (None, (403, "denied_unknown_connection")))
check("注册表里不存邀请口令，文件只有本人可读", (side.pairing.unpack_invite(first["invite"])["token"] in pathlib.Path(cp.STATE_PATH).read_text(),
      stat.S_IMODE(os.stat(cp.STATE_PATH).st_mode)), (False, 0o600))
_, code = side.accept(first["invite"])
check("两边各自算出的短码一样", code, now()["code"])
check("同一封邀请用第二次：拒绝", refused(side.accept, first["invite"]), "denied_token")
check("看不到对方的短码：被邀方查状态时不给", "code" in side.state("carol"), False)

# ---- 4 短码对不上不激活
wrong = f"{(int(code.replace(' ', '')) + 1) % 1000000:06d}"
check("被邀方听来的对不上：本地就拦下", refused(side.confirm, "carol", wrong), "code differs from the one computed here, not confirmed")
check("邀请方填错：不确认", (owner("confirm", generation=1, code=wrong), now()["confirmed"]), ((409, "code_mismatch"), []))
check("不填也不行", owner("confirm", generation=1), (409, "code_mismatch"))
check("错满三次：整段作废", (owner("confirm", generation=1, code=wrong), now()["status"], now()["end_reason"]),
      ((409, "code_mismatch_ended"), "ended", "code_mismatch"))
check("作废后拿对的码也激活不了", (owner("confirm", generation=1, code=code), refused(side.confirm, "carol", code)), ((409, "not_pending"), "denied_token"))

# ---- 5 过期
late = owner("invite")
clock[0] += 7 * 24 * 3600
check("满 7 天：邀请作废", (now()["status"], now()["end_reason"], refused(side.accept, late["invite"])), ("ended", "invite_expired", "denied_token"))
held = side.accept(owner("invite")["invite"])
clock[0] += 7 * 24 * 3600
check("接受了但 7 天没确认完，也作废", (now()["status"], owner("confirm", generation=3, code=held[1])), ("ended", (409, "not_pending")))

# ---- 6 双方确认才激活
_, code = side.accept(owner("invite")["invite"])
check("只有邀请方确认：还没激活", (owner("confirm", generation=4, code=code)["status"], ask()), ("pending", (403, "denied_unknown_connection")))
check("一方重复确认不算两方", owner("confirm", generation=4, code=code)["confirmed"], ["inviter"])
check("对方也确认：激活，三处都是第 4 代", (side.confirm("carol", now()["code"])["status"], db["carol-link"], ask()),
      ("active", ("active", 4), "答在吗"))
check("激活后注册表里没有配对用的数", [k for k in ("inviter_nonce", "invitee_nonce", "invite_hash")
      if k in json.loads(pathlib.Path(cp.STATE_PATH).read_text())["connections"][-1]], [])

# ---- 7 结束，旧票作废
ticket = {**http(use + "/ticket", {"connection": "carol-link"})[1]}
old_proof = http(use + "/sign", {"connection": "carol-link", "payload": "x"})[1]["proof"]
old_session, old_ticket = dict(edge._sessions["carol"]), dict(edge._tickets["carol-link"])
check("票当下有效；抹掉代次、改成别的代次都不认", [http(use + "/verify-ticket", t)[1]["valid"] for t in (
      ticket, {k: v for k, v in ticket.items() if k != "generation"}, {**ticket, "generation": 5})], [True, False, False])
stale = seen()
check("结束要报代次和版本：不报 400，旧版本、旧代次 409", (owner("end"), owner("end", generation=4, version=stale["version"] - 1),
      owner("end", generation=3, version=stale["version"])), ((400, "generation_required"), (409, "stale_version"), (409, "stale_generation")))
check("被邀方结束", (side.end("carol")["status"], now()["end_reason"], db["carol-link"]), ("ended", "ended_by_invitee", ("ended", 4)))
check("旧票被拒，也问不了、签不了", (http(use + "/verify-ticket", ticket)[1], ask(), http(use + "/sign", {"connection": "carol-link"})[0]),
      ({"valid": False}, (403, "denied_revoked"), 403))
check("结束了不能靠恢复复活", (owner("restore", **seen()), http(os.environ["AUTHD_ADMIN_URL"] + "/admin/connections/restore",
      {"connection": "carol-link", "generation": 4}, {"X-Admin-Token": "admin"})), ((409, "not_active"), (409, {"error": "already_ended"})))

# ---- 8 重新邀请，代次 +1，新旧分得清
check("重新连上是第 5 代", (connect()["generation"], db["carol-link"], ask()), (5, ("active", 5), "答在吗"))
check("上一代的票和证明，没过期也不认", (ticket["exp"] > authd.time.time(), http(use + "/verify-ticket", ticket)[1],
      http(use + "/verify-ticket", {**ticket, "generation": 5})[1],
      http(use + "/verify", {"connection": "carol-link", "payload": "x", "proof": old_proof})[1]),
      (True, {"valid": False}, {"valid": False}, {"valid": False}))
check("迟到的旧「断开」断不掉新关系", (owner("end", **stale), http(os.environ["AUTHD_ADMIN_URL"] + "/admin/connections/end",
      {"connection": "carol-link", "generation": 4}, {"X-Admin-Token": "admin"})[0], now()["status"]), ((409, "stale_generation"), 409, "active"))
fresh = dict(edge._sessions["carol"])
edge._sessions["carol"], edge._tickets["carol-link"] = dict(old_session), dict(old_ticket)
check("edge 手里还留着上一代的会话和票：自己换新的", (ask(), edge._sessions["carol"]["generation"]), ("答在吗", 5))
frame = edge.transport.aead_encrypt(old_session["ask_key"], old_session["seq"], b'{"text": "x"}')
try:
    http(edge.PEERS["carol"] + "/transport/msg", {"session_id": old_session["session_id"], "frame": frame})
    silent = False
except (ConnectionError, urllib.error.URLError, __import__("http").client.HTTPException):
    silent = True
check("绕过 edge、直接拿上一代会话发帧：peer 静默拒绝并丢掉它", (silent, old_session["session_id"] in peer.SESSIONS), (True, False))
check("历史留着每一代怎么结束的", [(h["generation"], h["end_reason"]) for h in now()["history"]],
      [(1, "code_mismatch"), (2, "invite_expired"), (3, "invite_expired"), (4, "ended_by_invitee")])

# ---- 9 断在半路
real, broken = authd._pg_set_connection, [1]
authd._pg_set_connection = lambda *a: 1 / 0
check("状态库写不进：结束失败，两边都没变", (owner("end", **seen()), now()["status"], ask()), ((502, "authd_unreachable_or_refused"), "active", "答在吗"))
authd._pg_set_connection = real
http(os.environ["AUTHD_ADMIN_URL"] + "/admin/connections/end", {"connection": "carol-link", "generation": 5}, {"X-Admin-Token": "admin"})
check("authd 已办成、控制面没记上：重来一次就对齐", (now()["status"], owner("end", **seen())["status"]), ("active", "ended"))

# ---- 10 老同伴
token = owner("peer-token", "bob-link")["side_token"]
check("老同伴补一把自己那侧的口令，只补一次", owner("peer-token", "bob-link"), (409, "side_token_exists_or_not_active"))
check("凭它也能自己结束", http(cp_url + "/peer/end", {"connection": "bob-link", "token": token, **seen("bob-link")})[1]["status"], "ended")
check("alice 不受影响", (now("alice-link")["status"], http(use + "/generation", {"connection": "alice-link"})[1]), ("active", {"generation": 1}))
check("审计链完整，记下了每次激活和结束", (authd.AUDIT.read()["chain_ok"], sum(r["event"] in ("connection_activated", "connection_ended")
      for r in authd.AUDIT.read()["audit"])), (True, 5))
check("重启后读回来的是同一份", {k: v["generation"] for k, v in cp.load_registry().items()}, {"bob-link": 1, "alice-link": 1, "carol-link": 5})

print("失败", BAD, flush=True)
os._exit(bool(BAD))
