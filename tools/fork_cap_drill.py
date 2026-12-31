#!/usr/bin/env python3
"""Fork 上限与休眠唤醒实测（直接调编排层工具；用 agent-backend 的 venv 跑）。

需要集群以 CELL_IDLE_SLEEP_MINUTES=0.5 起（缩短休眠等待），跑完要恢复默认 15。
结果靠人看打印：标了「应被拒」的那几步必须是拒绝。
"""
import os
import pathlib
import re
import subprocess
import time

from use_backend import BACKEND

os.chdir(BACKEND)
from agent.common import db
from agent.compute import forks  # noqa: E402
from agent.tools.registry import TOOLS  # noqa: E402  与服务里一样带闸门

# docker / colima 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
COLIMA_HOME = pathlib.Path.home() / ".colima-hatch"
os.environ["DOCKER_HOST"] = os.environ.get("DOCKER_HOST") or f"unix://{COLIMA_HOME}/default/docker.sock"
os.environ["COLIMA_HOME"] = str(COLIMA_HOME)

tools = {t.name: t for t in TOOLS}
SLEEP_WAIT_S = 300


def say(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def shell(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()


def vm_memory():
    return shell("colima ssh -- grep -E 'MemAvailable' /proc/meminfo")


def fork(name):
    return tools["fork_sandbox"].invoke({"name": name})


def run_in(fork_id, cmd):
    return tools["sandbox_exec"].invoke({"name": "sandbox_exec", "args": {"command": cmd, "env": fork_id}, "id": "", "type": "tool_call"}).content


def drop(fork_id):
    return tools["drop_fork"].invoke({"fork_id": fork_id})


def container_of(fork_id):
    return "hatch-sandbox-" + fork_id.removeprefix("fork-")


def state_of(fork_id):
    with db.connect() as c:
        row = c.execute("select state from cell_activity where cell=%s", (fork_id,)).fetchone()
    return row[0] if row else None


def wait_asleep(fork_id):
    """返回等了几秒；到上限还没睡下返回 None。"""
    started = time.time()
    while time.time() - started < SLEEP_WAIT_S:
        if state_of(fork_id) == "sleeping":
            return time.time() - started
        time.sleep(3)
    return None


def drill(created):
    """created 由调用方拿着：中途失败也知道要清理哪些。"""
    def create(label):
        message = fork(f"drill-{label}")
        say(f"建 {label}:", message)
        fork_id = re.search(r"fork-[0-9a-f]{8}", message)[0]
        created.append(fork_id)
        return fork_id

    a = create("A")
    say("VM 内存（A 运行）", vm_memory())
    say(shell("docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' " + container_of(a)))
    say("建 B（应被拒，running 上限）:", fork("drill-B"))
    say("A 里执行:", run_in(a, "echo hello-from-A").splitlines()[1])

    say("等 A 被 warden 休眠…")
    waited = wait_asleep(a)
    say("A 没有休眠！" if waited is None else f"A 休眠耗时 {waited:.0f}s")
    say("docker 状态:", shell(f"docker ps -a --filter name={container_of(a)} --format '{{{{.Names}}}} {{{{.Status}}}}'"))
    say("VM 内存（A 休眠）", vm_memory())
    started = time.time()
    output = run_in(a, "echo woke-A && cat /proc/1/cmdline | head -c 20")
    say(f"唤醒 A 并执行（耗时 {time.time() - started:.1f}s）:", output.splitlines()[:2], "state=", state_of(a))

    say("等 A 再次休眠…")
    wait_asleep(a)
    b = create("B")
    say("唤醒 A（B 在运行，应被拒）:", run_in(a, "echo x"))
    wait_asleep(b)
    wait_asleep(create("C"))
    say("建 D（应被拒，总数上限）:", fork("drill-D"))
    say("list_forks:")
    print(tools["list_forks"].invoke({}))


def main():
    say(f"上限配置 FORK_MAX_RUNNING={forks.MAX_RUNNING} FORK_MAX_LIVE={forks.MAX_LIVE} "
        f"idle={os.environ.get('CELL_IDLE_SLEEP_MINUTES')} min")
    say("VM 内存（建 fork 前）", vm_memory())
    created = []
    try:
        drill(created)
    finally:
        for fork_id in created:
            say("清理", fork_id, drop(fork_id))
        say("清理后还在的副本容器:", shell("docker ps -a --filter name=hatch-sandbox- --format '{{.Names}}'").replace("\n", " "))


if __name__ == "__main__":
    main()
    os._exit(0)   # 直接退，不等编排层模块留下的后台线程
