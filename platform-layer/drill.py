#!/usr/bin/env python3
"""真机演练，只对一次性的小 VM（~/.colima-pldrill），绝不对 hatch：真停、真冷启动、真 launchd。约一分半钟。

先准备（目录必须先建，否则 colima 会悄悄改用 ~/.colima）：
  mkdir ~/.colima-pldrill && COLIMA_HOME=~/.colima-pldrill DOCKER_CONFIG=/tmp/pldrill-docker colima start \
    --cpu 1 --memory 1 --disk 5 --vm-type vz --mount none --activate=false --ssh-config=false
  把 hatchos/edge:1.0 导进去（docker save / docker load）
跑完：COLIMA_HOME=~/.colima-pldrill colima delete --data -f，再删目录。
"""
import http.client
import json
import os
import pathlib
import plistlib
import socket
import subprocess
import time

HERE = pathlib.Path(__file__).resolve().parent
HOME = pathlib.Path.home()
VM_HOME, STATE = HOME / ".colima-pldrill", HOME / ".hatch-platform-drill"
LABEL = "com.marcus.hatch-platform-drill"
ENV = {**os.environ, "PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin", "COLIMA_HOME": str(VM_HOME),
       "DOCKER_HOST": f"unix://{VM_HOME}/default/docker.sock", "DOCKER_CONFIG": str(STATE / "docker")}
FRONT, OBSERVE, BEHIND = 17990, 17991, 17988
results = []


def sh(*argv, ok=True):
    p = subprocess.run(argv, env=ENV, text=True, capture_output=True, timeout=120)
    if ok and p.returncode:
        raise SystemExit(f"{argv}: {p.stderr}")
    return (p.stdout + p.stderr).strip()


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def control(method, path):
    c = http.client.HTTPConnection("x", timeout=200)
    c.sock = socket.socket(socket.AF_UNIX)
    c.sock.settimeout(200)
    c.sock.connect(str(STATE / "control.sock"))
    c.request(method, path)
    return json.loads(c.getresponse().read())


def ask(port, method="GET", path="/received", body=None, timeout=120):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request(method, path, None if body is None else json.dumps(body))
        return json.loads(c.getresponse().read())
    except (OSError, http.client.HTTPException) as exc:
        return {"error": type(exc).__name__}
    finally:
        c.close()


def vm_down():
    """双证据：colima 说没在跑，端口也连不上。"""
    said = sh("colima", "status", ok=False)
    return "not running" in said and "error" in ask(BEHIND, timeout=3), said[-90:]


def until(want, limit=60):
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        try:
            if control("GET", "/status")["state"] == want:
                return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


def prepare():
    STATE.mkdir(mode=0o700, exist_ok=True)
    sh("docker", "rm", "-f", "drill-edge", "drill-late", "drill-inner", ok=False)
    sh("docker", "volume", "rm", "drill-mail", ok=False)
    for name, extra in (("drill-edge", ["-p", f"127.0.0.1:{BEHIND}:8006", "-v", "drill-mail:/mail"]),
                        ("drill-late", []), ("drill-inner", [])):
        sh("docker", "create", "--restart", "unless-stopped", "--name", name, *extra, "hatchos/edge:1.0",
           "python3", "/receiver.py")
        sh("docker", "cp", str(HERE / "drill_receiver.py"), f"{name}:/receiver.py")
        sh("docker", "start", name)
    sh("docker", "stop", "-t", "1", "drill-inner")   # 当作里层已经睡着的沙箱
    cfg = {"colima_home": str(VM_HOME), "state_dir": str(STATE), "identity": "drill-edge",
           "services": {"edge": {"listen": FRONT, "upstream": BEHIND, "observe": OBSERVE}},
           "probes": [[BEHIND, "/health"]], "required": ["drill-edge", "drill-late"], "start_last": ["drill-late"],
           "before_stop": [["stop", "-t", "1", "drill-late"]]}
    (STATE / "drill.json").write_text(json.dumps(cfg))
    with open(HERE / "com.marcus.hatch-platform.plist", "rb") as f:   # 和正式的同一份，只换名字和配置
        job = plistlib.load(f)
    job.update(Label=LABEL, ProgramArguments=["/usr/bin/python3", str(HERE / "server.py"), str(STATE / "drill.json")])
    plist = STATE / "job.plist"
    plist.write_bytes(plistlib.dumps(job))
    sh("launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist))


def main():
    prepare()
    check("平台层由 launchd 启动，认出 VM 醒着", until("awake"))
    inner_before = sh("docker", "inspect", "-f", "{{.State.StartedAt}}", "drill-inner")

    t0 = time.monotonic()
    said = control("POST", "/sleep?idle_s=0")
    down, evidence = vm_down()
    check("手动休眠：整台 VM 停了（colima 状态 + 端口不通）", said["state"] == "asleep" and down,
          f"用时 {time.monotonic() - t0:.1f}s；{evidence}")
    check("睡着时观察口不叫醒它", "error" in ask(OBSERVE, timeout=3) and control("GET", "/status")["state"] == "asleep")

    msg = {"id": "m-1", "text": "CANARY-drill-77"}
    t0 = time.monotonic()
    check("发送方只等 3 秒就放弃", "error" in ask(FRONT, "POST", "/deliver", msg, timeout=3))
    tries = 1
    while True:   # 照发件箱的规矩：同一个编号，隔一会儿再送
        tries += 1
        got = ask(FRONT, "POST", "/deliver", msg, timeout=12)
        if "received" in got:
            break
        time.sleep(1)
    first = time.monotonic() - t0
    asked = sh("docker", "exec", "drill-edge", "cat", "/mail/requests.log").split()
    check("睡着时来信：叫醒 VM，重试后送达，收方恰好记一次",
          [m["id"] for m in ask(FRONT)["received"]] == ["m-1"] and asked == ["m-1"],
          f"共试 {tries} 次，收方只见过 {len(asked)} 次请求，从第一次发到送达 {first:.1f}s")
    print("      唤醒分段：", json.dumps(control("GET", "/status")["last_wake"], ensure_ascii=False), flush=True)
    check("要后开的容器也开了，里层睡着的没被顺手叫醒",
          sh("docker", "inspect", "-f", "{{.State.Running}}", "drill-late") == "true"
          and sh("docker", "inspect", "-f", "{{.State.Running}} {{.State.StartedAt}}", "drill-inner")
          == f"false {inner_before}")

    control("POST", "/sleep?idle_s=0")
    t0 = time.monotonic()
    got = ask(FRONT, "POST", "/deliver", {"id": "m-2", "text": "x"})
    check("肯等的发送方：一次连接等到底，直接成功", got == {"received": True, "duplicate": False},
          f"{time.monotonic() - t0:.1f}s")
    print("      唤醒分段：", json.dumps(control("GET", "/status")["last_wake"], ensure_ascii=False), flush=True)

    boot = sh("docker", "inspect", "-f", "{{.State.StartedAt}}", "drill-edge")
    sh("launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LABEL}")
    time.sleep(2)
    check("重启平台层：VM 没有跟着死，容器没有重启",
          until("awake") and sh("docker", "inspect", "-f", "{{.State.StartedAt}}", "drill-edge") == boot)
    check("平台层日志里没有消息内容", "CANARY-drill-77" not in (STATE / "platform.log").read_text())


try:
    main()
finally:
    sh("launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}", ok=False)
print("全过" if results and all(results) else "有没过的")
