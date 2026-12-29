"""B16 期间盯着 VM：每秒一次，记界面同源状态（arch_status.arch_status）和容器实况，另收 docker start 事件。只读。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/b16-monitor.py 最长秒数 停止文件"""
import os, subprocess, sys, time
from dotenv import load_dotenv
load_dotenv(".env"); sys.path.insert(0, "src")
from agent import arch_status
D = ["docker", "-H", "unix://" + os.path.expanduser("~/.colima-hatch/docker.sock")]
now = lambda: time.strftime("%H:%M:%S")
def look():
    a = arch_status.arch_status()
    c = subprocess.run(D + ["inspect", "-f", "{{.State.Status}} StartedAt={{.State.StartedAt}}", "hatch-sandbox"], capture_output=True, text=True).stdout.strip()
    return f"VM={a['vm']['state']} FS={'connected' if a['fs'].get('connected', a['fs'].get('state') == 'connected') else a['fs']} 容器={c}"
t0, last, n, seen = time.time(), None, 0, set()
print(now(), "监控开始", flush=True)
while time.time() - t0 < float(sys.argv[1]) and not os.path.exists(sys.argv[2]):
    s = look(); n += 1; seen.add(s)
    if s != last: print(now(), s, flush=True); last = s
    time.sleep(max(0, 1 - (time.time() - t0) % 1))
ev = subprocess.run(D + ["events", "--since", str(int(t0)), "--until", str(int(time.time())), "--filter", "container=hatch-sandbox", "--format", "{{.Action}}"], capture_output=True, text=True).stdout.split()
print(now(), f"监控结束：采样 {n} 次，出现过 {len(seen)} 种状态，容器事件 {ev or '无'}，最后 {last}")
