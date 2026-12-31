#!/usr/bin/env python3
"""连接器的离线测试：执行器真跑（在临时文件夹里、用当前账号）、协议规矩、两边各写一份的东西对得上。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/connector_tests.py
配对到出结果的全链路在 connector_db_tests.py。低权限账号的隔离要装好之后在 Mac 上验，这里测不到。"""
import base64
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-backend" / "src"))
sys.dont_write_bytecode = True
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull
from agent.connector import link_rules as rules  # noqa: E402

spec = importlib.util.spec_from_file_location("hatch_connector", ROOT / "connector" / "hatch_connector.py")
hc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hc)
WS = pathlib.Path(tempfile.mkdtemp()).resolve()
os.environ["HATCH_WORKSPACE"] = str(WS)
RUNNER = [sys.executable, str(ROOT / "connector" / "root" / "hatch_run.py")]
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def ask(command, params=None, timeout_ms=None):
    return hc.Running(RUNNER, {"command": command, "params": params or {}, "timeout_ms": timeout_ms}).wait(60)


def sh(cmd, **k):
    return ask("system.run", {"command": cmd}, **k)["payload"]


def alive(pid):
    return subprocess.run(["/bin/kill", "-0", str(pid)], capture_output=True).returncode == 0


# ---- 0 先看代码，再起进程：出现「一把停掉」的写法就到此为止（2026-12-29 16:28 的事故）
BROAD = re.compile(r"kill\(\s*-\s*1|\bkill\s+(-\w+\s+)*(--\s+)?-1\b|\bkill\s+(-\w+\s+)*0\b|\bkillall\b|\bpkill\b[^\n]*\s-[uUgG]|killpg\((?!proc\.pid,)")


def broad_kills():
    places = [ROOT / "connector", ROOT / "agent-backend" / "src", ROOT / "agent-backend" / "tests", ROOT / "agent-backend" / "cluster", ROOT / "services"]
    files = [p for d in places for p in d.rglob("*") if p.is_file() and p.suffix in (".py", ".sh", "") and p != pathlib.Path(__file__).resolve()]
    return sorted(str(p.relative_to(ROOT)) for p in files if BROAD.search(p.read_text(errors="ignore")))


check("这条检查真认得出那些写法", [bool(BROAD.search(s)) for s in ("os.kill(-1, signal.SIGKILL)", "kill -9 -1", "kill -- -1", "pkill -9 -u me", "killall x", "os.killpg(0, 9)", "os.killpg(proc.pid, 9)", "kill -0 12")], [True] * 6 + [False] * 2)
found = broad_kills()
check("没有按账号一把停掉进程的写法", found, [])
if BAD:
    sys.exit("代码里有会误停别的程序的写法，后面起进程的测试不跑了")
bystander = subprocess.Popen(["/bin/sleep", "600"])   # 同一个账号下的旁人，全部测完它必须还在

# ---- 1 执行器：system.run
r = sh("pwd; echo err >&2; exit 3")
check("从工作文件夹开始，两路输出分开，退出码照实", (r["stdout"], r["stderr"], r["exit_code"], r["timed_out"]), (f"{WS}\n", "err\n", 3, False))
os.environ["DATABASE_URL"] = "postgresql://secret@x/y"
check("连接器的环境变量不带给命令", "secret" in sh("env")["stdout"], False)
check("引号、中文原样执行", sh("""printf '%s|' "a  b" '$HOME' "it's"; echo 中文""")["stdout"], "a  b|$HOME|it's|中文\n")
t = time.monotonic()
r = sh("echo a; sleep 30", timeout_ms=700)
check("超时：停掉，已有的输出还在", (r["timed_out"], r["exit_code"], r["stdout"], time.monotonic() - t < 5), (True, None, "a\n", True))
r = sh("sleep 41 & echo $!")
time.sleep(0.3)
check("后台进程不拖住结果，也不留下", (r["exit_code"], r["duration_ms"] < 5000, alive(int(r["stdout"]))), (0, True, False))
r = ask("system.run", {"command": "yes 中文 | head -c 3000000"})
check("刷屏的输出截断，整条消息不超过 256 KB", (r["payload"]["truncated"], len(json.dumps(r)) < rules.MAX_MESSAGE_BYTES), (True, True))
run = hc.Running(RUNNER, {"command": "system.run", "params": {"command": f"echo $$ > {WS}/pid; sleep 42"}})
while not (WS / "pid").exists() or not (WS / "pid").read_text().strip():
    time.sleep(0.05)
