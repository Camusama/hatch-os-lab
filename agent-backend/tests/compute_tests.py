#!/usr/bin/env python3
"""算力端的离线测试：本地电脑端真起子进程（在临时文件夹里），审批与换端的规矩。不连 PG / Docker / 模型：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/compute_tests.py
授权与审计落库在 db_tests.py，真页面在 docs/acceptance-battery.md 的 B23–B25。"""
import os
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
WS = pathlib.Path(tempfile.mkdtemp()).resolve() / "ws"
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, HOST_WORKSPACE=str(WS), DATABASE_URL="postgresql://secret@127.0.0.1:9/x")
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.prebuilt import create_react_agent  # noqa: E402
from langgraph.types import Command  # noqa: E402

from agent import cells, computes, forks, lg_client, runctx, vm_host, vmops, vmprovider  # noqa: E402
from agent.policy import approval as P, gate  # noqa: E402
from agent.tools.registry import TOOLS  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 1 本地电脑端：真跑
run = lambda cmd, **k: vm_host.HostProvider().exec("host", cmd, **k)  # noqa: E731
r = run("pwd; echo err >&2; exit 3")
check("从专用文件夹开始，两路分开也留合在一起的，退出码照实", (r["stdout"], r["stderr"], sorted(r["output"].split()), r["exit"], "error" in r), (f"{WS}\n", "err\n", sorted([str(WS), "err"]), 3, False))
check("没截断、没超时都写明", (r["truncated"], r["timed_out"]), (False, False))
check("后端的口令和连接串不带过去", "secret" in run("env")["output"], False)
q = """printf '%s|' "a  b" '$HOME' "it's" "\\\\"; echo; echo 中文 >&2; python3 -c 'import fcntl,sys\nfor n in range(3,250):\n try: fcntl.fcntl(n,1); print(\"leak\",n)\n except OSError: pass'"""
check("引号、中文原样执行，没有多带文件口子", (run(q)["stdout"].splitlines(), run(q)["stderr"]), (["a  b|$HOME|it's|\\|"], "中文\n"))
import threading  # noqa: E402
# 后端句柄多的时候，管道号会是三位数
held = [os.open(os.devnull, os.O_RDONLY) for _ in range(120)]
got = []
ts = [threading.Thread(target=lambda i=i: got.append(run(f"echo {i}")["output"] == f"{i}\n")) for i in range(8)]
[t.start() for t in ts], [t.join() for t in ts], [os.close(f) for f in held]
check("句柄多、并发跑，各拿各的输出", got, [True] * 8)
run("cd /tmp; X=1")
check("每条命令各自独立", run("pwd; echo [$X]")["output"], f"{WS}\n[]\n")
t = time.monotonic()
r = run("echo a; sleep 30", timeout=1)
check("超时写进 timed_out", r["timed_out"])
check("超时：停掉，说明原因，已有的输出还在", (r["exit"], "timed out" in r["error"], r["output"], time.monotonic() - t < 5), (None, True, "a\n", True))
r = run("sleep 40 & echo $!")


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


time.sleep(0.2)
check("后台进程不拖住结果，也不留在电脑上", (r["exit"], r["ms"] < 5000, alive(int(r["output"]))), (0, True, False))
r = run("yes", timeout=10)
check("刷屏的写明截断，不算超时", (r["truncated"], r["timed_out"]), (True, False))
check("刷屏的命令读到上限就停", ("太多" in r["error"], len(r["output"]) < 9000), (True, True))
r = run("exec >&- 2>&-; sleep 30", timeout=1)
check("关掉输出再赖着不走，也按超时停掉", "timed out" in r.get("error", ""), True)

# ---- 2 裁决：本地电脑端不管哪一档都要批，一律拒绝档不许批
check("每一档没批过都要问，full 也不例外", [P.decide(x, "host")[0] for x in ("full", "approve-for-me", "ask")], ["ask"] * 3)
check("批过才放", [P.decide(x, "host", True)[0] for x in ("full", "approve-for-me", "ask")], ["allow"] * 3)
check("一律拒绝、查不到等级、查不到批文：拒", [P.decide("sealed", "host", True)[0], P.decide(None, "host", True)[0], P.decide("full", "host", None)[0]], ["deny"] * 3)
check("执行层也按同一条规矩", P.decide_call("full", ["host_exec"], "host_exec")[0], "ask")
check("没有单独授权就不许", P.decide_call("full", ["sandbox_exec"], "host_exec"), ("deny", "scope"))
check("批文分端：沙箱批过的，在本地电脑要重新批", P.action_content("sandbox_exec", {"cmd": "ls"}) != P.action_content("host_exec", {"cmd": "ls"}, "host"))

# ---- 3 从工具走一遍：过闸、弹卡、换端
state = {"compute": "host", "level": "approve-for-me"}
approved, authed, touched, limits = set(), [], [], []
check("后端不在 Mac 上就没有这一端", bool(vm_host.HostProvider().missing()), sys.platform != "darwin")
vmprovider._host.missing = lambda: ""   # CI 在 Linux 上跑，下面照样当它可用
computes.current = lambda: state["compute"]
gate.effective_level = lambda: state["level"]
gate.standing_approval = lambda sha: sha in approved
gate.remember_approval = lambda sha, action, content, scope: (scope != "once" and approved.add(sha)) or 1
vmops._authorize = lambda backend, action, env, payload: authed.append((backend, action, env))
vmprovider.get_provider = lambda: type("Box", (), {"name": "local", "exec": lambda s, c, cmd, session=None, timeout=15: limits.append(timeout) or {"exit": 0, "output": "BOX", "ms": 1}})()
forks.awake = cells.touch = lambda *_a: None
runctx.record_touch = lambda target, op, detail: touched.append((target, detail))
exec_tool = next(t for t in TOOLS if t.name == "sandbox_exec")


