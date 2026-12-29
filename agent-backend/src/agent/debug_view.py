"""单条消息的 Debug 视图（只读）：把这条消息所属那一轮的真实记录拼到一起。

数据只来自已有记录，查不到的字段不返回，绝不补默认值：
  - 消息本身（线程 state）：工具入参/结果全文、模型名、停止原因、token 用量；
  - checkpoints / checkpoint_writes（PG）：消息 → run 的归属、每步检查点、审批卡与主人的决定、报错；
  - loop_events（PG）：run / 模型调用 / 工具 / 闸门的起止时间与裁决，以及 pace 切档；
  - 编排服务 runs 接口：run 的状态与参数。

「一轮」= 一条 human 消息到下一条 human 消息之前。审批中断后续跑会让一轮包含多个 run。
"""
from __future__ import annotations

import json
import urllib.error

_SIGNAL_CHANNELS = ("__interrupt__", "__resume__", "__error__")
_NULL_TASK = "00000000-0000-0000-0000-000000000000"


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def _ms(a, b):
    return round((b - a).total_seconds() * 1000) if a and b else None


def _jsonable(v):
    return json.loads(json.dumps(v, ensure_ascii=False, default=lambda o: (
        o.model_dump() if hasattr(o, "model_dump") else getattr(o, "__dict__", None) or str(o))))


def _state(tid: str, checkpoint_id: str | None = None) -> list[dict]:
    from agent import hub
    path = f"/threads/{tid}/state" + (f"/{checkpoint_id}" if checkpoint_id else "")
    try:
        st = hub._http("GET", path, timeout=20) or {}
    except urllib.error.HTTPError as e:
        if e.code in (404, 422):      # 线程不存在 / id 不合法
            return []
        raise
    return (st.get("values") or {}).get("messages") or []


def _find_messages(c, tid: str, mid: str) -> list[dict]:
    """消息所在分支的完整消息列表：先看当前分支，不在就找写入它的那个 run 的最后一个检查点。"""
    msgs = _state(tid)
    if any(m.get("id") == mid for m in msgs):
        return msgs
    row = c.execute(
        "select k.checkpoint_id from checkpoints k where k.thread_id=%s and k.checkpoint_ns='' "
        "and k.metadata->>'run_id' in (select p.metadata->>'run_id' from checkpoint_writes w "
        "  join checkpoints p using (thread_id, checkpoint_ns, checkpoint_id) "
        "  where w.thread_id=%s and w.channel='messages' "
        "  and position(convert_to(%s,'UTF8') in w.blob) > 0) "
        "order by k.checkpoint_id desc limit 1", (tid, tid, mid)).fetchone()
    return _state(tid, row[0]) if row else []


def _turn(msgs: list[dict], mid: str) -> list[dict]:
    i = next((n for n, m in enumerate(msgs) if m.get("id") == mid), None)
    if i is None:
        return []
    a = next((n for n in range(i, -1, -1) if msgs[n].get("type") == "human"), 0)
    b = next((n for n in range(i + 1, len(msgs)) if msgs[n].get("type") == "human"), len(msgs))
    return msgs[a:b]


def _run_ids(c, tid: str, turn: list[dict]) -> list[str]:
    """产生这些消息的 run。写入挂在「上一个」检查点上，所以续跑的 run 要看它的下一个检查点。
    重新生成会让多个 run 共用同一条 human 消息，因此有回复时只按回复归属。"""
    made = [m["id"] for m in turn if m.get("type") != "human" and m.get("id")]
    ids = made or [m["id"] for m in turn if m.get("id")]
    if not ids:
        return []
    rows = c.execute(
        "with hit as (select distinct w.checkpoint_id from checkpoint_writes w "
        "  where w.thread_id=%s and w.checkpoint_ns='' and w.channel='messages' and exists "
        "  (select 1 from unnest(%s::text[]) x where position(convert_to(x,'UTF8') in w.blob) > 0)) "
        "select k.metadata->>'run_id' r, min(k.checkpoint_id) from checkpoints k "
        "where k.thread_id=%s and k.checkpoint_ns='' and k.metadata->>'run_id' is not null and ("
        "  k.checkpoint_id in (select checkpoint_id from hit) or "
        "  (k.parent_checkpoint_id in (select checkpoint_id from hit) and k.metadata->>'source'='loop')) "
        "group by 1 order by 2", (tid, ids, tid)).fetchall()
    return [r[0] for r in rows]


