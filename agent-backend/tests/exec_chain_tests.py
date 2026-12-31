#!/usr/bin/env python3
"""沙箱命令转发链的离线测试：不重发、时限逐跳放宽、同一会话不串。不连 PG / Docker：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/exec_chain_tests.py
真起 services/sandbox 和一个慢上游，约 20 秒。"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SVC = pathlib.Path(__file__).resolve().parents[2] / "services"
BAD = 0


def check(name, ok):
    global BAD
    BAD += not ok
    print(("PASS  " if ok else "FAIL  ") + name, flush=True)


def load(name):
    sys.path.insert(0, str(SVC / name))
    spec = importlib.util.spec_from_file_location(name + "_app", SVC / name / "app.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    sys.path.pop(0)
    return m


tmp = tempfile.mkdtemp()
os.chdir(tmp)
_mk = os.makedirs
os.makedirs = lambda p, *a, **k: None if str(p).startswith("/state") else _mk(p, *a, **k)
sentinel = load("sentinel")
os.makedirs = _mk
sys.path.insert(0, str(SVC / "sandbox"))
sys.path.pop(0)
sandbox = load("sandbox")
sandbox.runner.WORKSPACE = tmp
sandbox.runner.OUTPUTS = os.path.join(tmp, ".outputs")

hits = []


class Slow(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        hits.append(body)
        out = json.dumps(sandbox.runner.run_command(body["cmd"], body.get("session"),
                                             body.get("timeout", 15))).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        try:
            self.wfile.write(out)
        except OSError:
            pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_port}/exec"

res = {}


def go(key, fn):
    t = threading.Thread(target=lambda: res.__setitem__(key, fn()))
    t.start()
    return t


# 三组互不相干，同时跑
ts = [
    go("long", lambda: sentinel.forward.call_sandbox(
        url, {"cmd": "echo x >> n.txt; sleep 11; echo done", "session": "a"})),
    go("over", lambda: sentinel.forward.call_sandbox(
        url, {"cmd": "echo part; sleep 9", "session": "b", "timeout": 2})),
    go("hold", lambda: sandbox.runner.run_command("sleep 5; echo first", "c", 10)),
]
time.sleep(0.5)
t0 = time.time()
busy = sandbox.runner.run_command("echo second > second.txt", "c", 10)
waited = time.time() - t0
for t in ts:
    t.join()

code, r = res["long"]
check("11 秒的命令正常返回", code == 200 and r["exit"] == 0 and "done" in r["output"])
check("只执行了一遍", pathlib.Path("n.txt").read_text() == "x\n"
      and sum("n.txt" in h["cmd"] for h in hits) == 1)
code, r = res["over"]
check("真超时由沙箱说明原因并带回已有输出",
      code == 200 and "timeout after 2s" in r["error"] and "part" in r["output"])
check("超时后同一会话可以接着用", sandbox.runner.run_command("echo ok", "b", 5)["output"] == "ok\n")
check("会话忙：等 3 秒后明说没有执行",
      "NOT run" in busy.get("error", "") and 2.5 < waited < 4.5
      and not pathlib.Path("second.txt").exists())
check("先跑的那条输出没被搅乱", res["hold"]["output"] == "first\n")
check("时限取值与沙箱一致", [sentinel.forward.exec_timeout(p) for p in
      ({}, {"timeout": 0}, {"timeout": 999}, {"timeout": None})] == [15, 1, 120, 15])
R = sandbox.runner
both = "echo out; echo err >&2; exit 3"
r = R.run_command(both)
check("一次性命令：两路分开，合在一起的那份还在", (r["stdout"], r["stderr"], sorted(r["output"].split()), r["exit"], r["timed_out"]) == ("out\n", "err\n", ["err", "out"], 3, False))
r = R.run_command("echo out; sleep 0.1; echo err >&2; sleep 0.1; echo out2; (exit 3)", "s1", 5)
check("会话里：两路分开，合在一起的按先后，收口标记不漏出来", (r["stdout"], r["stderr"], r["output"], r["exit"], r["timed_out"]) == ("out\nout2\n", "err\n", "out\nerr\nout2\n", 3, False))
check("会话里：cwd 和变量照旧保留", (R.run_command("cd /; X=7", "s1", 5)["exit"], R.run_command("pwd; echo $X; echo e >&2", "s1", 5)["stdout"]) == (0, "/\n7\n"))
t0 = time.time()
R.run_command("exec 2>/dev/null", "s2", 5)
r = R.run_command("echo 还在", "s2", 5)
check("会话把标准错误关掉了也收得了口", (r["stdout"], r["timed_out"], time.time() - t0 < 3) == ("还在\n", False, True))
r = R.run_command("printf 半截; echo 错 >&2; sleep 9", None, 1)
check("一次性命令超时：写明，已有的两路输出都带回来", (r["timed_out"], r["stdout"], r["stderr"], r["exit"]) == (True, "半截", "错\n", None))
check("会话超时同样写明", (res["over"][1]["timed_out"], "part" in res["over"][1]["stdout"]) == (True, True))
r = R.clip(R.run_command("yes 甲 | head -20000; echo 要紧的 >&2", "s1", 10))
check("太长就截断并写明；短的那一路原样", (r["truncated"], len(r["stdout"]) < 9000, r["stderr"]) == (True, True, "要紧的\n"))
check("没截断也写明", R.clip(R.run_command("echo 1"))["truncated"] is False)

# 按编号跑：接着听、停
runs = sandbox.runs


def begin(run_id, cmd, session=None, timeout=20):
    return runs.start(run_id, lambda heard: R.run_command(cmd, session, timeout, heard=heard))


def alive(marker):
    return subprocess.run(["pgrep", "-f", marker], capture_output=True).returncode == 0


run = begin("r1", "for i in 1 2 3; do echo 第$i; sleep 0.4; done", "s3")
heard, at, last = "", 0, {"running": True}
while last["running"]:
    last = run.tell(at, 5)
    heard, at = heard + last["more"], last["at"]
check("分几趟听：一句不漏也不重，收口标记不漏出来，最后带上结果", (heard, last["exit"], last["stdout"]) == ("第1\n第2\n第3\n", 0, "第1\n第2\n第3\n"))
check("同一个编号再来：不重跑，是接着听", begin("r1", "echo 不该出现").tell(0, 5)["stdout"] == last["stdout"])
R.run_command("sleep 31.7 & echo $!", "s4", 5)
run = begin("r2", "echo 起; sleep 32.7 & sleep 32.8", "s4")
time.sleep(0.6)
t0 = time.time()
check("停会话里的命令：它起的一起停，以前留在后台的不动",
      (runs.stop("r2"), run.result["error"], run.result["stdout"], alive("sleep 32.[78]"), alive("sleep 31.7"), time.time() - t0 < 3) == (True, R.STOPPED, "起\n", False, True, True))
subprocess.run(["pkill", "-f", "sleep 31.7"])
check("停过的会话接着能用", R.run_command("echo ok", "s4", 5)["stdout"] == "ok\n")
run = begin("r3", "trap '' TERM; echo 起; while :; do sleep 0.1; done")
time.sleep(0.6)
check("不理会客气话的：强停", (runs.stop("r3"), run.result["stdout"]) == (True, "起\n"))
check("已经跑完的：不说是我们停的", runs.stop("r1") is False)
check("还没跑起来就停：以后也不会跑", (runs.stop("r4"), begin("r4", "echo x > r4.txt").tell(0, 1)["error"], pathlib.Path("r4.txt").exists()) == (True, R.STOPPED, False))
R.run_command("sleep 33.7 & sleep 33.8", "s5", 1)
check("到时限也连它起的一起停", not alive("sleep 33.[78]"))
r = R.run_command("sleep 34.7 & echo ok", None, 5)
check("自己结束的：留在后台的不动，也不用等它", (r["stdout"], alive("sleep 34.7")) == ("ok\n", True))
subprocess.run(["pkill", "-f", "sleep 34.7"])
print("失败", BAD)
sys.exit(bool(BAD))
