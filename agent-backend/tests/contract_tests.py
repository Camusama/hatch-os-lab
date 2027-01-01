#!/usr/bin/env python3
"""审批边界的契约测试：两边裁决同一份、哈希原文一致、每个工具都有声明、sentinel 只认口令。
真起一个 sentinel 的 HTTP 口（随机端口），不连 PG / Docker / 模型：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/contract_tests.py
"""
import contextlib
import importlib.util
import json
import os
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[2]
SVC = ROOT / "services"
sys.path.insert(0, str(ROOT / "agent-backend/src"))
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull
from integrations.hatchos import edge_client, vm, vm_disk
from agent.common import runctx
from agent.compute import cells, computes, forks, providers, vmops
from agent.policy import approval as P, gate  # noqa: E402
from integrations.r2 import files_client, home_client  # noqa: E402
from agent.tools import registry as g, spec  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 1 服务之间各存一份的文件必须逐字相同
for a, b in (("agent-backend/src/agent/policy/approval.py", "services/sentinel/approval.py"),
             ("services/edge/transport.py", "services/peer/transport.py"),
             *((f"services/{s}/httpjson.py", "services/sentinel/httpjson.py") for s in (
                 "authd", "edge", "fileserver", "hostsvc", "loginagent", "peer", "runtime", "sandbox"))):
    check(f"{a} = {b}", (ROOT / a).read_bytes() == (ROOT / b).read_bytes())

# ---- 2 裁决表
D = P.decide
for lvl in (*P.LEVELS, None, "乱写"):
    check(f"等级 {lvl}：只读与内部登记放行", [D(lvl, e)[0] for e in ("read", "internal")], ["allow"] * 2)
for e in ("additive", "write", "external", "没见过的性质"):
    check(f"{e}：sealed / 查不到等级 / 不认识的等级 → 拒绝",
          [D(x, e, True)[0] for x in ("sealed", None, "乱写")], ["deny"] * 3)
    check(f"{e}：full 与 approve-for-me 放行", [D(x, e)[0] for x in ("full", "approve-for-me")], ["allow"] * 2)
for e in ("write", "external", "没见过的性质"):
    check(f"ask + {e}：没批过问、批过放、查不到批文拒",
          [D("ask", e, x)[0] for x in (False, True, None)], ["ask", "allow", "deny"])
check("ask 下建存档不问", D("ask", "additive")[0], "allow")
check("放宽与改严", [P.is_loosening(*x) for x in (("ask", "full"), ("ask", "ask"), ("ask", "sealed"),
                                          (None, "sealed"), ("乱写", "ask"))], [True, False, False, True, True])

# ---- 3 每个工具都声明过；没声明的照样过闸
check("没有漏声明的工具", spec.undeclared(g.TOOLS), [])
eff = {t.name: spec.SPECS[t.name].effect for t in g.TOOLS}
check("写文件、存技能是「写」", {eff[n] for n in ("write_file", "edit_file", "delete_file", "save_skill", "run_skill")}, {"write"})
check("跑命令：在哪一端都是「写」", eff["sandbox_exec"], "write")
check("打电话是对外，查状态是只读", [eff["voice_agent"](action=a) for a in ("call", "status")], ["external", "read"])
asked = []
gate.exec_gate = lambda a, c, e: asked.append((a, c, e)) or "拦下"
args = {"path": "a", "content": "x", "name": "n", "command": "ls", "action": "call", "number": "+1", "goal": "g",
        "target": "sandbox", "checkpoint_id": "c1", "question": "q", "url": "https://api.open-meteo.com/v1/x", "site": "s"}
for n in ("write_file", "save_skill", "sandbox_exec", "run_skill", "voice_agent", "restore_checkpoint",
          "create_checkpoint", "message_peer", "ask_peer", "fetch_url", "check_order"):
    t = next(t for t in g.TOOLS if t.name == n)
    out = t.invoke({"name": t.name, "id": "c1", "type": "tool_call", "args": {k: v for k, v in args.items() if k in t.args}}).content
    check(f"{n} 过闸，被拦就不执行", (out, asked[-1][0]), ("拦下", n))
from langchain_core.tools import tool  # noqa: E402


@tool
def brand_new(x: str) -> str:
    """没写声明的新工具。"""
    raise AssertionError("不该执行到这里")


check("没声明的新工具按「对外」过闸", (spec.arm([brand_new])[0].invoke({"x": "1"}), asked[-1][2]), ("拦下", "external"))