pid = int((WS / "pid").read_text())
was = alive(pid)
run.stop()
run.proc.wait(10)
check("连接器没了，正在跑的跟着停", (was, alive(pid)), (True, False))
check("不认识的命令、空命令都不跑", [ask("_reap")["ok"], ask("rm")["ok"], ask("system.run", {"command": " "})["ok"]], [False] * 3)

# ---- 2 文件与状况
f, big = str(WS / "d" / "f.bin"), os.urandom(150_000)
sha = __import__("hashlib").sha256(big).hexdigest()
parts = [big[i:i + 65536] for i in range(0, len(big), 65536)]


def put(sha256, path=f, **more):
    at, got = 0, None
    for i, part in enumerate(parts):
        got = ask("file.write", {"path": path, "data_b64": base64.b64encode(part).decode(), "offset": at, "create_parents": True,
                                 "final": i == len(parts) - 1, "sha256": sha256, **more})
        at += len(part)
    return got


got = put(sha)
check("分块写，齐了才换上", (got["payload"]["complete"], pathlib.Path(f).read_bytes() == big, os.listdir(WS / "d")), (True, True, ["f.bin"]))
data, eof = b"", False
while not eof:
    p = ask("file.read", {"path": f, "offset": len(data)})["payload"]
    data, eof = data + base64.b64decode(p["data_b64"]), p["eof"]
check("分块读回来一样", data == big)
pathlib.Path(f).write_text("原来的")
check("哈希对不上就作废，原文件不动", (put("0" * 64)["ok"], pathlib.Path(f).read_text(), os.listdir(WS / "d")), (False, "原来的", ["f.bin"]))
check("不许覆盖时不覆盖", (put(sha, overwrite=False)["ok"], pathlib.Path(f).read_text()), (False, "原来的"))
check("相对路径、跳着写都拒", [ask("file.read", {"path": "a"})["ok"], ask("file.write", {"path": f, "data_b64": "", "offset": 9})["ok"]], [False] * 2)
os.mkfifo(WS / "pipe")
check("命名管道不读，不会卡住", ask("file.read", {"path": str(WS / "pipe")})["ok"], False)
if sys.platform == "darwin":
    h = ask("device.health")["payload"]
    check("device.health 有真数", (h["uid"], h["uptime_s"] > 0, h["memory_mb"]["total"] > 0), (os.getuid(), True, True))
    check("执行器用的是主人自己的账号：连接器不肯用它", "低权限账号" in hc.runner_problem(RUNNER))
check("执行器没装：说清楚，不换别的办法跑", bool(hc.runner_problem(["/usr/bin/false"])))
check("起不来也一样", bool(hc.runner_problem(["/没有这个文件"])))

# ---- 3 协议
for c, p in (("system.run", {"command": "ls 中文"}), ("system.run", {"command": "ls", "cwd": "/"}), ("file.read", {"path": "/甲", "offset": 1}),
             *(("system.run", {"command": "ls", "timeout_ms": t}) for t in (1, 15_000, 15_999, 60_000, 999_000))):
    check(f"批的内容两边算得一样：{c} {sorted(p)}", hc.content_of(c, p), rules.content_of(c, p))
