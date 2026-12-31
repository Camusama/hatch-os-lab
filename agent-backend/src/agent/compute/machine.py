"""整台 VM 的睡与醒：什么时候许它睡，由这里和平台层两边都点头。

里层（沙箱、同伴）各睡各的，见 cells.py；外层是整台，安全盒等也在里面，跟着一起睡；文件服务直接跑在这台 Mac 上，不跟着睡。
这里管编排层知道的那一半：有任务、有对话在回复、有没送到的消息、里层还有醒着的，都不停。
还有没有连接开着、闲了多久，归平台层看。
"""
import datetime as dt
import logging
import time

from agent.common import db
from agent.common.env import env_float
from agent.compute import cells, lifecycle
from integrations import lg_client
from integrations.hatchos import edge_client, platform_client

_log = logging.getLogger(__name__)
BUSY_MAX_AGE_S = 900      # 与协调器判 stalled 的 15 分钟一致，更老的 busy 当残留
RECHECK_S = 60            # 闲够了却没睡成（有连接开着之类），隔这么久再看


def idle_minutes() -> float:
    return env_float("MACHINE_IDLE_SLEEP_MINUTES", 15)


def state() -> str:
    return platform_client.state(edge_client.url())


def busy() -> str | None:
    """有活在跑就不能睡，否则会把跑到一半的命令掐断。"""
    with db.connect() as c:
        if c.execute("select 1 from subconversations where status='running' limit 1").fetchone():
            return "有任务正在进行，等它结束再休眠。"
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=BUSY_MAX_AGE_S)
    rows = lg_client.post("/threads/search", {"status": "busy", "limit": 50}, timeout=8)
    if any(dt.datetime.fromisoformat(r["updated_at"]) >= cutoff for r in rows):
        return "有对话正在回复，等它说完再休眠。"
    return None


def undelivered(c) -> bool:
    """发件箱里还有没送到的。投递由 VM 里的 sentinel 做，整台睡着就没人送了。"""
    return bool(c.execute("select 1 from outbox where delivered_at is null and failed_at is null limit 1").fetchone())


def _blocked() -> str | None:
    with db.connect() as c:
        if undelivered(c):
            return "还有消息没送到，等送到再休眠。"
    return busy()


def _sleep(idle_s: float) -> str | None:
    t0 = time.monotonic()
    why = platform_client.sleep(idle_s)
    if not why:
        lifecycle.record("release", "vm", time.monotonic() - t0)
    return why


def sleep_now() -> str | None:
    """主人手动点的：不看闲置时间，别的照查。成功是 None，否则是没睡的原因。"""
    return _blocked() or _sleep(0)


def renew_now() -> str | None:
    """主人手动点的「换一台」：和休眠一样，有任务在跑、有消息没送到就不换。"""
    why = _blocked()
    return why.replace("再休眠", "再换") if why else platform_client.renew()


def sleep_if_idle() -> None:
    """协调器每轮来问：里层都睡了、也闲够了，就请平台层停。"""
    limit = idle_minutes() * 60
    now = platform_client.status()
    if now["state"] != "awake" or now["idle_s"] < limit or now["active_connections"]:
        return
    with db.connect() as c:
        if c.execute("select 1 from cell_activity where state='running' limit 1").fetchone():
            return
    why = _blocked() or _sleep(limit)
    if why:
        _log.warning("整台 VM 闲够了但没有睡：%s", why)
    else:
        _log.warning("整台 VM 闲置超过 %g 分钟，已休眠", idle_minutes())


def seconds_to_check() -> float | None:
    """协调器最晚多久后要再看一眼整台该不该睡。不归平台层管时没有这件事。"""
    if not platform_client.guards(edge_client.url()):
        return None
    now, limit = platform_client.status(), idle_minutes() * 60
    return max(RECHECK_S, limit - now["idle_s"] + 1) if now["state"] == "awake" else limit


def wake_for_outbox() -> None:
    """有没送到的消息就叫醒整台，让 sentinel 接着投。"""
    if state() == "awake":
        return
    with db.connect() as c:
        waiting = undelivered(c)
    if waiting:
        platform_client.ensure_awake()


def view() -> dict | None:
    """给面板看的整台那一行；不归平台层管时没有这一行。"""
    if not platform_client.guards(edge_client.url()):
        return None
    now = platform_client.status()
    return {"state": now["state"], "idle_sleep_minutes": idle_minutes(), "idle_s": now.get("idle_s"),
            "error": now.get("error"), "last_wake": now.get("last_wake"), "machine": now.get("machine")}


def cell_state(cell_record: str | None, machine: str) -> str:
    """纯函数：整台没醒着时，里面的沙箱该显示什么。登记是醒着的会跟着整台一起醒、一起睡。"""
    if machine in ("waking", "going_to_sleep") and cell_record == "running":
        return machine
    return "unknown" if machine == "unknown" else cells.ASLEEP
