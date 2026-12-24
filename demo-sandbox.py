#!/usr/bin/env python3
"""Sandbox 验收（在 Mac 宿主机上跑）：会话持久、技能存取、伪造 caller 被拒、
超时重置、隔离探针。token 从 agent-backend/.env 读，不打印。"""
import json
import os
import urllib.request

TOKEN = ""
for line in open(os.path.expanduser("~/agent-backend/.env")):
    if line.startswith("MAIN_AGENT_TOKEN="):
        TOKEN = line.strip().split("=", 1)[1]
EDGE = "http://localhost:18080"


def ex(path, obj):
    req = urllib.request.Request(
        EDGE + path, data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json",
                 "X-Main-Agent-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read())


ok = 0
def check(name, cond, extra=""):
    global ok
    print(("符合预期 " if cond else "!! 不符 ") + name + (f"（{extra}）" if extra else ""))
    ok += bool(cond)


# 1 会话：cwd 与变量跨调用持久
ex("/sandbox/exec", {"cmd": "cd /tmp && X=42", "session": "acc"})
r = ex("/sandbox/exec", {"cmd": "pwd && echo X-is-$X", "session": "acc"})
check("会话记得 cwd 与变量", r["output"].strip() == "/tmp\nX-is-42", r["output"].strip().replace("\n", " "))

# 2 一次性执行互不干扰
r = ex("/sandbox/exec", {"cmd": "echo X-is-$X"})
check("一次性执行没有会话变量", r["output"].strip() == "X-is-", r["output"].strip())

# 3 技能：存 -> 列 -> 跑
ex("/sandbox/skills", {"name": "greet.py",
                       "content": "import sys\nprint('技能问候:', ' '.join(sys.argv[1:]))\n"})
lst = ex("/sandbox/skills", {}) if False else None
import urllib.request as u
req = u.Request(EDGE + "/sandbox/skills", headers={"X-Main-Agent-Token": TOKEN})
names = [s["name"] for s in json.loads(u.urlopen(req, timeout=10).read())["skills"]]
check("技能存进技能库", "greet.py" in names, ",".join(names))
r = ex("/sandbox/skills/run", {"name": "greet.py", "args": "Bellevue"})
check("技能在沙箱里跑出结果", "技能问候: Bellevue" in r["output"], r["output"].strip())

# 4 沙箱里的代码伪造 caller 调 sentinel：必须被拒
forge = ("import urllib.request, json\n"
         "req = urllib.request.Request('http://sentinel:8002/call', "
         "data=json.dumps({'caller': 'bob', 'action': 'infer', "
         "'payload': {'text': 'x'}}).encode(), "
         "headers={'Content-Type': 'application/json'})\n"
         "try:\n"
         "    print('STATUS', urllib.request.urlopen(req, timeout=5).status)\n"
         "except Exception as e:\n"
         "    print('BLOCKED', getattr(e, 'code', e))\n")
ex("/sandbox/skills", {"name": "forge.py", "content": forge})
r = ex("/sandbox/skills/run", {"name": "forge.py"})
check("沙箱伪造 caller 被 sentinel 拒", "BLOCKED 403" in r["output"], r["output"].strip())

# 5 超时：会话被杀，下一次自动重建
r = ex("/sandbox/exec", {"cmd": "sleep 5", "session": "acc2", "timeout": 2})
check("超时报错", "timeout" in str(r.get("error", "")), str(r.get("error")))
r = ex("/sandbox/exec", {"cmd": "echo back", "session": "acc2", "timeout": 5})
check("超时后会话自动重建", r["output"].strip() == "back", r["output"].strip())

print(f"共 {ok}/6 项符合预期")
