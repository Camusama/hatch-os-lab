#!/usr/bin/env python3
"""算力端的离线测试：审批与换端的规矩（本地电脑端用替身，在临时文件夹里真跑）。连接器自己的在 connector_tests.py。不连 PG / Docker / 模型：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/compute_tests.py
授权与审计落库在 db_tests.py，真页面在 docs/acceptance-battery.md 的 B23–B25。"""
import os
import pathlib
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
WS = pathlib.Path(tempfile.mkdtemp()).resolve() / "ws"
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, DATABASE_URL="postgresql://secret@127.0.0.1:9/x")
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.prebuilt import create_react_agent  # noqa: E402
from langgraph.types import Command  # noqa: E402

from agent.clients import lg_client
from agent.common import runctx
from agent.compute import cells, computes, forks, vm_connector, vmops, vmprovider  # noqa: E402
from agent.policy import approval as P, gate  # noqa: E402
from agent.tools.registry import TOOLS  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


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
WS.mkdir()


def fake_mac(_cell, cmd, session=None, timeout=15):
    p = subprocess.run(["/bin/bash", "-c", cmd], cwd=WS, capture_output=True, text=True)
    return {"exit": p.returncode, "output": p.stdout + p.stderr, "stdout": p.stdout, "stderr": p.stderr, "ms": 1}


vmprovider._host.exec = fake_mac
vmprovider._host.missing = lambda: state.get("off", "")
vm_connector.links.sent_before = lambda key: state.get("sent")
computes.current = lambda: state["compute"]
gate.effective_level = lambda: state["level"]
gate.standing_approval = lambda sha: sha in approved
gate.remember_approval = lambda sha, action, content, scope: (scope != "once" and approved.add(sha)) or 1
vmops._authorize = lambda backend, action, env, payload: authed.append((backend, action, env))
vmprovider.get_provider = lambda: type("Box", (), {"name": "local", "files_apart": lambda s, c: False, "exec": lambda s, c, cmd, session=None, timeout=15: limits.append(timeout) or {"exit": 0, "output": "BOX", "ms": 1}})()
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
state["off"] = "连接器不在线"
card, out, _ = start("t4b", "echo no > nope")
check("连接器不在线：不弹卡让用户白批一次，说清原因", (card, "连接器不在线" in out, "没有去问用户" in out, (WS / "nope").exists()), (None, True, True, False))
state["sent"] = "i1"
check("这条之前已经发出去过：不说「没有执行」，照常往下走去取结果", start("t4c", "echo no > nope")[0] is not None)
del state["off"], state["sent"]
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
    check(f"本地电脑端没有 {name}，不会偷偷落到沙箱", "没有这个功能" in next(t for t in TOOLS if t.name == name).invoke(args))
for path, runs in (("/workspace/a", False), ("memory/a", True)):
    out = next(t for t in TOOLS if t.name == "read_file").invoke({"path": path})
    check(f"在本地电脑端读 {path}：沙箱的不许冒充，家目录照旧", "在它自己那边" not in out, runs)
check("点名沙箱那边的副本：不跑", "先切回 HatchOS VM" in start("t9", "ls", env="fork-12345678")[1])


def down():
    raise OSError("库断了")


computes.current = down
check("查不到该在哪跑：不猜，不跑", "没有执行" in start("t10", "ls")[1])

# ---- 4 云端没配好就不许选、不许跑，也不落到别的端
vmprovider._checked["cloud"] = (time.monotonic(), "未配置：云端还没有建机器")
vmprovider._checked["microvm"] = (time.monotonic(), "未配置：还没有填 E2B 的 API key")
check("云端如实标未配置", [(o["id"], o["ready"], o["reason"]) for o in computes.options() if o["id"] == "cloud"], [("cloud", False, "未配置：云端还没有建机器")])
check("云端没配好：执行层直接报错", "未配置" in vmops.execute("cloud", "ls", None)["error"])
check("面板也选不了", computes.switch_by_owner.__name__ and (setattr(lg_client, "has_active_run", lambda t: False), setattr(lg_client, "get", lambda *a, **k: {}),
      computes.switch_by_owner("t", "cloud"))[2], ({"error": "Sprites 现在选不了：未配置：云端还没有建机器。"}, 409))
lg_client.has_active_run = lambda t: True
check("正在回复时不许切", computes.switch_by_owner("t", "host"), ({"error": computes.BUSY}, 409))
lg_client.has_active_run, lg_client.get = lambda t: False, lambda *a, **k: {"interrupts": [{"id": 1}]}
check("停在审批卡上不许切", computes.switch_by_owner("t", "host")[1], 409)
print("失败", BAD, flush=True)
os._exit(bool(BAD))
