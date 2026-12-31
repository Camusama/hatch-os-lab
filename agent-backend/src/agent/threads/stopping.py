"""停下一条对话正在跑的那一轮：取消，等编排服务确认，再把线程收拾到能接着聊的样子。

只取消不收拾会留下两个毛病（2026-12-29 实测）：没有结果的工具调用让消息历史不合法，后台再往
这条对话起一轮就直接报错；批过的审批卡又冒出来，对话一直被当成在等人。

正在机器里跑的命令也一起停（compute/live.py）。停不掉的：别的工具跑在线程里，已经发出的请求会照常做完；
派出去的子对话是另外的 run，不受影响。
"""
import logging
import re
import time
import urllib.error

from agent.compute import live
from agent.nodes import engines
from agent.threads import conversations
from integrations import lg_client

_log = logging.getLogger(__name__)
_RUN_ID = re.compile(r"[0-9a-f-]{36}")
CANCEL_TIMEOUT_S = 15
SETTLE_TRIES = 3   # 后面排着的一轮刚好接上时，写状态会被拒，等一下再试
STOPPED_NOTE = ("（用户点了停止，这次调用没有拿到结果。命令可能已经发出，做没做完不知道："
                "不要说已经做完，也不要自己重做，要用到就先查看。）")
COMMAND_STOPPED_NOTE = ("（用户点了停止，正在跑的命令已经停下，它起的程序也一起停了。停之前做到哪不知道："
                        "不要说已经做完，也不要自己重做，要用到就先查看。）")


def stop(tid: str, run_id: str) -> tuple[dict, int]:
    """用户点「停止」。返回 (内容, HTTP 码)；stopped=False 是这一轮已经自己结束了，没有东西可停。
    command_unsure：这一轮停了，但机器里那条命令停没停不确定。"""
    if not _RUN_ID.fullmatch(run_id):
        return {"error": "没写明要停哪一轮"}, 400
    if not conversations.exists(tid):
        return {"error": "not found"}, 404
    try:
        stopped = _cancel(tid, run_id)
    except Exception as exc:
        _log.warning("对话 %s 的 %s 没停成：%s", tid, run_id, exc)
        return {"error": "后台没有确认停下"}, 502
    if stopped and not _settle(tid):
        return {"stopped": True, "command_unsure": True}, 200
    return {"stopped": stopped}, 200


def _cancel(tid: str, run_id: str) -> bool:
    """wait=1：编排服务等这一轮真的停了才回话。回的是这一轮的结局，被取消的写着 UserInterrupt。"""
    try:
        end = lg_client.post(f"/threads/{tid}/runs/{run_id}/cancel?wait=1&action=interrupt", {},
                             timeout=CANCEL_TIMEOUT_S)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:   # 已经结束的不能再取消
            return False
        raise
    return ((end or {}).get("__error__") or {}).get("error") == "UserInterrupt"


def _settle(tid: str) -> bool:
    """停下它的命令，补上说明。收拾不成只记日志：不能因此告诉用户没停。返回机器里的命令是不是都确认停下了。"""
    stopped: set[str] = set()
    for left in reversed(range(SETTLE_TRIES)):
        try:
            state = lg_client.get(f"/threads/{tid}/state")
            calls = _calls_without_result(lg_client.messages(state))
            stopped |= live.stop_all(tid, calls)
            if close_unanswered(tid, state, STOPPED_NOTE, stopped):
                conversations.bump_rev(tid)
            return all(call["id"] in stopped for call in calls if call["name"] in live.TOOLS)
        except Exception as exc:
            _log.warning("对话 %s 停下后没收拾好，还试 %d 次：%s", tid, left, exc)
            time.sleep(1 if left else 0)
    return False


def stop_commands(tid: str, sub_id: str) -> None:
    """派出去的任务被取消：它正在跑的命令也停下。"""
    live.stop_all(tid, _calls_without_result(lg_client.messages(lg_client.get(f"/threads/{tid}/state"))), sub_id)


def close_unanswered(tid: str, state: dict, note: str, stopped=frozenset()) -> bool:
    """给没有结果的工具调用补一条说明，挂着的卡也随之作废。stopped：命令确实停下了的那几次。没有要补的返回 False。"""
    missing = _calls_without_result(lg_client.messages(state))
    if missing:
        lg_client.post(f"/threads/{tid}/state", {
            "as_node": engines.ENGINES[engines.ACTIVE].tool_node,
            "values": {"messages": [{"type": "tool", "tool_call_id": call["id"], "name": call["name"],
                                     "content": COMMAND_STOPPED_NOTE if call["id"] in stopped else note} for call in missing]}})
    return bool(missing)


def _calls_without_result(msgs: list[dict]) -> list[dict]:
    answered = {m.get("tool_call_id") for m in msgs if m.get("type") == "tool"}
    return [call for m in msgs if m.get("type") == "ai"
            for call in (m.get("tool_calls") or []) if call["id"] not in answered]