def _events(c, tid: str, run_ids: list[str]) -> tuple[list[str], list[tuple]]:
    """这些 run 各自从 run_started 到同线程下一个 run_started 之前的事件。
    紧跟其后、标明是续跑（resume）的 run 也算进来：它可能没产生新检查点。"""
    starts = c.execute(
        "select id, run_id, payload->>'resume' from loop_events "
        "where thread_id=%s and kind='run_started' order by id", (tid,)).fetchall()
    runs, windows, follow = list(run_ids), [], False
    for n, (eid, rid, resume) in enumerate(starts):
        mine = rid in run_ids or (follow and resume == "true")
        follow = mine
        if not mine:
            continue
        if rid not in runs:
            runs.append(rid)
        windows.append((eid, starts[n + 1][0] if n + 1 < len(starts) else None))
    rows = []
    for a, b in windows:
        rows += c.execute(
            "select id, ts, kind, step, run_id, payload from loop_events where thread_id=%s and kind <> 'touched' "
            "and id >= %s and (%s::bigint is null or id < %s) order by id", (tid, a, b, b)).fetchall()
    return runs, rows


def _run_api(tid: str, rid: str) -> dict | None:
    from agent import hub
    try:
        r = hub._http("GET", f"/threads/{tid}/runs/{rid}", timeout=5)
    except (urllib.error.URLError, OSError, ValueError):
        return None      # 编排服务已不保留这个 run
    conf = ((r.get("kwargs") or {}).get("config") or {}).get("configurable")
    if isinstance(conf, dict):   # 平台内部字段与鉴权相关字段不外露
        for k in [k for k in conf if k.startswith("__") or "auth" in k.lower()
                  or "token" in k.lower() or "key" in k.lower()]:
            conf.pop(k)
    return r


def _checkpoints(c, tid: str, runs: list[str]) -> list[dict]:
    rows = c.execute(
        "select checkpoint_id, parent_checkpoint_id, checkpoint->>'ts', metadata from checkpoints "
        "where thread_id=%s and checkpoint_ns='' and metadata->>'run_id' = any(%s) "
        "order by checkpoint_id", (tid, runs)).fetchall()
    return [_clean({"checkpoint_id": r[0], "parent_checkpoint_id": r[1], "ts": r[2],
                    "run_id": r[3].get("run_id"), "step": r[3].get("step"),
                    "source": r[3].get("source"), "metadata": r[3]}) for r in rows]


def _signals(c, tid: str, cps: list[dict]) -> list[dict]:
    """审批卡（__interrupt__）、主人的决定（__resume__）、节点报错（__error__）的原文。"""
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    serde = JsonPlusSerializer()
    by_id = {k["checkpoint_id"]: k for k in cps}
    rows = c.execute(
        "select checkpoint_id, task_id, channel, type, blob from checkpoint_writes "
        "where thread_id=%s and checkpoint_ns='' and checkpoint_id = any(%s) "
        "and channel = any(%s) order by checkpoint_id, idx",
        (tid, list(by_id), list(_SIGNAL_CHANNELS))).fetchall()
    # 同一个决定平台写两份：全局一份（空任务号）、任务一份；有任务那份就不重复列
    owned = {r[0] for r in rows if r[2] == "__resume__" and r[1] != _NULL_TASK}
    out = []
    for cid, task, ch, typ, blob in rows:
        if ch == "__resume__" and task == _NULL_TASK and cid in owned:
            continue
        try:
            val = _jsonable(serde.loads_typed((typ, bytes(blob))))
        except Exception as e:
            val = f"（无法解码：{type(e).__name__}）"
        out.append({"kind": ch.strip("_"), "checkpoint_id": cid, "task_id": task, "value": val})
    return sorted(out, key=lambda x: (x["checkpoint_id"], x["kind"] == "resume"))


