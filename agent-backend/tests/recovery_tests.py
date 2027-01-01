#!/usr/bin/env python3
"""机器断了接着做、不唤醒机器的技能、人设和记忆的离线测试：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/recovery_tests.py
真的把机器弄断要在页面上走一遍（docs/persistence-and-recovery.md）。
"""
import json
import os
import pathlib
import sys
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, DATABASE_URL="postgresql://secret@127.0.0.1:9/x")

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402

from agent.common import runctx
from agent.compute import cells, recovery
from integrations.hatchos import vm
from agent.nodes import profile, quiet_turn
from agent.files import file_points, home_skills
from integrations.r2 import files_client, home_client  # noqa: E402
from agent.tools import sandbox as sandbox_tools  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 1 断了接着做
events, up = [], {"error": None}
runctx.record_event = lambda kind, **p: events.append((kind, p))
file_points.of_this_run = lambda area: "v1"
done = {"files": ["/skills/x.py", "/workspace/a.md", "/workspace/job/2.txt"]}
file_points.began = lambda area: done.get("began", 100.0)
diff = {"changed": ["workspace/a.md"], "back": ["workspace/old"], "gone": ["workspace/job/2.txt", "workspace/.hatch/log"]}
files_client.AREAS["sandbox"] = types.SimpleNamespace(compare=lambda v: diff)


class Box:
    local_resources = False
    def __init__(self, apart=True): self.apart, self.starts = apart, 0
    def files_apart(self, _): return self.apart
    def files(self, _): return types.SimpleNamespace(since=lambda moment: done["files"])
    def start(self, _):
        self.starts += 1
        return up["error"]


p = Box()
fine = {"exit": 0, "output": "ok"}
check("没断过：原样放行，什么都不记", (recovery.carry_on("microvm", p, "sandbox", dict(fine), "ls"), events, p.starts), (fine, [], 0))
r = recovery.carry_on("microvm", p, "sandbox", {"error": "断", "output": "1", "lost": True}, "job")
check("跑到一半断了：起机器，列出存好的文件（机器里的路径，不含记账用的），不重跑",
      (p.starts, all(x in r["recovery"] for x in ("/workspace/a.md", "/workspace/job/2.txt", "/skills/x.py", "没有替你重跑")), "old" in r["recovery"], "lost" in r),
      (1, True, False, False))
check("记一笔给面板", (events[0][0], events[0][1]["saved"], events[0][1]["during"], events[0][1]["error"]), ("cut_off", 3, True, None))
check("工具结果里模型看得到", "接着做" in sandbox_tools._exec_error(r))
up["error"] = "没额度"
check("起不来：照实说，不说已经好了", "还没有重新起来（没额度）" in recovery.carry_on("microvm", p, "sandbox", {"error": "断", "lost": True}, "x")["recovery"])
up["error"] = None
events.clear()
r = recovery.carry_on("microvm", p, "sandbox", {**fine, "replaced": True}, "ls")
check("两条命令之间换过一台：说明，但不再起一次", ("换过一台" in r["recovery"], events[0][1]["during"], p.starts), (True, False, 2))
check("HatchOS VM 的对照动手前那一版，不含记账用的", recovery.saved_files("main", p, "sandbox"), ["/workspace/a.md", "/workspace/job/2.txt"])
done["files"] = []
events.clear()
check("这一轮还没做出东西就换了一台：不提", (recovery.carry_on("microvm", p, "sandbox", {**fine, "replaced": True}, "ls"), events), (fine, []))
done["began"] = None
check("对不出来就说对不出来，不当成没有", "没对出是哪些" in recovery.carry_on("microvm", p, "sandbox", {"error": "断", "lost": True}, "x")["recovery"])
r = recovery.carry_on("cloud", Box(apart=False), "sandbox", {"error": "断", "lost": True}, "x")
check("文件在机器自己盘上的：不说保得住", "被删了就没了" in r["recovery"])
cells._rescued.set(True)
check("睡醒那边拉起来过的，也算", "换过一台" in recovery.carry_on("fork-1", Box(apart=False), "h", dict(fine), "x")["recovery"])

local = vm.HatchOSVM()
local._sandbox = lambda *a, **k: {"error": "host service unreachable", "status": 502}
alive = {"up": False}
local.is_up = lambda cell: alive["up"]
local._files.around = lambda run: run()   # 挂文件那一半在 hatch_files_tests.py
check("HatchOS VM 的容器没了：认得出是断了", local.exec("sandbox", "x").get("lost"), True)
alive["up"] = True
check("容器还在，只是没答上来：不说断了", "lost" in local.exec("sandbox", "x"), False)

# ---- 2 不唤醒机器的技能：说到做到
QUIET = "---\ndescription: 看进度\nmachine: none\n---\n# 看进度\n"
shelf = {"skills/look/SKILL.md": QUIET, "skills/plain/SKILL.md": "# 普通\n写到 machine: none 也不算\n", "skills/中文/SKILL.md": QUIET}


def fetch(op, path=""):
    if op == "list":
        return json.dumps({"entries": ["look/", "plain/", "中文/", ".x/"]})
    return shelf.get(path, '{"error": "not a file"}')


home_client.fetch = fetch
check("只认元数据里写的", (home_skills.no_machine(QUIET), home_skills.no_machine(shelf["skills/plain/SKILL.md"])), (True, False))
check("菜单只列声明过、又打得出来的", home_skills.menu(), [{"name": "look", "desc": "看进度"}])
turn = [HumanMessage("/weather"), AIMessage("好"), HumanMessage([{"type": "text", "text": "/look 上次那个"}]), ToolMessage("x", tool_call_id="1")]
check("认得出这一轮用的是它", quiet_turn.skill_of(turn), "look")
check("脚本技能、别的技能、普通的话都不算", [quiet_turn.skill_of([HumanMessage(t)]) for t in ("/weather x", "/plain", "看看 /look", "/lookup")], [""] * 4)
check("用户说了下一句就恢复", quiet_turn.skill_of([*turn, HumanMessage("接着做")]), "")
tools = [types.SimpleNamespace(name=n) for n in ("sandbox_exec", "run_skill", "write_file", "spawn_subconversation", "read_file", "load_skill")]
check("只交读存储的工具", [t.name for t in quiet_turn.only_reading(tools)], ["read_file", "load_skill"])
call = lambda n: {"name": n, "args": {}, "id": n}  # noqa: E731
m = quiet_turn.hold(AIMessage("", tool_calls=[call("sandbox_exec"), call("read_file")]))
check("没给它的工具硬调也不执行", [c["name"] for c in m.tool_calls], ["read_file"])
check("全拦下时给一句话，不留空白", bool(quiet_turn.hold(AIMessage("", tool_calls=[call("run_skill")])).content))

# ---- 3 人设和记忆
check("两份都没有：不加东西", profile.note({}, []), None)
shelf.update({"PERSONA.md": "话少", "MEMORY.md": "喜欢表格" + "长" * 9000})
said = profile.note({}, []).content
check("两份都带上，太长的截断", ("话少" in said, "喜欢表格" in said, len(said) < 5000), (True, True, True))
check("派出去的任务不带", profile.note({"subconversation_id": "s"}, []), None)
home_client.fetch = lambda op, path="": "家目录 API 出错：连不上"
check("读不到就说读不到，不拦对话", "没读到" in profile.note({}, []).content)

print("失败", BAD, flush=True)
os._exit(bool(BAD))