class Model(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def start(tid, cmd, **args):
    model = Model(messages=iter([AIMessage(content="", tool_calls=[{"name": "sandbox_exec", "args": {"command": cmd, **args}, "id": "c", "type": "tool_call"}]),
                                 AIMessage(content="完")]))
    agent = create_react_agent(model, tools=[exec_tool], checkpointer=MemorySaver())
    cfg = {"configurable": {"thread_id": tid}}
    first = agent.invoke({"messages": [("user", "go")]}, cfg)
    card = (first.get("__interrupt__") or [None])[0]
    out = lambda res: next((m.content for m in res["messages"] if m.type == "tool"), "")  # noqa: E731
    return card and card.value, out(first), lambda **ans: out(agent.invoke(Command(resume=ans), cfg))


card, _, resume = start("t1", "echo hi > mark; cat mark")
check("默认档也先弹卡，卡上写明在哪跑，批之前没动", (card["content"][:10], "Mac" in card["reason"], (WS / "mark").exists()), ("[env=host]", True, False))
out = resume(decision="approve", hash=card["hash"], scope="thread")
check("批准后才跑，真落在专用文件夹", ("hi" in out, "env=host" in out, (WS / "mark").read_text()), (True, True, "hi\n"))
check("授权与最近命令都记在本地电脑这一端", (authed[-1], touched[-1][0]), (("host", "host_exec", "host"), "host"))
card, out, _ = start("t2", "echo hi > mark; cat mark")
check("同一条命令批到「本对话内」就不再问", (card, "hi" in out), (None, True))
card, _, resume = start("t3", "echo no > nope")
check("拒绝就不跑", ("owner_denied" in resume(decision="reject", hash=card["hash"]), (WS / "nope").exists()), (True, False))
card, _, resume = start("t4", "echo no > nope")
check("没带核对码的批准不算数", ("owner_denied" in resume(decision="approve"), (WS / "nope").exists()), (True, False))
state["level"] = "sealed"
n = len(authed)
card, out, _ = start("t5", "echo no > nope")
check("一律拒绝档：不弹卡，直接拒，没有执行", (card, "sealed" in out, len(authed) == n, (WS / "nope").exists()), (None, True, True, False))

state.update(compute="sandbox", level="ask")
card, _, resume = start("t6", "echo swap > nope")
check("沙箱端的卡写的是沙箱", card["content"], "[env=main] echo swap > nope")
state["compute"] = "host"   # 弹卡之后换了端
check("弹卡之后换端：那张卡不作数，什么都没跑", ("owner_denied" in resume(decision="approve", hash=card["hash"]), (WS / "nope").exists()), (True, False))
state.update(compute="sandbox", level="full")
check("沙箱端照旧", ("BOX" in start("t7", "ls")[1], authed[-1]), (True, ("local", "sandbox_exec", "main")))
start("t7b", "ls", timeout=999)
check("时限默认 15 秒，最长 120", limits, [15, 120])
check("时限写进批的内容：批了 15 秒不等于批了两分钟；默认的和以前一样", [P.action_content("sandbox_exec", {"cmd": "ls", "timeout": t}, "host") for t in (15, 60)], ["[env=host] ls", "[env=host timeout=60] ls"])
state.update(level="ask")
card = start("t7c", "sleep 50", timeout=60)[0]
check("时限写在卡上", (card["timeout_s"], card["where"]), (60, "sandbox"))
state.update(level="full")
check("没切换就点名 host：不跑", "switch_compute" in start("t8", "ls", env="host")[1])

state["compute"] = "host"
for name, args in (("run_skill", {"name": "a"}), ("save_skill", {"name": "a", "content": "b"}), ("list_skills", {}), ("fork_sandbox", {"name": "a"}),
                   ("create_checkpoint", {"target": "sandbox"}), ("list_checkpoints", {"target": "sandbox"}),
                   ("restore_checkpoint", {"target": "sandbox", "checkpoint_id": "x"})):
    forks.precheck = lambda *_a: None
    check(f"本地电脑端没有 {name}，不会偷偷落到沙箱", "只在沙箱里有" in next(t for t in TOOLS if t.name == name).invoke(args))
check("点名沙箱那边的副本：不跑", "先切回沙箱" in start("t9", "ls", env="fork-12345678")[1])


def down():
    raise OSError("库断了")


computes.current = down
check("查不到该在哪跑：不猜，不跑", "没有执行" in start("t10", "ls")[1])

# ---- 4 云端没配好就不许选、不许跑，也不落到别的端
vmprovider._cloud_checked = (time.monotonic(), "未配置：云端还没有建机器")
check("云端如实标未配置", [(o["id"], o["ready"], o["reason"]) for o in computes.options() if o["id"] == "cloud"], [("cloud", False, "未配置：云端还没有建机器")])
check("云端没配好：执行层直接报错", "未配置" in vmops.execute("cloud", "ls", None)["error"])
check("面板也选不了", computes.switch_by_owner.__name__ and (setattr(lg_client, "has_active_run", lambda t: False), setattr(lg_client, "get", lambda *a, **k: {}),
      computes.switch_by_owner("t", "cloud"))[2], ({"error": "云端现在选不了：未配置：云端还没有建机器。"}, 409))
lg_client.has_active_run = lambda t: True
check("正在回复时不许切", computes.switch_by_owner("t", "host"), ({"error": computes.BUSY}, 409))
lg_client.has_active_run, lg_client.get = lambda t: False, lambda *a, **k: {"interrupts": [{"id": 1}]}
check("停在审批卡上不许切", computes.switch_by_owner("t", "host")[1], 409)
print("失败", BAD, flush=True)
os._exit(bool(BAD))
