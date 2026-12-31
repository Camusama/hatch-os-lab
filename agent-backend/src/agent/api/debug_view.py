"""单条消息的 Debug 视图（只读）：把这条消息所属那一轮的真实记录拼到一起。

数据只来自已有记录，查不到的字段不返回，绝不补默认值：
  - 消息本身（线程 state）：工具入参/结果全文、模型名、停止原因、token 用量；
  - checkpoints / checkpoint_writes（PG）：消息 → run 的归属、每步检查点、审批卡与主人的决定、报错；
  - loop_events（PG）：run / 模型调用 / 工具 / 闸门的起止时间与裁决，以及 pace 切档；
  - 编排服务 runs 接口：run 的状态与参数。

「一轮」= 一条 human 消息到下一条 human 消息之前。审批中断后续跑会让一轮包含多个 run。
"""
from __future__ import annotations

import datetime as dt
import urllib.error
from typing import NamedTuple

from agent.clients import lg_client
from agent.common import db, lg_store, loop_events


class Event(NamedTuple):
    id: int
    ts: dt.datetime
    kind: str
    step: int | None
    run_id: str | None
    payload: dict


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def _ms(a, b):
    return round((b - a).total_seconds() * 1000) if a and b else None


def _state(tid: str, checkpoint_id: str | None = None) -> list[dict]:
    path = f"/threads/{tid}/state" + (f"/{checkpoint_id}" if checkpoint_id else "")
    try:
        st = lg_client.get(path, timeout=20) or {}
    except urllib.error.HTTPError as e:
        if e.code in (404, 422):      # 线程不存在 / id 不合法
            return []
        raise
    return lg_client.messages(st)


def _find_messages(c, tid: str, mid: str) -> list[dict]:
    """消息所在分支的完整消息列表：先看当前分支，不在就找写入它的那个 run 的最后一个检查点。"""
    msgs = _state(tid)
    if any(m.get("id") == mid for m in msgs):
        return msgs
    cid = lg_store.last_checkpoint_of_writer(c, tid, mid)
    return _state(tid, cid) if cid else []


def _turn(msgs: list[dict], mid: str) -> list[dict]:
    """这条消息所属的一轮；消息不在列表里返回空。"""
    i = next((n for n, m in enumerate(msgs) if m.get("id") == mid), None)
    if i is None:
        return []
    a = next((n for n in range(i, -1, -1) if msgs[n].get("type") == "human"), 0)
    b = next((n for n in range(i + 1, len(msgs)) if msgs[n].get("type") == "human"), len(msgs))
    return msgs[a:b]


def _run_ids(c, tid: str, turn: list[dict]) -> list[str]:
    """重新生成会让多个 run 共用同一条 human 消息，因此有回复时只按回复归属。"""
    made = [m["id"] for m in turn if m.get("type") != "human" and m.get("id")]
    ids = made or [m["id"] for m in turn if m.get("id")]
    return lg_store.runs_of_messages(c, tid, ids) if ids else []


def _events(c, tid: str, run_ids: list[str]) -> tuple[list[str], list[Event]]:
    """这些 run 各自从 run_started 到同线程下一个 run_started 之前的事件。
    紧跟其后、标明是续跑（resume）的 run 也算进来：它可能没产生新检查点。"""
    starts = c.execute(
        "select id, run_id, payload->>'resume' from loop_events "
        "where thread_id=%s and kind='run_started' order by id", (tid,)).fetchall()
    runs, windows, previous_is_ours = list(run_ids), [], False
    for n, (event_id, run_id, resume) in enumerate(starts):
        ours = run_id in run_ids or (previous_is_ours and resume == "true")
        previous_is_ours = ours
        if not ours:
            continue
        if run_id not in runs:
            runs.append(run_id)
        windows.append((event_id, starts[n + 1][0] if n + 1 < len(starts) else None))
    events = []
    for first_id, end_id in windows:
        events += [Event(*r) for r in c.execute(
            "select id, ts, kind, step, run_id, payload from loop_events where thread_id=%s and kind <> 'touched' "
            "and id >= %s and (%s::bigint is null or id < %s) order by id",
            (tid, first_id, end_id, end_id)).fetchall()]
    return runs, events


def _run_api(tid: str, rid: str) -> dict | None:
    try:
        r = lg_client.get(f"/threads/{tid}/runs/{rid}", timeout=5)
    except (urllib.error.URLError, OSError, ValueError):
        return None      # 编排服务已不保留这个 run
    conf = ((r.get("kwargs") or {}).get("config") or {}).get("configurable")
    if isinstance(conf, dict):   # 平台内部字段与鉴权相关字段不外露
        for k in [k for k in conf if k.startswith("__") or "auth" in k.lower()
                  or "token" in k.lower() or "key" in k.lower()]:
            conf.pop(k)
    return r


