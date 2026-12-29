"""任务登记：凡是派出去的活（子对话 / peer / fork），在 agent_tasks 里都有一行。

状态只有五种：queued / working / waiting_user / done / failed，每次变化记一条事件，完成后带结果。
右侧面板读的就是这张表。子对话以 subconversations 行为准，由 mirror() 在它每次变化时映射过来；
读接口只读，不写库。
"""
import ast
import functools
import hashlib
import uuid

from agent import db, lg_client, loop_events


STATUSES = ("queued", "working", "waiting_user", "done", "failed")
TERMINAL = ("done", "failed")


def _event(c, task_id, status, note=None):
    c.execute("insert into agent_task_events (task_id, status, note) values (%s,%s,%s)",
              (task_id, status, note))


def task_start(kind: str, title: str, conversation_id: str = "",
               ref_id: str = "", status: str = "working",
               waiting_key: str = "") -> str:
    """登记一个任务。同一审批（waiting_key）恢复重跑时续用原行，不新开。"""
    with db.connect() as c:
        if waiting_key:
            row = c.execute("select id from agent_tasks where waiting_key=%s and "
                            "status='waiting_user'", (waiting_key,)).fetchone()
            if row:
                _set(c, row[0], "working", "审批已处理，继续执行")
                return row[0]
        if not _alive(c, conversation_id):
            return ""   # 不是界面上的对话（子对话、直连线程）：没有面板可显示，不留孤儿行
        tid = f"{kind[:3]}-{uuid.uuid4().hex[:8]}"
        c.execute("insert into agent_tasks (id, kind, conversation_id, title, status, "
                  "ref_id, waiting_key) values (%s,%s,%s,%s,%s,%s,%s)",
                  (tid, kind, conversation_id or None, title[:300], status,
                   ref_id or None, waiting_key or None))
        _event(c, tid, status, "已登记")
        return tid


def _set(c, task_id, status, note=None, result=None, progress=None):
    row = c.execute("select status from agent_tasks where id=%s", (task_id,)).fetchone()
    if not row:
        return
    changed = row[0] != status
    c.execute("update agent_tasks set status=%s, updated_at=now(), "
              "progress=coalesce(%s, progress), result=coalesce(%s, result), "
              "finished_at=case when %s then now() else finished_at end "
              "where id=%s",
              (status, progress, result, status in TERMINAL, task_id))
    if changed:
        _event(c, task_id, status, note)


def task_update(task_id: str, status: str, note: str | None = None,
                result: str | None = None, progress: str | None = None):
    assert status in STATUSES
    with db.connect(autocommit=True) as c:
        _set(c, task_id, status, note, (result or "")[:4000] or None, progress)


def outcome(text: str, succeeded) -> tuple[str, str, str]:
    """工具返回了 ≠ 事办成了。返回 (状态, 流转备注, 面板上显示的结果)。
    succeeded(text) 由各工具自己给出；结构化拒绝一律不算完成。
    以前是在开头 24 个字里找「失败 / 拒绝」等字样、找不到就算完成，
    「{"denied": true…}」和「fork 被拒」都漏了过去。"""
    from agent import deny_ledger
    d = deny_ledger.parse_denied(text)
    if d:
        return "failed", "被拒绝，没有执行", deny_ledger.plain(d)
    return ("done", "完成", text) if succeeded(text) else ("failed", "失败", text)


def tracked(kind: str, title_fn, succeeded):
    """给同步工具登记任务：进入 working，返回后按 succeeded 判 done/failed，
    被 interrupt 打断 waiting_user，其它异常 failed。登记本身出错不影响工具。"""
    def deco(fn):
        @functools.wraps(fn)
        def inner(*a, **kw):
            tid = None
            try:
                try:
                    from langgraph.config import get_config
                    conv = get_config()["configurable"].get("thread_id", "")
                except Exception:
                    conv = ""
                title = title_fn(*a, **kw)
                key = hashlib.sha256(f"{conv}|{kind}|{title}".encode()).hexdigest()[:24]
                tid = task_start(kind, title, conv, waiting_key=key)
            except Exception:
                tid = None
            try:
                out = fn(*a, **kw)
            except BaseException as e:
                if tid:
                    try:
                        if type(e).__name__ == "GraphInterrupt":
                            task_update(tid, "waiting_user", "等用户审批")
                        else:
                            task_update(tid, "failed", "工具异常", result=str(e)[:500])
                    except Exception:
                        pass
                raise
            if tid:
                try:
                    text = out if isinstance(out, str) else str(out)
                    status, note, shown = outcome(text, succeeded)
                    task_update(tid, status, note, result=shown)
                except Exception:
                    pass
            return out
        return inner
    return deco


def _child_approval(child_tid) -> dict | None:
    """子对话当前挂着的第一张审批卡：{interrupt_id, value}。"""
    its = lg_client.pending_interrupts(lg_client.get(f"/threads/{child_tid}/state", timeout=5))
    if not its:
        return None
    return {"interrupt_id": its[0].get("id") or its[0].get("interrupt_id"),
            "value": its[0].get("value")}