# ---- 4 编排层送审的原文 = sentinel 按实际请求体算出的原文
gate.exec_gate = lambda a, c, e: asked.append((a, c, e))
sent = []
forks.awake = lambda *_a: None
cells.touch = lambda *_a: None
authed = []
vmops._authorize = lambda backend, action, env, payload: authed.append((action, env, payload))
vm_disk.MountedHome.around = lambda self, run: run()   # 挂盘那一半在 hatchos_disk_tests.py
vm_disk.MountedHome.restore = lambda self, save_id: sent.append((f"/checkpoints/{save_id}", None))
vm.HatchOSVM._files_do = lambda self, asked: sent.append(("/write", asked)) or "{}"
vmops.locate = lambda env: (providers.HatchOSVM(), "sandbox" if env == "main" else "hatch-sandbox-" + env[5:])
home_client.archive = lambda *_a: None
edge_client.request = lambda path, obj, **k: sent.append((path, obj)) or {"output": ""}
files_client.Area.call = lambda self, path, body=None, timeout=15: sent.append((path, body)) or {"restored": "c", "files": 1}
computes.current = lambda: computes.HATCHOS   # 批文不写环境的老样子就是它
cells.held_asleep = lambda cell: held.append(cell) or contextlib.nullcontext()
held = []
for name, a, action, env in (
        ("sandbox_exec", {"command": "echo '中文'  x"}, "sandbox_exec", "main"),
        ("sandbox_exec", {"command": "ls", "env": "fork-12345678"}, "sandbox_exec", "fork-12345678"),
        ("run_skill", {"name": "weather.py", "skill_args": "Bellevue"}, "sandbox_skill_run", "main"),
        ("run_skill", {"name": "weather.py", "v__args": ["a", "b"]}, "sandbox_skill_run", "main"),
        ("save_skill", {"name": "x.py", "content": "print(1)"}, "sandbox_skill_save", "main"),
        ("restore_checkpoint", {"target": "sandbox", "checkpoint_id": "1798789000000-abcdef"}, "sandbox_checkpoint_restore", "main"),
        ("restore_checkpoint", {"target": "home", "checkpoint_id": "20261228-101010-abcdef"}, "home_checkpoint_restore", "main")):
    next(t for t in g.TOOLS if t.name == name).func(**a)
    path, body = sent[-1]
    if path.startswith("/checkpoints/"):
        body = {"checkpoint_id": path.split("/")[2]}
    if path == "/write":
        body = {"name": body["path"].removeprefix("skills/"), "content": body["content"]}
    check(f"批文原文一致：{name} {a}", asked[-1][1], P.action_content(action, body, env))
    if action.startswith(("sandbox_", "home_")):
        check(f"执行层授权算的也是同一份：{name}", asked[-1][1], P.action_content(*(authed[-1][i] for i in (0, 2, 1))))
check("恢复沙箱的留底要先让它睡下，恢复家目录不用动它", held, ["sandbox"])
check("复制与删除副本的原文", [P.action_content("vm_fork", {"name": "a", "checkpoint": ""}),
      P.action_content("vm_fork_drop", {"fork_id": "fork-1"})], ["fork_sandbox a ", "drop_fork fork-1"])
check("环境不同，批文不通用", P.action_content("sandbox_exec", {"cmd": "ls"}) !=
      P.action_content("sandbox_exec", {"cmd": "ls"}, "fork-12345678"))


# ---- 5 改等级：工具里只能改严
class PG:
    level, wrote = "ask", []

    def execute(self, q, a=()):
        self.q = q
        if q.startswith("insert into approval_levels"):
            PG.wrote.append(a[1])
        return self

    def fetchone(self):
        return (PG.level,) if self.q.startswith("select level from approval_levels") else None


gate.db.connect = lambda *a, **k: contextlib.nullcontext(PG())
runctx.thread_id = lambda: "th"
level = next(t for t in g.TOOLS if t.name == "set_thread_level")
check("放宽被拒，且没有写库", ("没有改" in level.invoke({"level": "full"}), PG.wrote), (True, []))
level.invoke({"level": "sealed"})
check("改严照办", PG.wrote, ["sealed"])
PG.level = "sealed"
check("sealed 之后连 ask 都改不回去", "没有改" in level.invoke({"level": "ask"}))


def down(*a, **k):
    raise OSError("库连不上")


