"""当前这次 run 的上下文（线程、派单登记、轮次）和统一事件日志的写入口。"""
import os
import uuid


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


def turn_ref() -> tuple[str, int]:
    """(本轮 run 的 id, 连续派单的轮数)：同一轮派出的算一批，一起唤醒主对话。"""
    try:
        from langgraph.config import get_config
        cfg = get_config()
        conf = cfg.get("configurable") or {}
        return (str(conf.get("run_id") or cfg.get("run_id") or uuid.uuid4()),
                int(conf.get("dispatch_chain") or 0))
    except Exception:
        return str(uuid.uuid4()), 0


# AGENT_LOOP=omb 切到按 OpenMausBot loop 语义重做的实现（agent/loop_omb.py）；
# legacy 为旧实现（create_react_agent 原样）。对照表：docs/loop-omb-mapping.md
AGENT_LOOP = os.environ.get("AGENT_LOOP", "omb").strip().lower()
EVENTS_ON = AGENT_LOOP == "omb"


def ev_to(tid, kind, **payload) -> None:
    """往指定线程写一条事件（仅 omb loop）；任何失败都吞掉，不影响一轮。"""
    if not EVENTS_ON:
        return
    try:
        from agent import loop_events
        loop_events.emit(kind, tid, **payload)
    except Exception:
        pass


def ev(kind, **payload) -> None:
    """同上，写到当前线程，并带上引擎名。"""
    if EVENTS_ON:
        from agent import engines
        ev_to(thread_id(), kind, engine=engines.ACTIVE, **payload)


def touched(target: str, op: str, detail: str) -> None:
    """记一笔真的发生过的动作（target: vm | fs），给界面「架构状态」显示。
    只在动作成功之后调；被拦下、没跑成、没读到的都不记。"""
    ev("touched", target=target, op=op, detail=detail[:300])
