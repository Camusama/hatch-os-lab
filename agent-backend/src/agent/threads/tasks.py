"""任务登记：凡是派出去的活（子对话 / peer / fork），在 agent_tasks 里都有一行。

状态只有五种：queued / working / waiting_user / done / failed，每次变化记一条事件，完成后带结果。
右侧面板读的就是这张表。子对话以 subconversations 行为准，由 mirror() 在它每次变化时映射过来；
读接口只读，不写库。工具怎么自动登记在 task_tracking.py，进度时间线在 task_progress.py。
"""
import urllib.error
import uuid

from agent.clients import lg_client
from agent.common import db
from agent.policy import card_decisions
from agent.policy import card_rules, decisions

STATUSES = ("queued", "working", "waiting_user", "done", "failed")
TERMINAL = ("done", "failed")
_COLS = ("id, kind, conversation_id, title, status, progress, result, ref_id, "
         "created_at, updated_at, finished_at")


def _task_row(r):
    return {"id": r[0], "kind": r[1], "conversation_id": r[2], "title": r[3],
            "status": r[4], "progress": r[5], "result": r[6], "ref_id": r[7],
            "created_at": r[8].isoformat(), "updated_at": r[9].isoformat(),
            "finished_at": r[10].isoformat() if r[10] else None}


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
    """改一行任务；没给的字段保持原值，状态变了才记流转。"""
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


def child_approval(child_tid) -> dict | None:
    """子对话当前挂着的第一张审批卡：{interrupt_id, value}。"""
    its, _questions = decisions.split_cards(
        lg_client.pending_interrupts(lg_client.get(f"/threads/{child_tid}/state", timeout=5)))
    if not its:
        return None
    return {"interrupt_id": its[0].get("id") or its[0].get("interrupt_id"),
            "value": its[0].get("value")}


def decide_task(task_id: str, interrupt_id: str, decision: str, scope: str = "once") -> tuple[dict, int]:
    """主人在任务面板里批准 / 拒绝一张子对话的审批卡，子对话从原处继续。
    interrupt_id 必须是当前这张卡：界面上看到的和实际批的不是同一张就拒绝。
    同时来两次的，由 card_decisions 只放一次过去。"""
    if decision not in ("approve", "reject"):
        return {"error": "decision 只能是 approve 或 reject"}, 400
    with db.connect(autocommit=True) as c:
        row = c.execute("select child_thread_id from subconversations "
                        "where id=%s and status='running'", (task_id,)).fetchone()
    if not row or not row[0]:
        return {"error": "任务不存在或已结束"}, 404
    card = child_approval(row[0])
    if not card or card["interrupt_id"] != interrupt_id:
        return _not_accepted(row[0], interrupt_id, "这张审批卡已经处理过或换了内容，请看最新的")
    why = card_rules.refusal(card["value"], {"decision": decision, "scope": scope})
    if why:
        return {"error": why[1], "code": why[0]}, 409
    try:
        lg_client.request("POST", f"/threads/{row[0]}/runs", {
            "assistant_id": lg_client.ASSISTANT, "multitask_strategy": "reject",
            "config": {"configurable": {"subconversation_id": task_id}},
            "command": {"resume": {interrupt_id: {"decision": decision, "scope": scope, "hash": (card["value"] or {}).get("hash")}}}})
    except urllib.error.HTTPError as exc:
        if exc.code != 409:
            raise
        return _not_accepted(row[0], interrupt_id, "任务还没停稳，这次没有执行，请再点一次")
    return {"ok": True}, 200


def _not_accepted(child_tid: str, interrupt_id: str, otherwise: str) -> tuple[dict, int]:
    """这次点击没有生效：是因为已经决定过，就照实说；不是就给 otherwise。"""
    decided = card_decisions.previous(child_tid, interrupt_id)
    if decided:
        return {"error": str(decided), "code": "already_decided", "decision": decided.decision}, 409
    return {"error": otherwise}, 409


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


def find_task(c, task_id: str) -> dict | None:
    row = c.execute(f"select {_COLS} from agent_tasks where id=%s", (task_id,)).fetchone()
    return _task_row(row) if row else None


def list_tasks(conversation: str = "", limit: int = 100) -> list[dict]:
    with db.connect(autocommit=True) as c:
        if conversation:
            rows = c.execute(f"select {_COLS} from agent_tasks where "
                             "conversation_id=%s order by created_at desc limit %s",
                             (conversation, limit)).fetchall()
        else:
            rows = c.execute(f"select {_COLS} from agent_tasks "
                             "where conversation_id in (select thread_id from conversations) "
                             "order by created_at desc limit %s", (limit,)).fetchall()
    return [_task_row(r) for r in rows]


def task_events(task_id: str) -> list[dict]:
    with db.connect(autocommit=True) as c:
        rows = c.execute("select status, note, at from agent_task_events "
                         "where task_id=%s order by id", (task_id,)).fetchall()
    return [{"status": status, "note": note, "at": at.isoformat()} for status, note, at in rows]
