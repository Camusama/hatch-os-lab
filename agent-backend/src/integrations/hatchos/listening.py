"""HatchOS 的沙箱怎么跑一条命令：先发出去，再一趟一趟接着听，直到它结束。这套对话和沙箱装在哪无关。

只有说得准「这条没跑」时才再送一遍：门没开，或审批那一关还没起好（整套刚开机时）。说不准的只去听，听不到就说断了，不重跑。"""
import logging
import time
from collections.abc import Callable

from integrations.provider import new_run_id

_log = logging.getLogger(__name__)
_LISTEN_S = 10    # 没有新输出时，一趟最多等多久
_REJOIN_S = 30    # 一直送不进去、或命令到时限之后还连不上，最多再试这么久
NOT_RUN = ("(fail-closed)", "Connection refused")
UNREACHED = 502   # 没连上，或没说清楚：命令可能还在跑，值得再来听


def run(ask: Callable[[str, dict, int], dict], up: Callable[[], bool], path: str, body: dict, run_id: str = "", tell=None) -> dict:
    """ask(入口, 内容, 秒) → 沙箱的回答，没连上就是 {error, status: 502}；up() 沙箱还开着没有。
    path 是 /sandbox/exec 或 /sandbox/skills/run，body 里要有 timeout。"""
    body = {**body, "run_id": run_id or new_run_id(), "wait_s": 1}
    began, sent, at, r = time.monotonic(), False, 0, ask(path, body, body["timeout"])
    while True:
        sent = sent or not any(said in r.get("error", "") for said in NOT_RUN)
        if r.get("more") and tell:
            tell(r["more"])
        at = r.get("at", at)
        if not r.get("running") and ("running" in r or "error" not in r):
            return {k: v for k, v in r.items() if k not in ("running", "more", "at")}
        if "error" in r:
            if not up() or "no such run" in r["error"]:   # 编号没了：沙箱重新起过
                return {"error": "沙箱在命令跑到一半时断了", "lost": True}
            if r.get("status", UNREACHED) != UNREACHED or time.monotonic() - began > _REJOIN_S + (body["timeout"] if sent else 0):   # 明确说了不行，或一直连不上
                return r
            _log.warning("和沙箱的连接断了，接着听：%s", r["error"][:200])
            time.sleep(1)
        r = (ask("/sandbox/output", {"run_id": body["run_id"], "at": at, "timeout": _LISTEN_S}, _LISTEN_S) if sent else
             ask(path, body, body["timeout"]))
