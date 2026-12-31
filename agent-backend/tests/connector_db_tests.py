#!/usr/bin/env python3
"""连接器全链路，要真库（tests/run_db.sh 起一次性的）：真 HTTP 服务加鉴权、真连接器进程逻辑、执行器在临时文件夹里真跑。
只有两处是替身：登录令牌（不连 Supabase），和低权限账号（这里用当前账号跑，隔离要装好后在 Mac 上验）。"""
import importlib.util
import os
import pathlib
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import json

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-backend" / "src"))
sys.dont_write_bytecode = True
WS = pathlib.Path(tempfile.mkdtemp()).resolve()
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, HATCH_WORKSPACE=str(WS), INTERNAL_API_TOKEN="inside")
import uvicorn  # noqa: E402

from agent.api import hub as api, auth
from agent.common import db, runctx
from agent.compute import vm_connector, vmops, vmprovider
from agent.connector import link_rules as rules, links
from agent.policy import grants  # noqa: E402

spec = importlib.util.spec_from_file_location("hatch_connector", ROOT / "connector" / "hatch_connector.py")
hc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hc)
RUNNER = [sys.executable, str(ROOT / "connector" / "root" / "hatch_run.py")]
OWNER, BAD = os.environ["TEST_OWNER_UID"], 0
auth.verify_user = lambda token: OWNER if token == "me" else (_ for _ in ()).throw(auth.Denied(401, "invalid_token"))
rules.OFFLINE_S, rules.POLL_S = 4, 2   # 测试里不等那么久


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def q(sql, *a):
    with db.connect(autocommit=True) as c:
        cur = c.execute(sql, a)
        return cur.fetchall() if cur.description else None


