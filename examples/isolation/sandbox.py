#!/usr/bin/env python3
"""Sandbox 验收（在 Mac 宿主机上跑）：会话持久、技能存取、伪造 caller 被拒、
超时重置。口令从仓库根 .env 读，不打印。"""
import json
import pathlib
import urllib.request

EDGE = "http://localhost:18088"
ENV_FILE = pathlib.Path(__file__).resolve().parents[2] / ".env"
TOKEN = next((line.partition("=")[2].strip() for line in ENV_FILE.read_text().splitlines()
              if line.startswith("MAIN_AGENT_TOKEN=")), "")
passed = 0


def request(path, obj=None):
    """带主 agent 口令调 edge；obj 为 None 就是 GET。"""
    req = urllib.request.Request(
        EDGE + path, data=None if obj is None else json.dumps(obj).encode(),
        headers={"Content-Type": "application/json", "X-Main-Agent-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read())


def check(name, ok, extra=""):
    global passed
    print(("符合预期 " if ok else "!! 不符 ") + name + (f"（{extra}）" if extra else ""))
    passed += bool(ok)


# 1 会话：cwd 与变量跨调用持久
request("/sandbox/exec", {"cmd": "cd /tmp && X=42", "session": "acc"})
r = request("/sandbox/exec", {"cmd": "pwd && echo X-is-$X", "session": "acc"})
check("会话记得 cwd 与变量", r["output"].strip() == "/tmp\nX-is-42", r["output"].strip().replace("\n", " "))

# 2 一次性执行互不干扰
r = request("/sandbox/exec", {"cmd": "echo X-is-$X"})
check("一次性执行没有会话变量", r["output"].strip() == "X-is-", r["output"].strip())

# 3 技能：存 -> 列 -> 跑
request("/sandbox/skills", {"name": "greet.py",
                            "content": "import sys\nprint('技能问候:', ' '.join(sys.argv[1:]))\n"})
names = [s["name"] for s in request("/sandbox/skills")["skills"]]
check("技能存进技能库", "greet.py" in names, ",".join(names))
r = request("/sandbox/skills/run", {"name": "greet.py", "args": "Bellevue"})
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
request("/sandbox/skills", {"name": "forge.py", "content": forge})
r = request("/sandbox/skills/run", {"name": "forge.py"})
check("沙箱伪造 caller 被 sentinel 拒", "BLOCKED 403" in r["output"], r["output"].strip())

# 5 超时：会话被杀，下一次自动重建
r = request("/sandbox/exec", {"cmd": "sleep 5", "session": "acc2", "timeout": 2})
check("超时报错", "timeout" in str(r.get("error", "")), str(r.get("error")))
r = request("/sandbox/exec", {"cmd": "echo back", "session": "acc2", "timeout": 5})
check("超时后会话自动重建", r["output"].strip() == "back", r["output"].strip())

print(f"共 {passed}/7 项符合预期")
