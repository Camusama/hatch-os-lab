"""正在跑的命令：用户点停止时把它停下。

命令的编号由「哪条对话、哪次工具调用」算出来，不用另外记账：停的人照样算一遍就找得到。
"""
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor

from agent.common import runctx
from agent.compute import computes, vmops

_log = logging.getLogger(__name__)
TOOLS = ("sandbox_exec", "run_skill")   # 会在机器里跑命令的工具


def run_id(tid: str, call_id: str) -> str:
    return hashlib.sha256(f"{tid}|{call_id}".encode()).hexdigest()[:32]


def of_this_call(call_id: str) -> dict:
    """vmops.execute / run_skill 的 run_id。不是从对话里调的（脚本、测试），就没有编号。"""
    if not call_id or not runctx.thread_id():
        return {}
    return {"run_id": run_id(runctx.thread_id(), call_id)}


def stop_all(tid: str, calls: list[dict], sub_id: str = "") -> set[str]:
    """停掉这条对话里还没有结果的那几次调用正在跑的命令（派出去的任务带上它的 sub_id），返回确实停下了的调用编号。"""
    running = [c for c in calls if c.get("name") in TOOLS]
    if not running:
        return set()
    with ThreadPoolExecutor(len(running)) as pool:
        stopped = list(pool.map(lambda c: _stop(tid, sub_id, c), running))
    return {c["id"] for c, ok in zip(running, stopped, strict=True) if ok}


def _stop(tid: str, sub_id: str, call: dict) -> bool:
    try:
        where = computes.where(tid, sub_id, (call.get("args") or {}).get("env") or "main")
        r = vmops.stop_command(where, run_id(tid, call["id"]))
    except Exception as exc:
        r = {"error": str(exc)}
    if "error" in r:
        _log.warning("对话 %s 的命令没停成：%s", tid, r["error"])
    return bool(r.get("stopped"))
