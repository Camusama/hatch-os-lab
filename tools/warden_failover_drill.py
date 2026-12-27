"""杀持锁副本后的接管计时（用 agent-backend 的 venv 跑）。
找到当前持租约的副本进程（holder 里的 pid），整树 kill -9，且不重启它；
每 0.5 秒采样 warden_lease 一行，记录易主时刻、epoch 变化，并在期间断言任一时刻只有一个未过期持有者。"""
import os, re, signal, subprocess, sys, time, psycopg
for l in open('.env'):
    m = re.match(r'\s*DATABASE_URL\s*=\s*(.*)', l)
    if m: dsn = m.group(1).strip().strip('"\'')
c = psycopg.connect(dsn, autocommit=True)
def row(): return c.execute("select holder,epoch,expires_at<now(),extract(epoch from expires_at-now()) from warden_lease").fetchone()
def ts(): return time.strftime("%H:%M:%S") + ".%03d" % (time.time() % 1 * 1000)
h0, e0, _, left = row()
pid = int(re.match(r"pid(\d+)-", h0).group(1))
ttl = float(os.environ.get("WARDEN_LEASE_TTL_S", "15"))
print(ts(), f"持锁者 {h0} epoch={e0} 租约剩 {left:.1f}s TTL={ttl}s", flush=True)
# 找整棵进程树（langgraph dev 父进程 + 工作子进程），记下端口，确认杀后不被拉起
def children(p): return [int(x) for x in subprocess.run(["pgrep", "-P", str(p)], capture_output=True, text=True).stdout.split()]
def parent(p): return int(subprocess.run(["ps", "-o", "ppid=", "-p", str(p)], capture_output=True, text=True).stdout.strip())
top = pid
while True:
    pp = parent(top)
    cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pp)], capture_output=True, text=True).stdout
    if "langgraph" in cmd and "--port" in cmd: top = pp
    else: break
cmd = subprocess.run(["ps", "-o", "command=", "-p", str(top)], capture_output=True, text=True).stdout.strip()
port = re.search(r"--port (\d+)", cmd)
print(ts(), f"副本进程树根 pid={top}（{cmd[-60:]}）端口={port and port.group(1)}", flush=True)
tree = [top]; i = 0
while i < len(tree): tree += children(tree[i]); i += 1
t_kill = time.time()
for p in reversed(tree):
    try: os.kill(p, signal.SIGKILL)
    except ProcessLookupError: pass
print(ts(), f"已 kill -9 整树 {tree}（不重启）", flush=True)
violations = 0; last = (h0, e0); t_take = None
while time.time() - t_kill < 90:
    h, e, expired, left = row()
    if (h, e) != last:
        print(ts(), f"易主：{last} -> ({h}, {e})，距 kill {time.time()-t_kill:.1f}s", flush=True)
        if t_take is None: t_take = time.time() - t_kill
        last = (h, e)
    if h == h0 and not expired and time.time() - t_kill > ttl + 5: violations += 1
    time.sleep(0.5)
alive = subprocess.run(["lsof", "-ti", f"tcp:{port.group(1)}"], capture_output=True, text=True).stdout.strip() if port else "?"
print(ts(), f"旧副本端口 {port and port.group(1)} 上是否有进程重新出现：{alive or '没有（没被拉起）'}")
print(ts(), f"接管用时 {t_take if t_take is None else round(t_take,1)}s（TTL {ttl}s，期望 ≤ TTL+续约间隔+轮询）；旧主租约在过期后仍被视为有效的采样次数：{violations}")
