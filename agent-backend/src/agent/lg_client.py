"""编排服务自己的 HTTP 客户端（/threads、/runs）。带内部令牌，见 auth.py。

库层以上谁都可以用；本模块不 import 任何业务模块，所以不会成环。
"""
import json
import logging
import os
import urllib.request

_log = logging.getLogger(__name__)
ASSISTANT = "agent"                    # langgraph.json 里登记的图名，建线程和起 run 都用它
ACTIVE_RUN = ("pending", "running")    # run 还没结束的状态
BASE = os.environ.get("SUBAGENT_BASE_URL", "http://localhost:2024").rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None   # 令牌只给编排服务，不跟着跳去别处


_opener = urllib.request.build_opener(_NoRedirect)


def request(method: str, path: str, obj=None, timeout: float = 30):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=None if obj is None else json.dumps(obj).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Internal {os.environ.get('INTERNAL_API_TOKEN', '').strip()}"})
    with _opener.open(req, timeout=timeout) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def get(path: str, timeout: float = 30):
    return request("GET", path, timeout=timeout)


def post(path: str, obj, timeout: float = 600):
    return request("POST", path, obj, timeout)


def ensure_thread(tid: str, metadata: dict, timeout: float = 30) -> None:
    """副本的 thread 登记会丢（状态在 PG 的 checkpoint 里）：按原 id 补登记，幂等。"""
    post("/threads", {"thread_id": tid, "if_exists": "do_nothing",
                      "metadata": {"graph_id": ASSISTANT, **metadata}}, timeout)


def create_thread(metadata: dict, timeout: float = 600) -> str:
    return post("/threads", {"metadata": {"graph_id": ASSISTANT, **metadata}}, timeout)["thread_id"]


def active_runs(tid: str) -> list[str]:
    """还没结束的那几轮的编号。"""
    return [r["run_id"] for r in get(f"/threads/{tid}/runs?limit=10") if r.get("status") in ACTIVE_RUN]


def has_active_run(tid: str) -> bool:
    return any(r.get("status") in ACTIVE_RUN for r in get(f"/threads/{tid}/runs?limit=10"))


def busy_threads() -> list[str]:
    """此刻有 run 在跑或在排的线程。"""
    return [t["thread_id"] for t in post("/threads/search", {"status": "busy", "limit": 200, "select": ["thread_id"]}, 5)]


def messages(state: dict) -> list[dict]:
    """线程状态里的消息列表；空线程没有 values。"""
    return (state.get("values") or {}).get("messages") or []


def pending_interrupts(state: dict) -> list[dict]:
    """线程状态里挂着的审批卡。平台有时放在顶层，有时放在 tasks 里，两处都看。"""
    out = list(state.get("interrupts") or [])
    for t in state.get("tasks") or []:
        out += t.get("interrupts") or []
    return out


def interrupted(tid: str) -> bool:
    """这条线程是不是停在审批卡上；查不到按「没有」算。"""
    try:
        return bool(pending_interrupts(get(f"/threads/{tid}/state", timeout=5)))
    except Exception as exc:
        _log.debug("线程 %s 停没停在审批卡上暂时查不到：%s", tid, exc)
        return False
