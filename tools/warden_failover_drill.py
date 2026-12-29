#!/usr/bin/env python3
"""杀持锁副本后的接管计时（在 agent-backend 目录下用它的 venv 跑）。

找到当前持租约的副本进程（holder 里的 pid），整树 kill -9，且不重启它；
每 0.5 秒采样 warden_lease 一行，记录易主时刻、epoch 变化，并核对旧主的租约过期后没有再被当成有效。
"""
import os
import re
import signal
import subprocess
import time

import use_backend  # noqa: F401  读入 DATABASE_URL
import psycopg

TTL_S = float(os.environ.get("WARDEN_LEASE_TTL_S", "15"))
WATCH_S = 90
SAMPLE_S = 0.5
GRACE_S = 5   # 过了 TTL 再宽限这么久，旧主还显示有效就算违规


def say(*parts):
    now = time.time()
    print(time.strftime("%H:%M:%S", time.localtime(now)) + ".%03d" % (now % 1 * 1000), *parts, flush=True)


def output(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()


def command_of(pid):
    return output("ps", "-o", "command=", "-p", str(pid))


def replica_root(pid):
    """从持锁进程往上找到 langgraph dev 的父进程。"""
    while True:
        parent = int(output("ps", "-o", "ppid=", "-p", str(pid)))
        command = command_of(parent)
        if not ("langgraph" in command and "--port" in command):
            return pid
        pid = parent


def process_tree(root):
    tree = [root]
    for pid in tree:   # 边走边加，直到没有新的子进程
        tree += [int(child) for child in output("pgrep", "-P", str(pid)).split()]
    return tree


def read_lease(c):
    """(持有者, epoch, 过期了没有, 还剩几秒)"""
    return c.execute("select holder,epoch,expires_at<now(),extract(epoch from expires_at-now()) "
                     "from warden_lease").fetchone()


def watch_takeover(c, holder, epoch, killed_at):
    """返回 (接管用时, 违规采样次数)；没人接管时用时是 None。"""
    current, takeover_s, violations = (holder, epoch), None, 0
    while time.time() - killed_at < WATCH_S:
        now_holder, now_epoch, expired, _ = read_lease(c)
        elapsed = time.time() - killed_at
        if (now_holder, now_epoch) != current:
            say(f"易主：{current} -> ({now_holder}, {now_epoch})，距 kill {elapsed:.1f}s")
            current = (now_holder, now_epoch)
            takeover_s = elapsed if takeover_s is None else takeover_s
        violations += now_holder == holder and not expired and elapsed > TTL_S + GRACE_S
        time.sleep(SAMPLE_S)
    return takeover_s, violations


def main():
    c = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    holder, epoch, _, left = read_lease(c)
    say(f"持锁者 {holder} epoch={epoch} 租约剩 {left:.1f}s TTL={TTL_S}s")
    root = replica_root(int(re.match(r"pid(\d+)-", holder)[1]))
    command = command_of(root)
    port = re.search(r"--port (\d+)", command)
    port = port and port[1]
    say(f"副本进程树根 pid={root}（{command[-60:]}）端口={port}")

    tree = process_tree(root)
    killed_at = time.time()
    for pid in reversed(tree):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass   # 父进程一死它就跟着退了
    say(f"已 kill -9 整树 {tree}（不重启）")

    takeover_s, violations = watch_takeover(c, holder, epoch, killed_at)
    revived = output("lsof", "-ti", f"tcp:{port}") if port else "?"
    say(f"旧副本端口 {port} 上是否有进程重新出现：{revived or '没有（没被拉起）'}")
    say(f"接管用时 {takeover_s if takeover_s is None else round(takeover_s, 1)}s"
        f"（TTL {TTL_S}s，期望 ≤ TTL+续约间隔+轮询）；旧主租约在过期后仍被视为有效的采样次数：{violations}")


if __name__ == "__main__":
    main()