def _pace(c, first, last) -> list[dict]:
    """开始那一刻所处的档位，加上这一轮期间的切换。"""
    if not first:
        return []
    cur = c.execute("select ts, payload from loop_events where thread_id='-' and kind='pace_switch' "
                    "and ts <= %s order by id desc limit 1", (first,)).fetchall()
    cur += c.execute("select ts, payload from loop_events where thread_id='-' and kind='pace_switch' "
                     "and ts > %s and ts <= %s order by id", (first, last)).fetchall()
    return [{"at": t.isoformat(), **p} for t, p in cur]


def message_debug(tid: str, mid: str) -> dict | None:
    from agent import hub
    hub.ensure_schema()
    with hub._pg() as c:
        msgs = _find_messages(c, tid, mid)
        turn = _turn(msgs, mid)
        if not turn:
            return None
        runs, ev = _events(c, tid, _run_ids(c, tid, turn))
        cps = _checkpoints(c, tid, runs)
        signals = _signals(c, tid, cps)
        first = min((r[1] for r in ev), default=None)
        last = max((r[1] for r in ev), default=None)
        pace = _pace(c, first, last)

    began = {r[4]: r for r in ev if r[2] in ("step", "tool_proposed", "run_started") and r[4]}
    ended = {r[4]: r for r in ev if r[4] and (
        r[2] in ("tool_executed", "run_finished")
        or (r[2] == "message" and r[5].get("role") == "assistant"))}

    # 停在审批卡上的 run，平台也按正常结束记；看它最后一次闸门裁决是不是 ask
    asking, cur = {}, None
    for r in ev:
        if r[2] == "run_started":
            cur = r[4]
        elif r[2] == "tool_gated":
            asking[cur] = r[5].get("verdict") == "ask"
        elif r[2] in ("step", "tool_executed"):
            asking[cur] = False

    run_out, errors = [], []
    for rid in runs:
        s, f, api = began.get(rid), ended.get(rid), _run_api(tid, rid)
        meta = next((k["metadata"] for k in cps if k["run_id"] == rid), {})
        p = s[5] if s else {}
        run_out.append(_clean({
            "run_id": rid, "status": (api or {}).get("status"),
            "started_at": s[1].isoformat() if s else None,
            "finished_at": f[1].isoformat() if f else None,
            "duration_ms": _ms(s and s[1], f and f[1]),
            "outcome": f[5].get("outcome") if f else None,
            "engine": p.get("engine"), "loop": p.get("loop"), "model": p.get("model"),
            "resume": p.get("resume"), "paused_for_approval": asking.get(rid) or None,
            "replica": meta.get("langgraph_api_url"),
            "attempt": meta.get("run_attempt"), "langgraph_version": meta.get("langgraph_version"),
            "subconversation_id": meta.get("subconversation_id"), "raw": api}))
        if f and f[5].get("error"):
            errors.append({"at": f[1].isoformat(), "source": "run", "run_id": rid, "error": f[5]["error"]})
        elif (api or {}).get("status") in ("error", "timeout"):
            errors.append({"source": "run", "run_id": rid, "error": f"run 状态为 {api['status']}"})

    llm, tools = [], []
    results = {m.get("tool_call_id"): m for m in turn if m.get("type") == "tool"}
    calls = [tc for m in turn if m.get("type") == "ai" for tc in (m.get("tool_calls") or [])]
    proposed = [r for r in ev if r[2] == "tool_proposed"]
    for m in turn:
        if m.get("type") != "ai":
            continue
        # LangChain 给模型回复的 id 形如 lc_run--<模型调用 run_id>[-序号]
        mm = m.get("id") or ""
        lid = mm.removeprefix("lc_run--")[:36] if mm.startswith("lc_run--") else None
        rm = m.get("response_metadata") or {}
        s, f = began.get(lid), ended.get(lid)
        if m.get("usage_metadata") or rm or s:
            llm.append(_clean({
                "message_id": mm, "model": rm.get("model_name"), "finish_reason": rm.get("finish_reason"),
                "usage": m.get("usage_metadata"), "step": s[3] if s else None,
                "input_messages": s[5].get("input_messages") if s else None,
                "started_at": s[1].isoformat() if s else None,
                "finished_at": f[1].isoformat() if f else None,
                "duration_ms": _ms(s and s[1], f and f[1]),
                "tool_calls": [t.get("name") for t in m.get("tool_calls") or []] or None}))
        for tc in m.get("tool_calls") or []:
            res = results.get(tc.get("id"))
            hits = [r for r in proposed if r[5].get("tool_call_id") == tc.get("id")]
            if not hits:   # 旧记录没存调用 id：只有这一轮里同名调用唯一时才敢对上
                same = [r for r in proposed if r[5].get("tool") == tc.get("name")]
                if len(same) == 1 and not same[0][5].get("tool_call_id") \
                        and sum(x.get("name") == tc.get("name") for x in calls) == 1:
                    hits = same
            # 审批后续跑会从头再调一次工具，以真正执行完的那次为准
            s = next((r for r in reversed(hits) if r[4] in ended), hits[-1] if hits else None)
            f = ended.get(s[4]) if s else None
            tools.append(_clean({
                "tool_call_id": tc.get("id"), "name": tc.get("name"), "args": tc.get("args"),
                "status": res.get("status") if res else None,
                "result": res.get("content") if res else None,
                "result_bytes": f[5].get("bytes") if f else None,
                "attempts": len(hits) if len(hits) > 1 else None,
                "started_at": s[1].isoformat() if s else None,
                "finished_at": f[1].isoformat() if f else None,
                "duration_ms": _ms(s and s[1], f and f[1])}))
            if res and res.get("status") == "error":
                errors.append(_clean({"at": f[1].isoformat() if f else None, "source": "tool",
                                      "tool": tc.get("name"), "error": res.get("content")}))
    errors += [{"source": "node", "error": s["value"]} for s in signals if s["kind"] == "error"]

    usages = [x["usage"] for x in llm if x.get("usage")]
    total = lambda k: sum(u.get(k) or 0 for u in usages)
    detail = lambda k: sum((u.get("input_token_details") or {}).get(k) or 0 for u in usages)
    msum = lambda xs: sum(x["duration_ms"] for x in xs if "duration_ms" in x) \
        if any("duration_ms" in x for x in xs) else None
    return {
        "thread_id": tid,
        "message": next(m for m in turn if m.get("id") == mid),
        "turn_messages": turn,
        "runs": run_out,
        "llm_calls": llm,
        "tools": tools,
        "totals": _clean({
            "run_ms": msum(run_out), "model_ms": msum(llm), "tool_ms": msum(tools),
            "input_tokens": total("input_tokens") if usages else None,
            "output_tokens": total("output_tokens") if usages else None,
            "total_tokens": total("total_tokens") if usages else None,
            "cache_read_tokens": detail("cache_read") if usages else None}),
        "gates": [{"at": r[1].isoformat(), **r[5]} for r in ev if r[2] == "tool_gated"],
        "approvals": [s for s in signals if s["kind"] != "error"],
        "errors": errors,
        "pace": pace,
        "checkpoints": cps,
        "events": [_clean({"id": r[0], "at": r[1].isoformat(), "kind": r[2], "step": r[3],
                           "run_id": r[4], "payload": r[5]}) for r in ev],
    }
