#!/usr/bin/env python3
"""services/runner/hatch_run.py：在租来的机器里看着一条命令跑的那个程序。直接在这台电脑上真跑：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/runner_tests.py
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

TOOL = pathlib.Path(__file__).resolve().parents[2] / "services/runner/hatch_run.py"
ENV = {**os.environ, "HATCH_RUNS": tempfile.mkdtemp() + "/runs"}
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def begin(*args):
    return subprocess.Popen([sys.executable, "-I", TOOL, *map(str, args)], env=ENV, stdout=subprocess.PIPE, text=True)


def told(process):
    """→ (stdout, stderr, 最后一行)"""
    lines = [json.loads(line) for line in process.communicate(timeout=30)[0].splitlines()]
    return "".join(x.get("out", "") for x in lines), "".join(x.get("err", "") for x in lines), lines[-1]


def alive(marker):
    return subprocess.run(["pgrep", "-f", marker], capture_output=True).returncode == 0


check("两路分开，退出码原样", told(begin("go", "a", 10, "sh", "-c", "echo 你好; echo bad >&2; exit 3")),
      ("你好\n", "bad\n", {"end": "exit", "code": 3, "cut": False}))
check("到时限：它起的一起停，已有输出留着", (told(begin("go", "b", 1, "sh", "-c", "echo 起; sleep 41.7 & sleep 41.8")), alive("sleep 41.[78]")),
      (("起\n", "", {"end": "timeout", "code": None, "cut": False}), False))
check("同一个编号再来：不重跑，还是那次的结果", told(begin("go", "b", 1, "echo", "不该出现"))[0], "起\n")

first = begin("go", "c", 30, "sh", "-c", "for i in 1 2 3 4 5 6 7 8 9; do echo $i; sleep 0.2; done")
got = first.stdout.readline() + first.stdout.readline()
first.kill()
at = json.loads(got.splitlines()[-1])["at"]
check("听的人断了命令照跑，从断的地方接着听", told(begin("hear", "c", at, 0))[::2], ("3\n4\n5\n6\n7\n8\n9\n", {"end": "exit", "code": 0, "cut": False}))

going = begin("go", "d", 30, "sh", "-c", "echo 起; sleep 42.7 & sleep 42.8")
going.stdout.readline()
check("停：它起的一起停，在听的人也知道", (told(begin("stop", "d"))[2]["end"], told(going)[2]["end"], alive("sleep 42.[78]")), ("stopped", "stopped", False))
check("已经跑完的：停不改结局", told(begin("stop", "a"))[2]["end"], "exit")
check("还没跑起来就停：以后也不会跑", (told(begin("stop", "e"))[2]["end"], told(begin("go", "e", 5, "echo", "不该出现"))), ("stopped", ("", "", {"end": "stopped", "code": None, "cut": False})))
check("没有这个编号", told(begin("hear", "zz", 0, 0))[2], {"end": "unknown"})
began = time.time()
check("留在后台的不动，也不用等它", (told(begin("go", "f", 10, "sh", "-c", "sleep 43.7 & echo ok"))[0], time.time() - began < 2, alive("sleep 43.7")), ("ok\n", True, True))
subprocess.run(["pkill", "-f", "sleep 43.7"])
out, _, end = told(begin("go", "g", 10, "sh", "-c", "yes 甲 | head -300000"))
check("输出太多：只留开头，写明丢了", (len(out.encode()) <= 256 * 1024 + 3, out[:2], end["cut"]), (True, "甲\n", True))

print("失败", BAD, flush=True)
sys.exit(bool(BAD))
