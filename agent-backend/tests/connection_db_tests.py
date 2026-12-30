#!/usr/bin/env python3
"""同伴关系落到状态库：authd 写、sentinel 读，两边都是真代码、真库。由 tests/run_db.sh 带着一次性库来跑。"""
import importlib.util
import os
import pathlib
import sys
import tempfile

SERVICES = pathlib.Path(__file__).resolve().parents[2] / "services"
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def load(service, module):
    for name in ("httpjson", "store", "crypto", "storage", "approval"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(SERVICES / service))
    spec = importlib.util.spec_from_file_location(f"{service}_{module}", SERVICES / service / f"{module}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    sys.path.pop(0)
    return loaded


dsn = os.environ["TEST_DATABASE_URL"]
os.environ.update(AUTHD_PG_DSN=dsn, SENTINEL_PG_DSN=dsn, AUTHD_ROOT=tempfile.mkdtemp())
authd = load("authd", "app")
_makedirs = os.makedirs
os.makedirs = lambda p, *a, **k: None if str(p).startswith("/state") else _makedirs(p, *a, **k)
policy = load("sentinel", "policy_store")


def allowed(peer):
    return sorted(policy._read_pg()[0].get(peer, {}).get("allowed_actions", []))


FULL = ["infer", "verify_generation", "verify_proof", "verify_ticket"]
CAROL = {"connection": "carol-link"}
check("迁移后：老同伴权限齐全，测试同伴一项都没有", [allowed(p) for p in ("bob", "alice", "carol")], [FULL, FULL, []])
authd.activate_connection({**CAROL, "generation": 1})
check("激活：测试同伴拿到权限", allowed("carol"), FULL)
authd.switch_connection({**CAROL, "generation": 1}, "revoked")
check("隔离：清空", allowed("carol"), [])
authd.switch_connection({**CAROL, "generation": 1}, "active")
authd.end_connection({**CAROL, "generation": 1})
check("恢复后再结束：清空", allowed("carol"), [])
authd.activate_connection({**CAROL, "generation": 2})
with policy.pg() as c:
    rows = {a: (p, s, g) for a, p, s, g in c.execute("select alias, peer, status, generation from connections")}
check("重连后库里是第 2 代，没有多出别的行", rows, {"bob-link": ("bob", "active", 1), "alice-link": ("alice", "active", 1),
                                         "carol-link": ("carol", "active", 2)})
os.environ["AUTHD_PG_DSN"] = "postgresql://127.0.0.1:1/x"
before = authd.VAULT.connection("carol-link")
try:
    authd.end_connection({**CAROL, "generation": 2})
    code = 200
except authd.Denied as denied:
    code = denied.code
check("库连不上：结束失败，authd 这边原样不动", (code, authd.VAULT.connection("carol-link") == before), (502, True))
print("失败", BAD, flush=True)
sys.exit(bool(BAD))
