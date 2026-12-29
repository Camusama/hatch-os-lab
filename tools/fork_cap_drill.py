"""Fork 上限与休眠唤醒实测（直接调编排层工具；用 agent-backend 的 venv 跑）。
需要集群以 CELL_IDLE_SLEEP_MINUTES=0.5 起（缩短休眠等待），跑完要恢复默认 15。"""
import os, subprocess, sys, time, re
sys.path.insert(0, os.path.expanduser("~/hatch-os-lab/agent-backend/src"))
os.chdir(os.path.expanduser("~/hatch-os-lab/agent-backend"))
from dotenv import load_dotenv; load_dotenv(".env")
from agent import db, forks
from agent.tools.registry import TOOLS   # 与服务里一样带闸门
g = {t.name: t for t in TOOLS}
# docker / colima 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
os.environ["DOCKER_HOST"] = os.environ.get("DOCKER_HOST") or "unix://" + os.path.expanduser("~/.colima-hatch/default/docker.sock")
os.environ["COLIMA_HOME"] = os.path.expanduser("~/.colima-hatch")

def t(): return time.strftime("%H:%M:%S")
def say(*a): print(t(), *a, flush=True)
def sh(cmd): return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()
def state(fid):
    with db.connect() as c:
        r = c.execute("select state from cell_activity where cell=%s", (fid,)).fetchone()
    return r[0] if r else None
def fid_of(msg): return re.search(r"fork-[0-9a-f]{8}", msg).group(0)
def wait_state(fid, want, limit=300):
    t0 = time.time()
    while time.time() - t0 < limit:
        if state(fid) == want: return time.time() - t0
        time.sleep(3)
    return None
def mem(): return sh("colima ssh -- grep -E 'MemAvailable' /proc/meminfo")
def fork(n): return g["fork_sandbox"].invoke({"name": n})
def exec_(fid, cmd): return g["sandbox_exec"].invoke({"command": cmd, "env": fid})
def drop(fid): return g["drop_fork"].invoke({"fork_id": fid})
say("上限配置 FORK_MAX_RUNNING=%d FORK_MAX_LIVE=%d idle=%s min" % (forks.MAX_RUNNING, forks.MAX_LIVE, os.environ.get("CELL_IDLE_SLEEP_MINUTES")))
say("VM 内存（建 fork 前）", mem())
created = []
try:
    r = fork("drill-A"); say("建 A:", r); A = fid_of(r); created.append(A)
    say("VM 内存（A 运行）", mem()); say(sh("docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' hatch-sandbox-" + A[5:]))
    say("建 B（应被拒，running 上限）:", fork("drill-B"))
    say("A 里执行:", exec_(A, "echo hello-from-A").splitlines()[1])
    say("等 A 被 warden 休眠…"); w = wait_state(A, "sleeping")
    say("A 休眠耗时 %.0fs" % w if w else "A 没有休眠！"); say("docker 状态:", sh("docker ps -a --filter name=hatch-sandbox-%s --format '{{.Names}} {{.Status}}'" % A[5:]))
    say("VM 内存（A 休眠）", mem())
    t0 = time.time(); out = exec_(A, "echo woke-A && cat /proc/1/cmdline | head -c 20"); 
    say("唤醒 A 并执行（耗时 %.1fs）:" % (time.time() - t0), out.splitlines()[:2], "state=", state(A))
    say("等 A 再次休眠…"); wait_state(A, "sleeping")
    r = fork("drill-B"); say("A 休眠后建 B:", r); B = fid_of(r); created.append(B)
    say("唤醒 A（B 在运行，应被拒）:", exec_(A, "echo x"))
    wait_state(B, "sleeping")
    r = fork("drill-C"); say("建 C:", r); C = fid_of(r); created.append(C)
    wait_state(C, "sleeping")
    pass
    say("建 D（应被拒，总数上限）:", fork("drill-D"))
    say("list_forks:"); print(g["list_forks"].invoke({}))
finally:
    for f in created: say("清理", f, drop(f))
    say("清理后 forks 未删数:", sh("docker ps -a --filter name=hatch-sandbox- --format '{{.Names}}'").replace("\n", " "))
os._exit(0)