def decide_task(task_id: str, interrupt_id: str, decision: str) -> tuple[dict, int]:
    """主人在任务面板里批准 / 拒绝一张子对话的审批卡，子对话从原处继续。
    interrupt_id 必须是当前这张卡：界面上看到的和实际批的不是同一张就拒绝。"""
    if decision not in ("approve", "reject"):
        return {"error": "decision 只能是 approve 或 reject"}, 400
    with db.connect(autocommit=True) as c:
        row = c.execute("select child_thread_id from subconversations "
                        "where id=%s and status='running'", (task_id,)).fetchone()
    if not row or not row[0]:
        return {"error": "任务不存在或已结束"}, 404
    card = _child_approval(row[0])
    if not card or card["interrupt_id"] != interrupt_id:
        return {"error": "这张审批卡已经处理过或换了内容，请看最新的"}, 409
    lg_client.request("POST", f"/threads/{row[0]}/runs", {
        "assistant_id": "agent", "multitask_strategy": "reject",
        "config": {"configurable": {"subconversation_id": task_id}},
        "command": {"resume": {interrupt_id: {"decision": decision}}}})
    return {"ok": True}, 200


def mirror(c, sub_id: str, waiting: bool = False) -> None:
    """把一行 subconversations 映射进登记表，状态变了记一条流转。
    子对话每次变化时由改它的那一方在同一个事务里调，读接口不碰。
    先锁住父对话那一行：正在被删就等它删完、发现没了就不写，不会把删掉的任务又写回来。"""
    s = c.execute(
        "select s.parent_thread_id, s.child_thread_id, s.agent_name, s.task, s.status, s.result_summary, "
        "s.progress, s.created_at, s.finished_at, s.cancel_requested, s.provenance->>'title' "
        "from subconversations s where s.id=%s", (sub_id,)).fetchone()
    if not s or not _alive(c, s[0]):
        return
    parent, child, agent, task, st, res, prog, created, fin, cancel, name = s
    new = subconversation_status(st, prog, waiting)
    note = {"done": "子对话完成", "failed": "已叫停" if st == "cancelled" or cancel else "子对话失败"}.get(new, prog)
    title = (f"[{agent}] " if agent else "") + (name or task)
    if c.execute("insert into agent_tasks (id, kind, conversation_id, title, status, created_at) "
                 "values (%s,'subconversation',%s,%s,'queued',%s) on conflict (id) do nothing returning 1",
                 (sub_id, parent, title[:300], created)).fetchone():
        c.execute("insert into agent_task_events (task_id, status, note, at) "
                  "values (%s,'queued','已登记',%s)", (sub_id, created))
    old = c.execute("select status from agent_tasks where id=%s for update", (sub_id,)).fetchone()[0]
    c.execute("update agent_tasks set status=%s, progress=%s, result=%s, finished_at=%s, "
              "ref_id=coalesce(%s, ref_id), updated_at=case when %s then now() else updated_at end where id=%s",
              (new, prog, res, fin if new in TERMINAL else None, child, old != new, sub_id))
    if old != new:
        _event(c, sub_id, new, note)


def subconversation_status(status: str, progress: str | None, waiting: bool) -> str:
    """纯函数：子对话的登记状态 → 面板上的五种状态之一。"""
    if status == "done":
        return "done"
    if status != "running":   # failed / cancelled / stalled
        return "failed"
    if progress is None or progress.startswith("排队中"):
        return "queued"
    return "waiting_user" if waiting else "working"


def _alive(c, conversation_id: str) -> bool:
    """对话还在就锁住它（共享锁）直到事务结束，删除要等这边写完。"""
    return bool(c.execute("select 1 from conversations where thread_id=%s for share",
                          (conversation_id,)).fetchone())


def _step_label(kind: str, p: dict) -> str:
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
    if kind == "resumed":
        return "审批已处理，继续"
    if kind == "compaction":
        return "折叠历史"
    if kind == "dispatch_required":
        return "主对话动手次数用完，要求派单"
    if kind == "step_limit":
        return "临近/触达步数上限"
    if kind == "run_finished":
        return {"succeeded": "已完成", "failed": "失败", "interrupted": "等审批中断",
                "step_limit": "触达步数上限"}.get(p.get("outcome"), "已结束")
    return kind


def _full_command(p: dict) -> str | None:
    """sandbox_exec 的完整命令。入参是字典的文本；旧记录截断过、解析不了，返回 None。"""
    if p.get("tool") != "sandbox_exec":
        return None
    try:
        return ast.literal_eval(p.get("input") or "")["command"]
    except (ValueError, SyntaxError, KeyError, TypeError):
        return None


