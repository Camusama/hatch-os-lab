"""一个任务的真实进度（任务卡展开后的时间线）。只读，数据全部来自已有记录。

子对话读它那条线程上的 loop_events（run / step / tool 事件），其余任务读 agent_task_events。
没有记录的字段返回 null，由前端如实显示「暂无」。
"""
import ast
import datetime as dt
import logging
from typing import NamedTuple

from agent.common import db, loop_events
from agent.threads import tasks

_log = logging.getLogger(__name__)
# 子对话落终态之后，它那条线程上的收尾事件还会晚到一会儿
LATE_EVENTS_S = 30


class Event(NamedTuple):
    ts: dt.datetime
    kind: str
    step: int | None
    run_id: str | None
    payload: dict


def step_label(kind: str, p: dict) -> str:
    if kind == "run_started":
        return "开始处理：" + (p.get("input") or "")[:60]
    if kind == "step":
        return f"调用模型（上下文 {p.get('input_messages', '?')} 条消息）"
    if kind == "message":
        calls = p.get("tool_calls") or []
        if p.get("role") == "assistant":
            return ("模型决定调用：" + "、".join(calls)) if calls else "模型给出回复"
        return "收到消息"
    if kind == "tool_proposed":
        return f"执行工具 {p.get('tool')}：{(p.get('input') or '')[:80]}"
    if kind == "tool_gated":
        return f"闸门裁决 {p.get('action')}：{p.get('verdict')}"
    if kind == "tool_executed":
        return "工具返回" + ("" if p.get("ok", True) else "（失败）")
    if kind == "interrupted":
        return "等待审批"
    if kind == "question_asked":
        return "向主对话提问：" + (p.get("question") or "")
    if kind == "question_answered":
        return "主对话答复：" + (p.get("text") or "")
    if kind == "amended":
        return "主对话补充了要求：" + (p.get("text") or "")
    if kind == "resumed":
        return "审批已处理，继续"
    if kind == "compaction":
        return "折叠历史"
    if kind == "dispatch_required":
        return "主对话动手次数用完，要求派单"
    if kind == "step_limit":
        return "临近/触达步数上限"
    if kind == "run_finished":
        return {"succeeded": "已完成", "failed": "失败", "interrupted": "等审批中断", "cancelled": "已叫停",
                "step_limit": "触达步数上限"}.get(p.get("outcome"), "已结束")
    return kind


def full_command(p: dict) -> str | None:
    """sandbox_exec 的完整命令。入参是字典的文本；旧记录截断过、解析不了，返回 None。"""
    if p.get("tool") != "sandbox_exec":
        return None
    try:
        return ast.literal_eval(p.get("input") or "")["command"]
    except (ValueError, SyntaxError, KeyError, TypeError):
        return None


def _child_window(c, task: dict, started: dt.datetime) -> tuple[str | None, dt.datetime]:
    """(子对话的线程, 从什么时候数起)。还没轮到就没有线程：线程上现在跑的是同一队友的上一个任务。"""
    if task["kind"] != "subconversation" or task["status"] == "queued":
        return None, started
    row = c.execute("select child_thread_id from subconversations where id=%s", (task["id"],)).fetchone()
    thread = (row[0] if row else None) or task["ref_id"]
    if not thread:
        return None, started
    # 队友线程多个任务共用：从上一个任务结束处数起
    previous_end = c.execute(
        "select max(p.finished_at) from subconversations p join subconversations me "
        "on me.child_thread_id=p.child_thread_id and p.created_at < me.created_at "
        "where me.id=%s", (task["id"],)).fetchone()[0]
    begin = started - dt.timedelta(seconds=1)   # 登记与线程事件由不同的钟记，留一秒余量
    return thread, max(begin, previous_end) if previous_end else begin


def _child_events(c, thread: str, begin: dt.datetime, until: dt.datetime) -> list[Event]:
    return [Event(*r) for r in c.execute(
        "select ts, kind, step, run_id, payload from loop_events "
        "where thread_id=%s and kind <> 'touched' and ts >= %s and ts <= %s order by id",
        (thread, begin, until)).fetchall()]