app = api.build_app()
app.add_middleware(auth.AuthMiddleware)
server = uvicorn.Server(uvicorn.Config(app, port=0, host="127.0.0.1", log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
while not server.started:
    time.sleep(0.05)
URL = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"


def http(path, who="Bearer me", body=None, method="POST"):
    req = urllib.request.Request(URL + path, None if method == "GET" else json.dumps(body or {}).encode(),
                                 {"Authorization": who, "Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def until(cond, s=20):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


# ---- 1 配对先行
check("没配对：这一端选不了，说清原因", "还没有配对" in vm_connector.ConnectorProvider().missing())
check("配对码只有主人本人能要", http("/hub/connector/code", "Internal inside")[0], 403)
check("没登录要不到", http("/hub/connector/code", "Bearer x")[0], 401)
old, code = (http("/hub/connector/code")[1]["code"] for _ in range(2))
bare = hc.Server(URL)


def try_pair(c, node="mac-1"):
    try:
        return bare.post("/link/pair", {"code": c, "node_id": node, "display_name": "测试机"})["token"]
    except hc.Offline as exc:
        return str(exc)


check("库里没有配对码原文", q("select count(*) from connector_codes where code_sha256 in (%s,%s)", old, code)[0][0], 0)
check("新码一出，旧码作废；乱猜也不行", ["不对" in try_pair(old), "不对" in try_pair("AAAA")], [True, True])
token = try_pair(code)
check("配对码换到口令，只能用一次", (len(token) > 30, "不对" in try_pair(code, "mac-2")), (True, True))
check("库里只有口令的哈希", q("select token_sha256 = %s from connector_nodes", rules.digest(token))[0][0], True)
check("已经配对一台时要不到新码", http("/hub/connector/code")[0], 409)
check("连接器的口令进不了别的接口", [http(p, f"Connector {token}", method="GET")[0] for p in ("/hub/connector", "/hub/tasks", "/threads")], [401] * 3)
check("别的身份进不了连接器的接口", [http("/link/poll", w, {"free": 1})[0] for w in ("Bearer me", "Internal inside", "Connector no", "")], [401] * 4)
check("过大的消息不收", http("/link/result", f"Connector {token}", {"id": "x", "ok": True, "payload": "a" * 300_000})[0], 413)
check("配好了但没上线：选不了", "不在线" in vm_connector.ConnectorProvider().missing())

# ---- 2 上线，命令走一遍
connector = hc.Connector(hc.Server(URL, token), "mac-1", RUNNER, problem=lambda _r: "")
ended = []


def serve():
    try:
        connector.serve_once()
    except (hc.Unpaired, hc.Offline) as exc:
        ended.append(type(exc).__name__)


threading.Thread(target=serve, daemon=True).start()
mac = vmprovider._host
check("上线后可以选", until(lambda: not vm_connector.ConnectorProvider().missing()))
check("登记了四个命令", links.node()["commands"], ["device.health", "file.read", "file.write", "system.run"])
if sys.platform == "darwin":
    check("看状况不用批", http("/hub/connector/health")[0], 200)
runctx.thread_id = lambda: "t"
runctx.record_event = lambda *a, **k: None


def approve(cmd, scope="once", key=None, **more):
    content = rules.content_of("system.run", {"command": cmd, **more})
    with db.connect() as c:
        gid = grants.give(c, rules.digest(content), action="sandbox_exec", content=content, scope=scope, conversation="t",
                          place="host", ask_key=key or os.urandom(8).hex())
    runctx.use_approval(gid)
    return gid


def last():
    return q("select status, ok, error from connector_invokes order by sent_at desc limit 1")[0]


mac._checked = (0.0, "")
approve("echo hi > m; cat m; pwd")
r = vmops.execute("host", "echo hi > m; cat m; pwd", None)
check("批过一次：真在工作文件夹里跑了，结果回来", (r.get("exit"), r.get("output")), (0, f"hi\n{WS}\n"))
check("状态走到已结束", last()[:2], ("done", True))
r = vmops.execute("host", "echo hi > m; cat m; pwd", None)
check("「只这一次」不能用第二次", r.get("refused"), True)
approve("echo t", "thread")
check("「本对话内」可以再用", [vmops.execute("host", "echo t", None).get("output") for _ in range(2)], ["t\n"] * 2)
runctx.use_approval(None)
n = q("select count(*) from connector_invokes")[0][0]
check("没有批文：执行层就拦下，没发出去", (vmops.execute("host", "echo t", None).get("refused"), q("select count(*) from connector_invokes")[0][0] == n), (True, True))
r = mac.exec("host", "echo x > never")
check("绕过执行层直接发：连接器那道也拦下", ("没有有效的批准" in r["error"], (WS / "never").exists()), (True, False))
gid = approve("echo y > never", "thread")
real = links.start
links.start = lambda *a: (grants.revoke(gid), real(*a))[1]
r = vmops.execute("host", "echo y > never", None)
links.start = real
check("发出去之后批文被撤：不执行", ("没有有效的批准" in r["error"], (WS / "never").exists()), (True, False))
approve("echo z", "thread")
real_send = links.send


def tampered(command, params, *a, **k):
    i = real_send(command, params, *a, **k)
    q("update connector_invokes set params=%s where id=%s", json.dumps({"command": "echo BAD > never"}), i)
    return i


links.send = tampered
hit = 0
for _ in range(3):   # 改库和领取在赛跑，领到改过的那次才算数
    r = vmops.execute("host", "echo z", None)
    hit += "不一样" in r.get("error", "")
links.send = real_send
check("内容被换过：连接器自己算哈希，对不上不跑", (hit > 0, (WS / "never").exists()), (True, False))
try:
    links.send("system.run", {"command": "x" * 300_000}, 1000, grant_id=None, thread_id="t", call_key="big")
    check("过长的命令发不出去", False)
except links.Refused:
    check("过长的命令发不出去", True)
approve("sleep 30; echo 晚")
check("批的是默认时限，换个时限就要重新批", "没有有效的批准" in mac.exec("host", "sleep 30; echo 晚", timeout=60)["error"])
approve("sleep 30; echo 晚", timeout_ms=1000)
r = mac.exec("host", "sleep 30; echo 晚", timeout=1)
check("到时限就停，说明原因", ("timed out" in r["error"], r["timed_out"], r["truncated"]), (True, True, False))
runctx.ask_key = lambda sha: "同一次调用"
gid = approve("echo 1 >> count", "thread")
for _ in range(2):
    mac.exec("host", "echo 1 >> count")
runctx.ask_key = lambda sha: os.urandom(8).hex()
check("同一次调用从头重跑：拿回原来的结果，不跑第二遍", (WS / "count").read_text(), "1\n")
same_key = q("select call_key from connector_invokes order by sent_at desc limit 1")[0][0]
real_node, links.node = links.node, lambda: None
check("重跑时连接器正好掉线：照样认出原来那条，不说成没有执行", links.send("system.run", {"command": "x"}, 1000, grant_id=None, thread_id="t", call_key=same_key), q("select id from connector_invokes where call_key=%s", same_key)[0][0])
links.node = real_node

# ---- 3 同时最多 4 条
approve("date +%s; sleep 2", "thread")
gid = runctx.approval_id()
outs = []


def one():
    runctx.use_approval(gid)
    outs.append(mac.exec("host", "date +%s; sleep 2"))


threads = [threading.Thread(target=one) for _ in range(6)]
[t.start() for t in threads]
peak = 0
while any(t.is_alive() for t in threads):
    peak = max(peak, q("select count(*) from connector_invokes where status='started'")[0][0])
    time.sleep(0.1)
check("6 条一起来：最多同时跑 4 条，其余排队，都跑完", (peak, [o.get("exit") for o in outs]), (4, [0] * 6))

# ---- 4 断线：不重跑，如实说不明
cmd = "echo go >> once; sleep 7; echo end >> once"
approve(cmd)
out = []
gid = runctx.approval_id()
worker = threading.Thread(target=lambda: (runctx.use_approval(gid), out.append(mac.exec("host", cmd))))
worker.start()
until(lambda: (WS / "once").exists())
good = connector.server.url
connector.server.url = "http://127.0.0.1:9"   # 网断了，命令还在跑
worker.join(30)
check("断线中途：回给主对话的是结果不明", out[0], {"error": links.UNKNOWN})
check("库里也是结果不明", last()[0], "unknown")
check("连接器发现断线", until(lambda: "Offline" in ended))
until(lambda: "end" in (WS / "once").read_text())
time.sleep(4)   # 送不出去的结果重试完
connector.server.url = good
threading.Thread(target=serve, daemon=True).start()
mac._checked = (0.0, "")
check("重新连上", until(lambda: not vm_connector.ConnectorProvider().missing()))
time.sleep(2)
check("连上之后没有重跑，状态还是不明", ((WS / "once").read_text(), last()[0]), ("go\nend\n", "unknown"))
approve("echo 又好了")
check("之后的命令照常", mac.exec("host", "echo 又好了")["output"], "又好了\n")

# ---- 5 撤销
cmd = "echo $$ > pid; sleep 40; echo no > never"
approve(cmd)
out.clear()
gid = runctx.approval_id()
worker = threading.Thread(target=lambda: (runctx.use_approval(gid), out.append(mac.exec("host", cmd))))
worker.start()
until(lambda: (WS / "pid").exists() and (WS / "pid").read_text().strip())
ended.clear()
check("主人撤销配对", http("/hub/connector/revoke"), (200, {"revoked": True}))
worker.join(20)
check("跑到一半的如实说不明", "撤销" in out[0]["error"] and "结果不明" in out[0]["error"])
check("连接器收到撤销就停", until(lambda: ended == ["Unpaired"]))
connector.stop_all()   # run() 收到撤销时做的就是这个
pid = int((WS / "pid").read_text())
check("正在跑的被叫停", until(lambda: hc.subprocess.run(["/bin/ps", "-p", str(pid)], capture_output=True).returncode != 0) and not (WS / "never").exists())
mac._checked = (0.0, "")
approve("echo no > never")
r = vmops.execute("host", "echo no > never", None)
check("撤销后命令被拒", ("还没有配对" in r["error"], (WS / "never").exists()), (True, False))
check("旧口令只问得到「已撤销」", http("/link/poll", f"Connector {token}", {"free": 1}), (200, {"event": "link.unpaired"}))
events = {e for (e,) in q("select distinct event from connector_audit")}
check("审计齐全", {"code_created", "pair_refused", "paired", "registered", "sent", "started", "refused", "finished", "unknown", "revoked"} - events, set())
check("设置页看得到", (http("/hub/connector", method="GET")[1]["node"], len(http("/hub/connector", method="GET")[1]["invokes"])), (None, 10))
print("失败", BAD, flush=True)
os._exit(bool(BAD))