def task_progress(task_id: str) -> dict | None:
    """进度来自后端真实记录：子对话读它线程上的 loop_events（run/step/tool 事件），
    其余任务读 agent_task_events。没有记录的字段返回 null，由前端如实显示「暂无」。"""
    import datetime as _dt
    with db.connect(autocommit=True) as c:
        t = c.execute(f"select {_TASK_COLS} from agent_tasks where id=%s", (task_id,)).fetchone()
        if not t:
            return None
        task = _task_row(t)
        started = begin = t[8]
        finished = t[10]
        now = _dt.datetime.now(_dt.timezone.utc)
        out = {"task_id": task_id, "status": task["status"], "kind": task["kind"],
               "started_at": started.isoformat(),
               "finished_at": finished.isoformat() if finished else None,
               "now": now.isoformat(), "round": 0, "step": None, "step_limit": None,
               "current": None, "steps": [], "source": "task_events", "approval": None}
        child = None
        if task["kind"] == "subconversation":
            r = c.execute("select child_thread_id from subconversations where id=%s",
                          (task_id,)).fetchone()
            child = (r[0] if r else None) or task["ref_id"]
            if task["status"] == "queued":
                child = None   # 还没轮到：线程上现在跑的是同一队友的上一个任务
            elif child:        # 队友线程多个任务共用：从上一个任务结束处数起
                r = c.execute(
                    "select max(p.finished_at) from subconversations p join subconversations me "
                    "on me.child_thread_id=p.child_thread_id and p.created_at < me.created_at "
                    "where me.id=%s", (task_id,)).fetchone()
                begin = max(started, r[0]) if r and r[0] else started
        if child and task["status"] == "waiting_user":
            try:
                out["approval"] = _child_approval(child)
            except Exception:
                pass
        if child:
            until = (finished + _dt.timedelta(seconds=30)) if finished else now
            rows = c.execute(
                "select id, ts, kind, step, run_id, payload from loop_events "
                "where thread_id=%s and kind <> 'touched' and ts >= %s and ts <= %s order by id",
                (child, begin - _dt.timedelta(seconds=1 if begin == started else 0), until)).fetchall()
            if rows:
                out["source"] = "loop_events"
                tool_name = {}
                steps = []
                asking = False
                base = None   # 常驻队友的线程步数是历次累计的，只数本次任务用掉的
                for (_i, ts, kind, st, run_id, p) in rows:
                    if st is not None:
                        base = st - 1 if base is None else base
                        st = st - base
                    if kind == "tool_proposed":
                        tool_name[run_id] = p.get("tool")
                    label = _step_label(kind, p)
                    asking = loop_events.asking_after(kind, p, asking)
                    if kind == "run_finished" and asking:
                        label = "停下等你审批"   # 挂在审批卡上的 run 也以 succeeded 收尾
                    if kind == "tool_executed" and tool_name.get(run_id):
                        label = f"工具 {tool_name[run_id]} 返回" + ("" if p.get("ok", True) else "（失败）")
                    if kind == "step":
                        out["round"] += 1
                        out["step"] = st
                        if p.get("limit"):
                            out["step_limit"] = p["limit"]
                    elif kind == "tool_proposed" and st is not None:
                        out["step"] = max(out["step"] or 0, st)
                    steps.append({"at": ts.isoformat(), "kind": kind, "step": st, "label": label,
                                  "command": _full_command(p) if kind == "tool_proposed" else None})
                out["steps"] = steps
                out["current"] = steps[-1]["label"]
                if task["status"] in TERMINAL:
                    out["current"] = "已结束：" + ("完成" if task["status"] == "done" else "失败")
        if out["source"] == "task_events":
            ev = c.execute("select status, note, at from agent_task_events where task_id=%s order by id",
                           (task_id,)).fetchall()
            out["steps"] = [{"at": e[2].isoformat(), "kind": "status", "step": None,
                             "label": (e[1] or e[0])} for e in ev]
            if task["status"] not in TERMINAL:
                out["current"] = task["progress"] or (out["steps"][-1]["label"] if out["steps"] else None)
            else:
                out["current"] = "已结束：" + ("完成" if task["status"] == "done" else "失败")
    return out


_TASK_COLS = ("id, kind, conversation_id, title, status, progress, result, ref_id, "
              "created_at, updated_at, finished_at")


def _task_row(r):
    return {"id": r[0], "kind": r[1], "conversation_id": r[2], "title": r[3],
            "status": r[4], "progress": r[5], "result": r[6], "ref_id": r[7],
            "created_at": r[8].isoformat(), "updated_at": r[9].isoformat(),
            "finished_at": r[10].isoformat() if r[10] else None}


def list_tasks(conversation: str = "", limit: int = 100) -> list[dict]:
    with db.connect(autocommit=True) as c:
        if conversation:
            rows = c.execute(f"select {_TASK_COLS} from agent_tasks where "
                             "conversation_id=%s order by created_at desc limit %s",
                             (conversation, limit)).fetchall()
        else:
            rows = c.execute(f"select {_TASK_COLS} from agent_tasks "
                             "where conversation_id in (select thread_id from conversations) "
                             "order by created_at desc limit %s", (limit,)).fetchall()
    return [_task_row(r) for r in rows]


def task_events(task_id: str) -> list[dict]:
    with db.connect(autocommit=True) as c:
        rows = c.execute("select status, note, at from agent_task_events "
                         "where task_id=%s order by id", (task_id,)).fetchall()
    return [{"status": r[0], "note": r[1], "at": r[2].isoformat()} for r in rows]