def _checkpoints(c, tid: str, runs: list[str]) -> list[dict]:
    return [_clean({"checkpoint_id": checkpoint_id, "parent_checkpoint_id": parent_id, "ts": ts,
                    "run_id": meta.get("run_id"), "step": meta.get("step"),
                    "source": meta.get("source"), "metadata": meta})
            for checkpoint_id, parent_id, ts, meta in lg_store.of_runs(c, tid, runs)]


def _pace(c, first, last) -> list[dict]:
    """开始那一刻所处的档位，加上这一轮期间的切换。"""
    if not first:
        return []
    cur = c.execute("select ts, payload from loop_events where thread_id=%s and kind='pace_switch' "
                    "and ts <= %s order by id desc limit 1", (loop_events.NO_THREAD, first)).fetchall()
    cur += c.execute("select ts, payload from loop_events where thread_id=%s and kind='pace_switch' "
                     "and ts > %s and ts <= %s order by id", (loop_events.NO_THREAD, first, last)).fetchall()
    return [{"at": t.isoformat(), **p} for t, p in cur]


class _Clock:
    """按 run_id 找一次动作（run、模型调用或工具调用）的开始与结束事件。"""

    def __init__(self, events: list[Event]):
        self.began = {e.run_id: e for e in events if e.run_id and e.kind in ("step", "tool_proposed", "run_started")}
        self.ended = {e.run_id: e for e in events if e.run_id and (
            e.kind in ("tool_executed", "run_finished")
            or (e.kind == "message" and e.payload.get("role") == "assistant"))}

    def span(self, run_id: str | None) -> tuple[Event | None, Event | None]:
        return self.began.get(run_id), self.ended.get(run_id)


def _times(start: Event | None, end: Event | None) -> dict:
    return {"started_at": start.ts.isoformat() if start else None,
            "finished_at": end.ts.isoformat() if end else None,
            "duration_ms": _ms(start and start.ts, end and end.ts)}


def _paused_runs(events: list[Event]) -> set[str]:
    """停在审批卡上的 run。平台也按正常结束记，只能看它最后一次闸门裁决是不是 ask。"""
    asking, current = {}, None
    for e in events:
        if e.kind == "run_started":
            current = e.run_id
        asking[current] = loop_events.asking_after(e.kind, e.payload, asking.get(current, False))
    return {run_id for run_id, paused in asking.items() if paused}


def _run_rows(tid: str, runs: list[str], events: list[Event], checkpoints: list[dict],
              clock: _Clock) -> tuple[list[dict], list[dict]]:
    """(每个 run 一行, run 级别的报错)。"""
    rows, errors = [], []
    paused = _paused_runs(events)
    for run_id in runs:
        start, end = clock.span(run_id)
        api = _run_api(tid, run_id)
        status = (api or {}).get("status")
        meta = next((k["metadata"] for k in checkpoints if k["run_id"] == run_id), {})
        about = start.payload if start else {}
        rows.append(_clean({
            "run_id": run_id, "status": status, **_times(start, end),
            "outcome": end.payload.get("outcome") if end else None,
            "engine": about.get("engine"), "loop": about.get("loop"), "model": about.get("model"),
            "resume": about.get("resume"), "paused_for_approval": True if run_id in paused else None,
            "replica": meta.get("langgraph_api_url"),
            "attempt": meta.get("run_attempt"), "langgraph_version": meta.get("langgraph_version"),
            "subconversation_id": meta.get("subconversation_id"), "raw": api}))
        if end and end.payload.get("error"):
            errors.append({"at": end.ts.isoformat(), "source": "run", "run_id": run_id,
                           "error": end.payload["error"]})
        elif status in ("error", "timeout"):
            errors.append({"source": "run", "run_id": run_id, "error": f"run 状态为 {status}"})
    return rows, errors


def _model_run_id(message_id: str) -> str | None:
    """LangChain 给模型回复的 id 形如 lc_run--<模型调用 run_id>[-序号]。"""
    return message_id.removeprefix("lc_run--")[:36] if message_id.startswith("lc_run--") else None


def _model_rows(turn: list[dict], clock: _Clock) -> list[dict]:
    """这一轮的每次模型调用一行。"""
    rows = []
    for m in turn:
        if m.get("type") != "ai":
            continue
        meta = m.get("response_metadata") or {}
        start, end = clock.span(_model_run_id(m.get("id") or ""))
        if not (m.get("usage_metadata") or meta or start):
            continue
        rows.append(_clean({
            "message_id": m.get("id") or "", "model": meta.get("model_name"), "finish_reason": meta.get("finish_reason"),
            "usage": m.get("usage_metadata"), "step": start.step if start else None,
            "input_messages": start.payload.get("input_messages") if start else None,
            **_times(start, end),
            "tool_calls": [t.get("name") for t in m.get("tool_calls") or []] or None}))
    return rows