check("带 cwd 的和不带的不是同一条", rules.content_of("system.run", {"command": "ls", "cwd": "/"}) != rules.content_of("system.run", {"command": "ls"}))
check("跑命令的时限两边一致", [hc.run_seconds(p) for p in ({}, {"timeout_ms": 1}, {"timeout_ms": 60_000}, {"timeout_ms": 999_000})],
      [rules.run_seconds(p) for p in ({}, {"timeout_ms": 1}, {"timeout_ms": 60_000}, {"timeout_ms": 999_000})])
one = hc.Connector(hc.Server("http://127.0.0.1:9"), "t", RUNNER, problem=lambda _r: "")
t = time.monotonic()
r = one.execute("i", {"command": "system.run", "params": {"command": "sleep 30", "timeout_ms": 1000}, "timeout_ms": 600_000})["payload"]
check("信封上写得再长，也只按批的时限跑", (r["timed_out"], time.monotonic() - t < 5), (True, True))
check("批了 15 秒的不等于批了两分钟", rules.content_of("system.run", {"command": "ls", "timeout_ms": 120_000}), "[env=host timeout=120] ls")
check("上限两边一致", (hc.MAX_MESSAGE_BYTES, hc.MAX_CONCURRENT, hc.DEFAULT_TIMEOUT_MS, hc.MAX_TIMEOUT_MS),
      (rules.MAX_MESSAGE_BYTES, rules.MAX_CONCURRENT, rules.DEFAULT_TIMEOUT_MS, rules.MAX_TIMEOUT_MS))
check("上限照 sdk", (rules.MAX_MESSAGE_BYTES, rules.MAX_CONCURRENT, rules.DEFAULT_TIMEOUT_MS, rules.MAX_TIMEOUT_MS), (262144, 4, 120000, 600000))
check("没开始：在线接着等，太久或断线就取消", [rules.lost("sent", w, s, 120) for w, s in ((5, 1), (61, 1), (5, 31))], [None, "cancel", "cancel"])
check("开始了：在时限内接着等，断线或过时限就是结果不明", [rules.lost("started", w, s, 120) for w, s in ((100, 1), (5, 31), (131, 1))], [None, "unknown", "unknown"])
check("结束了的不再动", rules.lost("done", 999, 999, 1), None)


def refuses(url):
    try:
        return hc.check_server(url) and False
    except SystemExit:
        return True


check("口令只走 https 或本机", [refuses(u) for u in ("http://a.com", "http://192.168.1.2:2024", "https://a.com", "http://127.0.0.1:2024")], [True, True, False, False])
hc.CONFIG = WS / "home" / "pairing.json"
check("没配对就正常退出：开机自动上线时不会反复重来", hc.run(), 0)
hc.CONFIG.parent.mkdir()
WAIT = ("import importlib.util,pathlib,sys; s=importlib.util.spec_from_file_location('c', sys.argv[1]); m=importlib.util.module_from_spec(s); "
        "s.loader.exec_module(m); m.CONFIG=pathlib.Path(sys.argv[2]); held=m.only_one(); print('轮到我', flush=True)")
held = hc.only_one()
second = subprocess.Popen([sys.executable, "-B", "-c", WAIT, str(ROOT / "connector" / "hatch_connector.py"), str(hc.CONFIG)], stdout=subprocess.PIPE, text=True)
time.sleep(1)
waiting = second.poll()
held.close()
check("同一台只有一个在领命令：第二个排着，前一个退出才接手", (waiting, second.communicate(timeout=10)[0]), (None, "轮到我\n"))
plist = hc.agent_plist()
check("自动上线：崩了会再起，正常退出（撤销配对）不再起", (plist["RunAtLoad"], plist["KeepAlive"]), (True, {"SuccessfulExit": False}))
check("跑命令的账号按编号查名字", hc.account_name({"uid": os.getuid(), "account": "x"}), __import__("pwd").getpwuid(os.getuid()).pw_name)
check("从头到尾没有动到同账号的别的进程", bystander.poll(), None)
bystander.kill()
print("失败", BAD, flush=True)
sys.exit(bool(BAD))
