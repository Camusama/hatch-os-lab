#!/usr/bin/env python3
"""两件事，对着线上 hatch 做：
A. 强制重启平台层，VM 与容器不受影响。
B. 整台睡着时从宿主机打 18088 让 bob 给 alice 发一条（真的 edge、sentinel、同伴容器）：
   前两次发送方 4 秒就等不及走掉，第三次等到底；alice 只能收到一次。
用法（在仓库根，先 set -a; . ./.env）：/usr/bin/python3 本文件
"""
import http.client, json, os, pathlib, socket, subprocess, time, uuid
HOME = pathlib.Path.home()
ENV = {**os.environ, "DOCKER_HOST": f"unix://{HOME}/.colima-hatch/default/docker.sock"}
T = {"X-Main-Agent-Token": os.environ["MAIN_AGENT_TOKEN"], "Content-Type": "application/json"}
t0, gap = time.time(), 0
def say(*a): print(f"[{time.time()-t0:5.1f}s]", *a, flush=True)
def control(method, path):
    c = http.client.HTTPConnection("p", timeout=200); c.sock = socket.socket(socket.AF_UNIX); c.sock.settimeout(200)
    c.sock.connect(str(HOME / ".hatch-platform/control.sock")); c.request(method, path); return json.loads(c.getresponse().read())
def edge(method, path, body=None, timeout=60):
    c = http.client.HTTPConnection("127.0.0.1", 18088, timeout=timeout)
    try:
        c.request(method, path, body and json.dumps(body), T); return json.loads(c.getresponse().read())
    finally: c.close()
def started(): return subprocess.run("docker ps --format '{{.Names}}' | sort | xargs docker inspect -f '{{.Name}} {{.State.StartedAt}}'", shell=True, env=ENV, text=True, capture_output=True).stdout
def hostagent(): return subprocess.run("pgrep -f 'colima-hatch/_lima/colima/ha.pid'", shell=True, text=True, capture_output=True).stdout.split()
def pid(): return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/com.marcus.hatch-platform"], text=True, capture_output=True).stdout.split("pid = ")[1].split()[0]

say("A. 重启前 平台层", pid(), "VM 进程", hostagent()); before = started(), hostagent()
subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/com.marcus.hatch-platform"], check=True)
t = time.time()
while True:
    try: r = edge("GET", "/health"); break
    except ConnectionRefusedError: gap = time.time() - t; time.sleep(0.05)
say(f"重启后端口拒绝连接约 {gap:.1f} 秒，之后来的先被接住，{time.time()-t:.1f} 秒时答了：", r)
say("   重启后 平台层", pid(), control("GET", "/status")["last_wake"])
say("   VM 进程与每个容器的启动时间都没变：", (started(), hostagent()) == before)

text = f"周六下午两点打羽毛球，来吗？（{uuid.uuid4().hex[:6]}）"
p = edge("POST", "/propose-bob", {"payload": text, "to": "alice"}); say("B. 提议：", p.get("decision")); assert p["decision"] == "approved", p
body = {"payload": text, "approval_hash": p["hash"], "to": "alice"}
while True:
    s = control("POST", "/sleep?idle_s=0")
    if s["state"] == "asleep": break
    say("   没睡：", s["error"]); time.sleep(1)
say("   整台睡下，colima：", subprocess.run(["colima", "status"], env={**ENV, "COLIMA_HOME": f"{HOME}/.colima-hatch"}, text=True, capture_output=True).stderr.strip()[-30:])
for n, wait in enumerate((4, 4, 120), 1):
    try: say(f"   第 {n} 次发，最多等 {wait} 秒：", edge("POST", "/send-bob", body, wait))
    except OSError as e: say(f"   第 {n} 次发，最多等 {wait} 秒：没等到，走了（{type(e).__name__}）")
say("   唤醒：", control("GET", "/status")["last_wake"])
got = edge("GET", "/received-alice").get("received", [])
say("   alice 收到这条的次数：", sum(text in json.dumps(m, ensure_ascii=False) for m in got))
try: say("   再拿同一张批文重发一次：", edge("POST", "/send-bob", body))
except OSError as e: say(e)
got = edge("GET", "/received-alice").get("received", [])
say("   重发之后仍是：", sum(text in json.dumps(m, ensure_ascii=False) for m in got))
log = (HOME / ".hatch-platform/platform.log").read_text()
say("   平台层日志里有没有这条内容：", text[:6] in log or text[-7:-1] in log)
