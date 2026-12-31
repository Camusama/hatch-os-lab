"""沙箱里的程序：列出来，或者连同它起的一起停掉。"""
import os
import signal
import subprocess
import time

GRACE_S = 2   # 先客气地停，过这么久还在就强停


def group(leader):
    """leader 和它起的程序的编号（同一个进程组，自己另立门户的不算）。"""
    rows = subprocess.run(["ps", "-A", "-o", "pid=,pgid=,stat="], capture_output=True, text=True).stdout.split("\n")
    return {int(pid) for pid, pgid, state in (row.split() for row in rows if row.strip())
            if int(pgid) == leader and not state.startswith("Z")}


def stop(proc, spare=frozenset()):
    """停掉 proc 和它起的程序，spare 里的留着。返回时都已经没了。"""
    until, ours = time.time() + GRACE_S, group(proc.pid) - spare
    _send(ours, signal.SIGTERM)
    while (left := group(proc.pid) - spare) and time.time() < until:
        time.sleep(0.05)
    _send(left, signal.SIGKILL)
    proc.wait()
    _bury((ours | left) - {proc.pid})


def _bury(pids):
    """容器里本程序是 1 号进程，没了上级的程序归它收尸，不收就一直占着编号。"""
    for pid in pids:
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            continue   # 不归我们收


def _send(pids, sign):
    for pid in pids:
        try:
            os.kill(pid, sign)
        except ProcessLookupError:
            continue   # 刚好自己退出了


def everything():
    """给设置页看的：每个程序的编号、命令、状态。"""
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\x00", b" ").decode(errors="replace").strip()
            with open(f"/proc/{name}/stat") as f:
                state = f.read().rsplit(")", 1)[-1].split()[0]
        except OSError:
            continue   # 列目录之后它就退出了
        if cmd:
            found.append({"pid": int(name), "cmd": cmd, "state": state})
    return sorted(found, key=lambda p: p["pid"])