def _proposals_of(call: dict, calls: list[dict], proposed: list[Event]) -> list[Event]:
    """这次工具调用对应的 tool_proposed 事件；审批后续跑会从头再调一次，所以可能不止一条。"""
    hits = [e for e in proposed if e.payload.get("tool_call_id") == call.get("id")]
    if hits:
        return hits
    # 旧记录没存调用 id：只有这一轮里同名调用唯一时才敢对上
    same_name = [e for e in proposed if e.payload.get("tool") == call.get("name")]
    only_one = len(same_name) == 1 and sum(c.get("name") == call.get("name") for c in calls) == 1
    return same_name if only_one and not same_name[0].payload.get("tool_call_id") else []


def _tool_rows(turn: list[dict], events: list[Event], clock: _Clock) -> tuple[list[dict], list[dict]]:
    """(每次工具调用一行, 工具级别的报错)。"""
    rows, errors = [], []
    results = {m.get("tool_call_id"): m for m in turn if m.get("type") == "tool"}
    calls = [call for m in turn if m.get("type") == "ai" for call in (m.get("tool_calls") or [])]
    proposed = [e for e in events if e.kind == "tool_proposed"]
    for call in calls:
        result = results.get(call.get("id"))
        hits = _proposals_of(call, calls, proposed)
        # 重调过的以真正执行完的那次为准
        start = next((e for e in reversed(hits) if e.run_id in clock.ended), hits[-1] if hits else None)
        end = clock.ended.get(start.run_id) if start else None
        rows.append(_clean({
            "tool_call_id": call.get("id"), "name": call.get("name"), "args": call.get("args"),
            "status": result.get("status") if result else None,
            "result": result.get("content") if result else None,
            "result_bytes": end.payload.get("bytes") if end else None,
            "attempts": len(hits) if len(hits) > 1 else None,
            **_times(start, end)}))
        if result and result.get("status") == "error":
            errors.append(_clean({"at": end.ts.isoformat() if end else None, "source": "tool",
                                  "tool": call.get("name"), "error": result.get("content")}))
    return rows, errors


def _total_ms(rows: list[dict]) -> int | None:
    known = [r["duration_ms"] for r in rows if "duration_ms" in r]
    return sum(known) if known else None


def _totals(runs: list[dict], model_calls: list[dict], tools: list[dict]) -> dict:
    out = {"run_ms": _total_ms(runs), "model_ms": _total_ms(model_calls), "tool_ms": _total_ms(tools)}
    usages = [x["usage"] for x in model_calls if x.get("usage")]
    if usages:
        for k in ("input_tokens", "output_tokens", "total_tokens"):
            out[k] = sum(u.get(k) or 0 for u in usages)
        out["cache_read_tokens"] = sum((u.get("input_token_details") or {}).get("cache_read") or 0 for u in usages)
    return _clean(out)


def message_debug(tid: str, mid: str) -> dict | None:
    with db.connect(autocommit=True) as c:
        turn = _turn(_find_messages(c, tid, mid), mid)
        if not turn:
            return None
        runs, events = _events(c, tid, _run_ids(c, tid, turn))
        checkpoints = _checkpoints(c, tid, runs)
        signals = lg_store.signals(c, tid, [k["checkpoint_id"] for k in checkpoints])
        times = [e.ts for e in events]
        pace = _pace(c, min(times, default=None), max(times, default=None))

    clock = _Clock(events)
    run_rows, run_errors = _run_rows(tid, runs, events, checkpoints, clock)
    model_rows = _model_rows(turn, clock)
    tool_rows, tool_errors = _tool_rows(turn, events, clock)
    node_errors = [{"source": "node", "error": s["value"]} for s in signals if s["kind"] == "error"]
    return {
        "thread_id": tid,
        "message": next(m for m in turn if m.get("id") == mid),
        "turn_messages": turn,
        "runs": run_rows,
        "llm_calls": model_rows,
        "tools": tool_rows,
        "totals": _totals(run_rows, model_rows, tool_rows),
        "gates": [{"at": e.ts.isoformat(), **e.payload} for e in events if e.kind == "tool_gated"],
        "approvals": [s for s in signals if s["kind"] != "error"],
        "errors": run_errors + tool_errors + node_errors,
        "pace": pace,
        "checkpoints": checkpoints,
        "events": [_clean({"id": e.id, "at": e.ts.isoformat(), "kind": e.kind, "step": e.step,
                           "run_id": e.run_id, "payload": e.payload}) for e in events],
    }
