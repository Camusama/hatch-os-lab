"""当前这次 run 的上下文（线程、派单登记、轮次）和统一事件日志的写入口。"""
import contextvars
import logging
import uuid

from agent.nodes import loop_settings

_log = logging.getLogger(__name__)


def _configurable() -> dict:
    try:
        from langgraph.config import get_config
        return get_config().get("configurable") or {}
    except Exception:
        return {}


def thread_id() -> str:
    return _configurable().get("thread_id", "")


def sub_id() -> str:
    """本次 run 对应的登记行 id；不是被派出的 run 则为空。"""
    return _configurable().get("subconversation_id", "")


# 眼下这次工具调用凭哪条批文放行的（grants.py）。闸门写，执行层和 edge_client 读
_approval: contextvars.ContextVar[int | None] = contextvars.ContextVar("approval_id", default=None)


def approval_id() -> int | None:
    return _approval.get()


def use_approval(grant_id: int | None) -> None:
    _approval.set(grant_id)


def ask_key(sha: str) -> str:
    """这次询问的编号：同一次工具调用从头重跑时不变，再调一次就不同。"""
    conf = _configurable()
    where = conf.get("checkpoint_ns") or uuid.uuid4().hex
    return f"{conf.get('thread_id', '')}|{where}|{sha}"


def turn_ref() -> tuple[str, int]:
    """(本轮 run 的 id, 连续派单的轮数)：同一轮派出的算一批，一起唤醒主对话。
    轮数写在那一次 run 的 metadata 里：写进 configurable 会被平台存进对话，用户的新请求也跟着算，派满三轮就再也派不出去。"""
    try:
        from langgraph.config import get_config
        cfg = get_config()
        conf = cfg.get("configurable") or {}
        return (str(conf.get("run_id") or cfg.get("run_id") or uuid.uuid4()),
                int((cfg.get("metadata") or {}).get("dispatch_round") or 0))
    except Exception:
        return str(uuid.uuid4()), 0


EVENTS_ON = loop_settings.agent_loop() == "omb"


def record_event_to(tid, kind, /, **payload) -> None:
    """往指定线程写一条事件（仅 omb loop）；任何失败都不影响一轮。"""
    if not EVENTS_ON:
        return
    try:
        from agent.common import loop_events
        loop_events.emit(kind, tid, **payload)
    except Exception as exc:
        _log.debug("事件 %s 没记下：%s", kind, exc)


def record_event(kind, /, **payload) -> None:
    """同上，写到当前线程，并带上引擎名。"""
    if EVENTS_ON:
        from agent.nodes import engines
        record_event_to(thread_id(), kind, engine=engines.ACTIVE, **payload)


def record_touch(target: str, op: str, detail: str) -> None:
    """记一笔真的发生过的动作（target: vm | host | cloud | fs），给界面「架构状态」显示。
    只在动作成功之后调；被拦下、没跑成、没读到的都不记。
    带上任务编号：常驻队友的线程是几条对话共用的，光看线程分不出是替谁跑的。"""
    record_event("touched", target=target, op=op, detail=detail[:300], sub_id=sub_id() or None)