def before_next_task(events: list[Event], finished: dt.datetime | None) -> list[Event]:
    """纯函数：线程被续单或队友的下一个任务接着用时，结束之后新起的那一轮是别的任务的，不算进来。"""
    end = next((i for i, e in enumerate(events)
                if finished and e.kind == "run_started" and e.ts > finished), len(events))
    return events[:end]


def _own_step(event: Event, base: int | None) -> tuple[int | None, int | None]:
    """常驻队友的线程步数是历次累计的，换算成本次任务的第几步。返回 (步数, 起点)。"""
    if event.step is None:
        return None, base
    base = event.step - 1 if base is None else base
    return event.step - base, base


def summarize_events(events: list[Event]) -> dict:
    """纯函数：线程事件 → {round, step, step_limit, steps}。"""
    out = {"round": 0, "step": None, "step_limit": None, "steps": []}
    tool_of_run, asking, to_parent, base = {}, False, False, None
    for e in events:
        step, base = _own_step(e, base)
        label = step_label(e.kind, e.payload)
        asking = loop_events.asking_after(e.kind, e.payload, asking)
        to_parent = asking and (to_parent or e.kind == "question_asked")
        if to_parent and e.kind in ("interrupted", "run_finished"):
            label = "停下等主对话答复"
        elif e.kind == "run_finished" and asking:
            label = "停下等你审批"   # 挂在审批卡上的 run 也以 succeeded 收尾
        elif e.kind == "tool_executed" and tool_of_run.get(e.run_id):
            label = f"工具 {tool_of_run[e.run_id]} 返回" + ("" if e.payload.get("ok", True) else "（失败）")
        elif e.kind == "step":
            out["round"] += 1
            out["step"] = step
            out["step_limit"] = e.payload.get("limit") or out["step_limit"]
        elif e.kind == "tool_proposed":
            tool_of_run[e.run_id] = e.payload.get("tool")
            if step is not None:
                out["step"] = max(out["step"] or 0, step)
        out["steps"].append({"at": e.ts.isoformat(), "kind": e.kind, "step": step, "label": label,
                             "command": full_command(e.payload) if e.kind == "tool_proposed" else None})
    return out


def _status_steps(c, task_id: str) -> list[dict]:
    return [{"at": at.isoformat(), "kind": "status", "step": None, "label": note or status}
            for status, note, at in c.execute(
                "select status, note, at from agent_task_events where task_id=%s order by id", (task_id,)).fetchall()]


def _pending_card(thread: str) -> dict | None:
    try:
        return tasks.child_approval(thread)
    except Exception as exc:
        _log.info("审批卡暂时读不到：%s", exc)
        return None


def task_progress(task_id: str) -> dict | None:
    with db.connect(autocommit=True) as c:
        task = tasks.find_task(c, task_id)
        if not task:
            return None
        status, now = task["status"], dt.datetime.now(dt.timezone.utc)
        started = dt.datetime.fromisoformat(task["created_at"])
        finished = dt.datetime.fromisoformat(task["finished_at"]) if task["finished_at"] else None
        out = {"task_id": task_id, "status": status, "kind": task["kind"],
               "started_at": task["created_at"], "finished_at": task["finished_at"],
               "now": now.isoformat(), "round": 0, "step": None, "step_limit": None,
               "current": None, "steps": [], "source": "task_events", "approval": None}
        thread, begin = _child_window(c, task, started)
        if thread and status == "waiting_user":
            out["approval"] = _pending_card(thread)
        events = []
        if thread:
            until = finished + dt.timedelta(seconds=LATE_EVENTS_S) if finished else now
            events = before_next_task(_child_events(c, thread, begin, until), finished)
        if events:
            out |= summarize_events(events) | {"source": "loop_events"}
        else:
            out["steps"] = _status_steps(c, task_id)
    if status in tasks.TERMINAL:
        out["current"] = "已结束：" + ("完成" if status == "done" else "失败")
    else:
        latest = out["steps"][-1]["label"] if out["steps"] else None
        out["current"] = latest if events else task["progress"] or latest
    return out