gate.db.connect = down
check("库连不上：等级查不到、批文查不到、改等级也不改",
      (gate.effective_level(), gate.standing_approval("x"), "没有改" in level.invoke({"level": "sealed"})), (None, None, True))

# ---- 6 sentinel：身份只看口令
for i, k in enumerate(("EDGE", "RUNTIME", "BOB", "ALICE")):
    os.environ[f"SENTINEL_TOKEN_{k}"] = f"tok-{k}"
os.environ["EDGE_DELIVER_TOKEN"] = "tok-deliver"
_mk = os.makedirs
os.makedirs = lambda p, *a, **k: None if str(p).startswith("/state") else _mk(p, *a, **k)
sys.path.insert(0, str(SVC / "sentinel"))
sp = importlib.util.spec_from_file_location("sentinel_app", SVC / "sentinel/app.py")
S = importlib.util.module_from_spec(sp)
sp.loader.exec_module(S)
os.makedirs = _mk
trail, done, decided = [], [], []
S.audit = trail.append
S.from_sandbox = lambda ip: False
S.forward.call_sandbox = lambda url, p: done.append(url) or (200, {"output": "ran"})
S.approval_store.register = lambda *a: decided.append(a)
S.policy_store.CURRENT.update(levels={"default": "approve-for-me"}, levels_at=time.monotonic())
srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()


def ask(path, body=None, token=None):
    r = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}{path}",
                               data=None if body is None else json.dumps(body).encode(),
                               headers={"X-Caller-Token": token} if token else {})
    try:
        with urllib.request.urlopen(r, timeout=5) as x:
            return x.status, json.loads(x.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


run = {"caller": "main-agent", "action": "sandbox_exec", "payload": {"cmd": "id"}}
check("没口令、自报主 agent → 拒", (ask("/call", run)[0], done), (403, []))
check("乱写的口令 → 拒", ask("/call", run, "nope")[0], 403)
check("审计里留下它自报的名字", (trail[-1]["claimed"], trail[-1]["verdict"]), ("main-agent", "DENY-caller-token"))
check("bob 的口令自报主 agent → 按 bob 算，越权被拒", (ask("/call", run, "tok-BOB")[0], trail[-1]["caller"], done), (403, "bob", []))
card = {"caller": "main-agent", "payload": "x", "hash": P.digest("x"), "decision": "approve"}
check("bob 冒充主人批准自己的消息 → 拒", (ask("/human-decision", card, "tok-BOB")[0], decided), (403, []))
check("主 agent 口令 → 批准登记上", (ask("/human-decision", card, "tok-EDGE")[0], len(decided)), (200, 1))
check("主 agent 口令 → 命令放行（不自报也行）", ask("/call", {k: v for k, v in run.items() if k != "caller"}, "tok-EDGE")[0], 200)
check("审计与策略只给主 agent 看", [ask("/policy", token=t)[0] for t in (None, "tok-ALICE", "tok-EDGE")], [403, 403, 200])
n = len(done)
S.policy_store.CURRENT["levels"] = {"default": "ask"}
S.approval_store.spend_command = lambda grant, d: (grant, d) == ("7", P.digest("[env=main] id"))
check("ask：批过的命令放行", ask("/call", {**run, "approval": "7"}, "tok-EDGE")[0], 200)
check("ask：只有内容对得上、没说是哪条批文 → 拒", ask("/call", run, "tok-EDGE")[0], 403)
check("ask：没批过的拒绝", ask("/call", {**run, "payload": {"cmd": "rm"}}, "tok-EDGE")[1].get("reason"), "level_ask_unapproved")
S.approval_store.spend_command = down
check("ask：批文查不到 → 拒", ask("/call", run, "tok-EDGE")[0], 502)
S.policy_store.CURRENT.update(levels={"default": "乱写"})
check("不认识的等级 → 按 sealed", ask("/call", run, "tok-EDGE")[1].get("reason"), "denied_level_sealed")
S.policy_store.CURRENT.update(levels={"default": "full"}, levels_at=time.monotonic() - 999)
check("等级太久没刷新 → 拒", ask("/call", run, "tok-EDGE")[1].get("reason"), "level_unavailable")
check("提议与发送也一样", [ask(p, {"payload": "x"}, "tok-BOB")[1].get("reason") for p in ("/propose", "/send")], ["level_unavailable"] * 2)
check("被拒的都没有执行", len(done), n + 1)

print("失败", BAD, flush=True)
os._exit(bool(BAD))
