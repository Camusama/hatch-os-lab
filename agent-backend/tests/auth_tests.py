"""鉴权中间件 + RLS 归属隔离的测试。只许对着一次性本地库跑（已执行 db/migrations）：

  tests/run_db.sh      # 起一次性库、建表、跑本文件、销毁

JWT 由本文件自建的密钥签发，JWKS 起在本机随机端口；不连 Supabase，不用任何真实凭证。
"""
import http.server
import json
import os
import pathlib
import sys
import threading
import time

DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN or "localhost" in DSN, "只许对着本地一次性库跑"
OWNER, OTHER = os.environ["TEST_OWNER_UID"], os.environ["TEST_OTHER_UID"]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

import jwt  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

KEY, ROGUE = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
JWK = {**json.loads(jwt.algorithms.ECAlgorithm.to_jwk(KEY.public_key())),
       "kid": "k1", "alg": "ES256", "use": "sig"}
seen: list[tuple[str, str]] = []
jwks_down: list[bool] = []   # 非空 = 登录公钥拉不到


class Fake(http.server.BaseHTTPRequestHandler):
    """一个进程扮两个角色：Supabase 的 JWKS，和编排服务的 /threads（记下收到的凭证）。"""

    def _send(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if jwks_down:
            return self.send_error(500)
        self._send({"keys": [JWK]})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        seen.append((self.path, self.headers.get("authorization", "")))
        self._send({"thread_id": f"t-{len(seen)}"})

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"
os.environ.update(DATABASE_URL=DSN, SUPABASE_URL=BASE, SUBAGENT_BASE_URL=BASE,
                  AUTH_ALLOWED_EMAILS="owner@example.com, second@example.com",
                  AUTH_OWNER_UID=OWNER, INTERNAL_API_TOKEN="test-internal")

from starlette.testclient import TestClient  # noqa: E402
from agent.api import auth
from agent.api.auth import AuthMiddleware  # noqa: E402
from agent.api.hub import build_app  # noqa: E402
from agent.common import db  # noqa: E402

app = build_app()   # 与 server.py 同样的装配，只是不起协调器
app.add_middleware(AuthMiddleware)
http_ = TestClient(app)


def token(key=KEY, **over):
    c = {"sub": OWNER, "email": "owner@example.com", "aud": "authenticated",
         "iss": f"{BASE}/auth/v1", "exp": time.time() + 600, **over}
    return "Bearer " + jwt.encode({k: v for k, v in c.items() if v is not None},
                                  key, algorithm="ES256", headers={"kid": "k1"})


def get(path="/hub/conversations", auth=None, method="GET", **kw):
    h = {"authorization": auth} if auth else {}
    return http_.request(method, path, headers={**h, **kw})


bad = 0


def check(name, got, want):
    global bad
    ok = got == want
    bad += not ok
    print(("PASS" if ok else "FAIL"), name, "" if ok else f"got={got!r} want={want!r}")


# ---- 门
for m, p in [("GET", "/hub/conversations"), ("GET", "/hub/tasks/stream"), ("POST", "/hub/conversations/side"),
             ("DELETE", "/hub/conversations/x"), ("GET", "/docs"), ("GET", "/info"),
             ("POST", "/threads/search"), ("GET", "/nope")]:
    check(f"无 token {m} {p}", get(p, method=m).status_code, 401)
check("studio 头不能绕过", get(**{"x-auth-scheme": "langsmith"}).status_code, 401)
check("别的密钥签的", get(auth=token(ROGUE)).status_code, 401)
check("过期", get(auth=token(exp=time.time() - 5)).status_code, 401)
check("iss 不对", get(auth=token(iss="https://evil/auth/v1")).status_code, 401)
check("aud 不对", get(auth=token(aud="anon")).status_code, 401)
check("缺 exp", get(auth=token(exp=None)).status_code, 401)
check("alg=none", get(auth="Bearer " + jwt.encode({"sub": OWNER}, None, algorithm="none")).status_code, 401)
jwks_down.append(True)
auth._jwks.cache_clear()
r = get(auth=token())
check("登录公钥拉不到：不放行，也不说成令牌无效", (r.status_code, r.json()["error"]), (503, "auth_unavailable"))
jwks_down.clear()
check("公钥恢复后马上可用", get(auth=token()).status_code, 200)
r = get(auth=token(ROGUE))
check("公钥拉得到、令牌不对：还是令牌无效", (r.status_code, r.json()["error"]), (401, "invalid_token"))
r = get(auth=token(email="stranger@example.com"))
check("名单外邮箱", (r.status_code, r.json()["error"]), (403, "email_not_allowed"))
check("没有邮箱", get(auth=token(email=None)).status_code, 403)
r = get(auth=token(sub=OTHER, email="second@example.com"))
check("名单内邮箱但另一个 UID", (r.status_code, r.json()["error"]), (403, "identity_not_linked"))
check("内部令牌不对", get(auth="Internal wrong").status_code, 401)
saved = os.environ.pop("INTERNAL_API_TOKEN")
check("内部令牌没配置时拒绝空令牌", get(auth="Internal ").status_code, 401)
os.environ["INTERNAL_API_TOKEN"] = saved

# ---- 主人能用，且归属正确
r = get(auth=token())
check("主人", r.status_code, 200)
n = len(r.json()["sides"])
side = get("/hub/conversations/side", token(), "POST").json()
check("内部回调自动带令牌", {a for _, a in seen}, {"Internal test-internal"})
for p in ("/hub/tasks", "/hub/engine", "/hub/pace"):
    check(f"主人 {p}", get(p, token()).status_code, 200)
check("内部身份可用", get(auth="Internal test-internal").status_code, 200)


def rows(uid, sql, *a):
    t = db.current_uid.set(uid)
    try:
        with db.connect(autocommit=True) as c:
            return c.execute(sql, a).fetchall()
    finally:
        db.current_uid.reset(t)


CONV = "select owner_uid::text from conversations where thread_id=%s"
check("请求里新建的行归主人", rows(OWNER, CONV, side["thread_id"]), [(OWNER,)])
check("换个 UID 看不到", rows(OTHER, CONV, side["thread_id"]), [])
for t in ("conversations", "checkpoints", "checkpoint_blobs", "loop_events", "subconversations", "agent_tasks"):
    check(f"换个 UID 看 {t}", rows(OTHER, f"select count(*) from {t}"), [(0,)])
# 运行状态：主人看得到自己的，换个 UID 一行也没有，请求内谁都不能写
rows(None, "insert into pace_state (id, tier) values (1,'idle') on conflict (id) do update set tier='idle' returning 1")
for t in ("pace_state", "cell_activity"):
    check(f"主人看 {t}", rows(OWNER, f"select count(*) > 0 from {t}"), [(True,)])
    check(f"换个 UID 看 {t}", rows(OTHER, f"select count(*) from {t}"), [(0,)])
    check(f"{t} 全归主人", rows(None, f"select distinct owner_uid::text from {t}"), [(OWNER,)])
    try:
        rows(OWNER, f"update {t} set updated_at=now() returning 1")
        check(f"请求内不能写 {t}", "写进去了", "拒绝")
    except Exception as e:
        check(f"请求内不能写 {t}", type(e).__name__, "InsufficientPrivilege")
check("主人 /hub/pace 有档位", get("/hub/pace", token()).json()["tier"], "idle")
# 页面上看 HatchOS VM 里的文件：请求带着主人的身份，叫醒它那一笔照样要记得上
import types
from agent.compute import providers  # noqa: E402

rows(None, "insert into cell_activity (cell, state) values ('sandbox','sleeping') on conflict (cell) do update set state='sleeping' returning 1")
providers.hatchos = lambda: types.SimpleNamespace(name="local", wake_host=lambda c: False, start=lambda c: None, probe=lambda c: {}, read_files=lambda c: None,
                                                  files=lambda c: types.SimpleNamespace(list_dir=lambda p: {"items": []}))
seen = http_.request("GET", "/hub/files/sandbox/list", headers={"authorization": token()})
check("主人在页面上看机器里的文件，先叫醒它", (seen.status_code, rows(None, "select state from cell_activity where cell='sandbox'")), (200, [("running",)]))
rows(OWNER, "insert into thread_compute (thread_id, compute) values (%s, 'cloud') returning 1", side["thread_id"])
check("每条对话选的端：归主人，换个 UID 看不到", [rows(u, "select compute, owner_uid::text from thread_compute") for u in (OWNER, OTHER)], [[("cloud", OWNER)], []])
check("换个 UID 改不动", rows(OTHER, "update conversations set title='x' returning 1"), [])
try:
    rows(OTHER, "insert into conversations (thread_id, kind, owner_uid) values ('z','side',%s) returning 1", OWNER)
    check("不能冒名写入", "写进去了", "拒绝")
except Exception as e:
    check("不能冒名写入", type(e).__name__, "InsufficientPrivilege")
check("后台（无 UID）新行归主人",
      rows(None, "insert into loop_events (ts,thread_id,kind,payload) values (now(),'auth-test','message','{}') "
                 "returning owner_uid::text"), [(OWNER,)])

# ---- 角色不外溢，也不会因回滚漏成高权限
db.current_uid.set(OTHER)
with db.connect(autocommit=True) as c:
    c.execute("select 1")
    check("语句结束后角色还原", c.info.transaction_status.name, "IDLE")
    with c.transaction():
        try:
            with c.transaction():
                c.execute("select 1/0")
        except Exception:
            pass
        check("savepoint 回滚后仍受限", c.execute("select current_user").fetchone(), ("app_user",))
db.current_uid.set(OWNER)
with db.connect() as c:
    check("非自动提交连接也受限", c.execute("select current_user").fetchone(), ("app_user",))
db.current_uid.set(None)
check("后台角色不变", rows(None, "select current_user")[0][0] != "app_user", True)

# ---- 删除（要级联清检查点表）
check("主人删侧聊", get(f"/hub/conversations/{side['thread_id']}", token(), "DELETE").status_code, 200)
check("删完条数复原", len(get(auth=token()).json()["sides"]), n)
print("\n失败", bad)
sys.exit(bool(bad))
