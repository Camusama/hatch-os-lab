#!/usr/bin/env python3
"""B11 快速版：不等 15 分钟，让主沙箱现在就按正式休眠流程睡下（用 agent-backend 的 venv 跑）。

直接调用编排层真正的 warden.cell_sleep_round()（刷新活动时间 → 判闲置 → 停容器 → 写 sleeping），
只在本进程里把闲置阈值换成几秒。不改线上配置，不重启集群。
没有覆盖：协调器自己等满 15 分钟到点触发；动过 pace.py 或休眠代码时才用完整版测它。

用法：cell_sleep_drill.py [阈值秒数，默认 10]
退出码：0 睡下了，1 没睡下或出错，2 条件不合适、没有动手。唤醒由界面上再发一条命令来测。
"""
import os
import sys
import time

from use_backend import BACKEND

IDLE_S = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0
os.chdir(BACKEND)
os.environ["CELL_IDLE_SLEEP_MINUTES"] = str(IDLE_S / 60)
from agent.background import warden
from agent.common import db
from agent.compute import cells  # noqa: E402  import 不会起协调器，短阈值只在本进程里用

WAIT_IDLE_S = 90
SLEEP_TRIES, SLEEP_RETRY_S = 6, 5


class NotNow(Exception):
    """条件不合适，没有动手。"""


def query(sql):
    with db.connect() as c:
        return c.execute(sql).fetchall()


def say(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def sandbox_state():
    rows = query("select state from cell_activity where cell='sandbox'")
    return rows[0][0] if rows else None


def require_only_sandbox_awake():
    others = [r[0] for r in query("select cell from cell_activity where state='running' and cell<>'sandbox'")]
    if others:
        raise NotNow(f"还有别的 cell 醒着，会被一起停掉： {others}")
    if sandbox_state() != "running":
        raise NotNow("主沙箱不是醒着的，先在界面上让它跑一条命令")


def wait_until_idle(started):
    """等到真的空闲（pace 余温约 30 秒），不打断正在干活的对话。"""
    while True:
        tier = query("select tier from pace_state")[0][0]
        busy = query("select count(*) from subconversations where status='running'")[0][0]
        if tier == "idle" and not busy:
            return
        if time.time() - started > WAIT_IDLE_S:
            raise NotNow(f"{WAIT_IDLE_S} 秒内没空闲下来（pace={tier}，运行中子对话 {busy}）")
        time.sleep(2)


def drill() -> int:
    require_only_sandbox_awake()
    started = time.time()
    wait_until_idle(started)
    say(f"pace=idle，用时 {time.time() - started:.0f}s；开始按 {IDLE_S:g}s 阈值走正式休眠流程")
    for _ in range(SLEEP_TRIES):
        warden.cell_sleep_round()
        if sandbox_state() == "sleeping":
            break
        time.sleep(SLEEP_RETRY_S)
    state, unreachable = sandbox_state(), "error" in cells.probe("sandbox")
    asleep = state == "sleeping" and unreachable
    say("已睡下" if asleep else "没睡下",
        f"state={state} 探活={'不通' if unreachable else '仍通'} 共 {time.time() - started:.0f}s")
    return 0 if asleep else 1


def main() -> int:
    try:
        return drill()
    except NotNow as why:
        say("停手：", why)
        return 2
    except Exception as exc:
        say("出错：", type(exc).__name__, exc)
        return 1


if __name__ == "__main__":
    os._exit(main())   # 直接退，不等编排层模块留下的后台线程
