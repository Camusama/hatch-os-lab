#!/usr/bin/env python3
"""算力端的离线测试：审批与换端的规矩（E2B 端用替身，在临时文件夹里真跑）。不连 PG / Docker / 模型：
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

from integrations import lg_client
from agent.common import runctx
from agent.compute import cells, computes, forks, providers, vmops  # noqa: E402
from agent.policy import approval as P, gate  # noqa: E402
from agent.tools.registry import TOOLS  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 3 从工具走一遍：过闸、弹卡、换端
check("批文分端：在一端批过的，到另一端要重新批", P.action_content("sandbox_exec", {"cmd": "ls"}) != P.action_content("sandbox_exec", {"cmd": "ls"}, "microvm"))
state = {"compute": "microvm", "level": "ask"}
approved, authed, touched, limits = set(), [], [], []
WS.mkdir()


def fake_run(_cell, cmd, session=None, timeout=15, **_live):
    p = subprocess.run(["/bin/bash", "-c", cmd], cwd=WS, capture_output=True, text=True)
    return {"exit": p.returncode, "output": p.stdout + p.stderr, "stdout": p.stdout, "stderr": p.stderr, "ms": 1}


providers.e2b = lambda: type("Rented", (), {"name": "e2b", "files_apart": lambda s, c: False, "whole_hatchos": False, "exec": lambda s, *a, **k: fake_run(*a, **k), "missing": lambda s: ""})()
computes.current = lambda: state["compute"]
gate.effective_level = lambda: state["level"]
gate.standing_approval = lambda sha: sha in approved
gate.remember_approval = lambda sha, action, content, scope: (scope != "once" and approved.add(sha)) or 1
vmops._authorize = lambda backend, action, env, payload: authed.append((backend, action, env))
providers.hatchos = lambda: type("Box", (), {"name": "local", "files_apart": lambda s, c: False, "whole_hatchos": False, "exec": lambda s, c, cmd, session=None, timeout=15, **_live: limits.append(timeout) or {"exit": 0, "output": "BOX", "ms": 1}})()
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
check("问主人那一档先弹卡，卡上写明在哪跑，批之前没动", (card["content"][:13], card["where"], (WS / "mark").exists()), ("[env=microvm]", "microvm", False))
out = resume(decision="approve", hash=card["hash"], scope="thread")
check("批准后才跑", ("hi" in out, "env=microvm" in out, (WS / "mark").read_text()), (True, True, "hi\n"))
check("授权与最近命令都记在这一端", (authed[-1], touched[-1][0]), (("e2b", "sandbox_exec", "microvm"), "microvm"))
card, out, _ = start("t2", "echo hi > mark; cat mark")
check("同一条命令批到「本对话内」就不再问", (card, "hi" in out), (None, True))
card, _, resume = start("t3", "echo no > nope")
check("拒绝就不跑", ("owner_denied" in resume(decision="reject", hash=card["hash"]), (WS / "nope").exists()), (True, False))
card, _, resume = start("t4", "echo no > nope")
check("核对码对不上的批准不算数", ("owner_denied" in resume(decision="approve", hash="x"), (WS / "nope").exists()), (True, False))
state["level"] = "sealed"
n = len(authed)
card, out, _ = start("t5", "echo no > nope")
check("一律拒绝档：不弹卡，直接拒，没有执行", (card, "sealed" in out, len(authed) == n, (WS / "nope").exists()), (None, True, True, False))

state.update(compute="sandbox", level="ask")
card, _, resume = start("t6", "echo swap > nope")
check("沙箱端的卡写的是沙箱", card["content"], "[env=main] echo swap > nope")
state["compute"] = "microvm"   # 弹卡之后换了端
check("弹卡之后换端：那张卡不作数，什么都没跑", ("owner_denied" in resume(decision="approve", hash=card["hash"]), (WS / "nope").exists()), (True, False))
state.update(compute="sandbox", level="full")
check("沙箱端照旧", ("BOX" in start("t7", "ls")[1], authed[-1]), (True, ("local", "sandbox_exec", "main")))
start("t7b", "ls", timeout=999)
check("时限默认 15 秒，最长 120", limits, [15, 120])
check("时限写进批的内容：批了 15 秒不等于批了两分钟；默认的和以前一样", [P.action_content("sandbox_exec", {"cmd": "ls", "timeout": t}, "microvm") for t in (15, 60)], ["[env=microvm] ls", "[env=microvm timeout=60] ls"])
state.update(level="ask")
card = start("t7c", "sleep 50", timeout=60)[0]
check("时限写在卡上", (card["timeout_s"], card["where"]), (60, "sandbox"))
state.update(level="full")
check("没切换就点名别的端：不跑", "switch_compute" in start("t8", "ls", env="microvm")[1])

def down():
    raise OSError("库断了")


computes.current = down
check("查不到该在哪跑：不猜，不跑", "没有执行" in start("t10", "ls")[1])

# ---- 4 云端没配好就不许选、不许跑，也不落到别的端
providers._checked["cloud"] = (time.monotonic(), "未配置：云端还没有建机器")
providers._checked["microvm"] = (time.monotonic(), "未配置：还没有填 E2B 的 API key")
check("云端如实标未配置", [(o["id"], o["ready"], o["reason"]) for o in computes.options() if o["id"] == "cloud"], [("cloud", False, "未配置：云端还没有建机器")])
check("云端没配好：执行层直接报错", "未配置" in vmops.execute("cloud", "ls", None)["error"])
check("面板也选不了", computes.switch_by_owner.__name__ and (setattr(lg_client, "has_active_run", lambda t: False), setattr(lg_client, "get", lambda *a, **k: {}),
      computes.switch_by_owner("t", "cloud"))[2], ({"error": "Sprites 现在选不了：未配置：云端还没有建机器。"}, 409))
lg_client.has_active_run = lambda t: True
check("正在回复时不许切", computes.switch_by_owner("t", "microvm"), ({"error": computes.BUSY}, 409))
lg_client.has_active_run, lg_client.get = lambda t: False, lambda *a, **k: {"interrupts": [{"id": 1}]}
check("停在审批卡上不许切", computes.switch_by_owner("t", "microvm")[1], 409)
print("失败", BAD, flush=True)
os._exit(bool(BAD))
