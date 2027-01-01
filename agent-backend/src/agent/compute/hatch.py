"""同伴助手、代登录用哪一套 HatchOS：跟着这条对话走。

选了 HatchOS（Sprites）就用那台机器里的；其余各端都没有这几样，用这台 Mac 上 HatchOS VM 里的。
两边各有各的同伴信箱、保险柜，互不相通。"""
import logging
from concurrent.futures import ThreadPoolExecutor

from agent.common import db
from agent.compute import cells, computes, providers
from agent.policy import handover
from integrations.hatchos import edge_client, loginagent_client

_log = logging.getLogger(__name__)
UNKNOWN = "后台暂时查不到这条对话该用哪一套，为安全起见，本次操作没有执行。可以稍后再试。"


def outside() -> str | None:
    """整套装在别处的那一端的名字；这条对话没选它是 None。查不到就抛。"""
    end = computes.current()
    return end if end in providers.CLOUD and providers.cloud(end).whole_hatchos else None


def ready(*peers: str) -> str | None:
    """动手之前先过这里：叫醒要用的。返回 None 是好了，返回字符串是给模型的原因。"""
    try:
        end = outside()
        if end:
            return cells.wake_cloud(end) or _cut_off(peers)
    except Exception as exc:
        _log.warning("没法确认用哪一套 HatchOS，不执行：%s", exc)
        return UNKNOWN
    return next((why for why in (cells.ensure_awake(f"peer-{name}") for name in peers) if why), None)


def _cut_off(peers: tuple) -> str | None:
    """主人在设置里断开、隔离的同伴，在那台机器上也不许用。Mac 这边由保险柜自己拦。"""
    with db.connect() as c:
        row = c.execute("select peer from connections where peer = any(%s) and status <> 'active'", (list(peers),)).fetchone()
    return f"和 {row[0]} 的连接现在没有生效，本次操作没有执行。" if row else None


def ask(path: str, body: dict, timeout: float = 15) -> dict:
    """问入口 edge 一件事。没成是带 error 的字典。"""
    try:
        end = outside()
        if not end:
            return edge_client.request(path, body, main_agent=True, timeout=timeout)
        handover.write()
        return providers.cloud(end).ask_edge(path, body, int(timeout))
    except Exception as exc:
        _log.warning("请 HatchOS 办 %s 没办成：%s", path, exc)
        return {"error": str(exc)[:200]}


def look(end: str, *paths: str) -> list[dict]:
    """给设置页：到 end 那台里看几样东西，会叫醒它。没有这一套抛 LookupError，没看成抛 RuntimeError。"""
    if end not in providers.CLOUD or not providers.cloud(end).whole_hatchos:
        raise LookupError("那一端没有装整套 HatchOS")
    asleep = cells.wake_cloud(end)
    if asleep:
        raise RuntimeError(asleep)
    with ThreadPoolExecutor(max_workers=len(paths)) as pool:
        said = list(pool.map(lambda path: providers.cloud(end).ask_edge(path, None), paths))
    failed = next((r["error"] for r in said if "error" in r), None)
    if failed:
        raise RuntimeError(failed)
    return said


def fill_login(site: str) -> dict:
    """让登录代理给这个站点填登录表单。拿不到密码，只知道填没填好。"""
    end = outside()
    return providers.cloud(end).fill_login(site) if end else loginagent_client.fill(site)


def used(peer: str) -> None:
    """刚用过这位同伴：Mac 这边晚点再让它睡。那台机器整台一起睡，不用记。"""
    if not outside():
        cells.touch(f"peer-{peer}")
