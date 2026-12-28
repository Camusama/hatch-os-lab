"""B17 / B15 重跑时盯着 VM：每秒一次真的请求 GET /hub/arch，同时看容器实况，逐次落盘；结束时收容器事件。只读。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/rerun-monitor.py 最长秒数 停止文件"""
import os, subprocess, sys, time
from dotenv import load_dotenv
load_dotenv(".env"); sys.path.insert(0, "src")
from agent import auth, hub  # auth：给内部调用带上令牌
D = ["docker", "-H", "unix://" + os.path.expanduser("~/.colima-hatch/docker.sock")]
now = lambda: time.strftime("%H:%M:%S")
def look():
    c = subprocess.run(D + ["inspect", "-f", "{{.State.Status}} StartedAt={{.State.StartedAt}}", "hatch-sandbox"], capture_output=True, text=True).stdout.strip()
    try:
        a = hub._http("GET", "/hub/arch", None, timeout=8); vm, fs = a["vm"]["state"], a["fs"]["state"]
    except Exception as e:
        vm = fs = "没应答:" + type(e).__name__
    return vm, fs, c
t0, last, rows = time.time(), None, []
print(now(), "监控开始", flush=True)
while time.time() - t0 < float(sys.argv[1]) and not os.path.exists(sys.argv[2]):
    s = look(); rows.append(s)
    print(now(), f"VM={s[0]} FS={s[1]} 容器={s[2]}" if s != last else "同上", flush=True); last = s
    time.sleep(max(0, 1 - (time.time() - t0) % 1))
ev = subprocess.run(D + ["events", "--since", str(int(t0)), "--until", str(int(time.time())), "--filter", "container=hatch-sandbox", "--format", "{{.Time}} {{.Action}}"], capture_output=True, text=True).stdout.split("\n")
ev = [time.strftime("%H:%M:%S", time.localtime(int(x.split()[0]))) + " " + x.split(" ", 1)[1] for x in ev if x and "exec_" not in x]
print(now(), f"监控结束：采样 {len(rows)} 次；VM 状态 " + str({k: sum(r[0] == k for r in rows) for k in dict.fromkeys(r[0] for r in rows)})
      + "；FS 状态 " + str({k: sum(r[1] == k for r in rows) for k in dict.fromkeys(r[1] for r in rows)})
      + "；容器 " + str({k: sum(r[2].split()[0] == k for r in rows) for k in dict.fromkeys(r[2].split()[0] for r in rows)}) + f"；容器事件 {ev or '无'}")
