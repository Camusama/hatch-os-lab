"""子对话有了结局之后，按派的时候选的回报方式（dispatch.REPLIES）送回：
  resume  把结果卡写回派它的对话，同一轮派出的都齐了就唤醒主对话合成答复
  poll    只在信箱里放一封未读汇报，主对话下次开口时看到（mailbox.material）
  none    什么都不送，结果只在登记表和家目录存档里
"""
import logging
import threading
import time
import urllib.error
import uuid

from agent.clients import lg_client
from agent.common import db, runctx
from agent.subagents import dispatch, mailbox
from agent.threads import conversations

_log = logging.getLogger(__name__)

PARENT_WAIT_S = 3600        # 等父对话空下来最多等这么久
REPORT_TRIES = 5            # 父对话正在跑别的 run 时写状态会被拒，重试几次
CARD_MAX_CHARS = 1500       # 结果卡上最多放这么多字
SYNTHESIS_WAIT_S = 600      # 等主对话写完合成答复最多等这么久
_REPORT_LABEL = {"done": "已完成", "failed": "失败", "cancelled": "已叫停"}

# 同一父对话的送达串行：保证最后一张卡写完才唤醒，且只唤醒一次
_parent_locks: dict[str, threading.Lock] = {}
_parent_locks_guard = threading.Lock()


def _lock_of(parent_tid: str) -> threading.Lock:
    with _parent_locks_guard:
        return _parent_locks.setdefault(parent_tid, threading.Lock())


def deliver(sub_id, parent_tid, agent_name, task, status, summary, child_tid) -> None:
    """把终态结果送回派活的对话。resume 档：等它空闲 → 写结果卡 → 都齐了就唤醒它。不抛异常。"""
    lock = _lock_of(parent_tid)
    try:
        if not _settled_quietly(sub_id, parent_tid, status, child_tid):
            with lock:
                _report_and_wake(sub_id, parent_tid, agent_name, task, status, summary, child_tid)
    except Exception as exc:
        _log.warning("子对话 %s 的结果没能送回 %s：%s", sub_id, parent_tid, exc)
    try:
        conversations.drop_leftover(sub_id)
    except Exception as exc:
        _log.warning("子对话 %s 的残留没清掉，留给 tools/hub_cleanup.py：%s", sub_id, exc)


def _settled_quietly(sub_id: str, parent_tid: str, status: str, child_tid: str | None) -> bool:
    """poll 和 none 档在这里办完，不碰主对话，返回 True；resume 档返回 False。"""
    with db.connect() as c:
        row = c.execute("select reply from subconversations where id=%s for update", (sub_id,)).fetchone()
        if not row or row[0] == "resume":
            return False
        if row[0] == "poll":
            mailbox.post(c, sub_id, "report", ref="settled")
        c.execute("update subconversations set reported_at=now() where id=%s", (sub_id,))
    runctx.record_event_to(parent_tid, "child_finished", sub_id=sub_id, status=status, reply=row[0],
                           echoed=False, child_thread=child_tid)
    return True


def _report_and_wake(sub_id, parent_tid, agent_name, task, status, summary, child_tid) -> None:
    with db.connect() as c:   # 结果卡用面板上的短名字，没有才用任务全文
        row = c.execute("select nullif(provenance->>'title', '') "
                        "from subconversations where id=%s", (sub_id,)).fetchone()
    title = (row and row[0]) or task
    reported = _wait_parent_free(parent_tid) and _post_report(
        parent_tid, sub_id, agent_name, title, status, summary)
    with db.connect() as c:
        c.execute("update subconversations set reported_at=now() where id=%s", (sub_id,))
    runctx.record_event_to(parent_tid, "child_finished", sub_id=sub_id, status=status,
                           echoed=bool(reported), child_thread=child_tid)
    if reported:
        conversations.bump_rev(parent_tid)
        _wake_parent(parent_tid, sub_id)


def _is_free(tid: str) -> bool:
    return (not lg_client.has_active_run(tid)
            and not lg_client.pending_interrupts(lg_client.get(f"/threads/{tid}/state")))


def _wait_parent_free(tid: str) -> bool:
    """等派活的对话空下来：没有 run 在跑或排队，也没有挂着的审批卡
    （往挂着卡的线程写状态会把那张卡冲掉）。对话没了或等太久返回 False。"""
    end = time.monotonic() + PARENT_WAIT_S
    while time.monotonic() < end:
        try:
            if _is_free(tid):
                return True
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return False
        except Exception as exc:   # 编排服务暂时不在：接着等
            _log.debug("父对话 %s 的状态暂时查不到：%s", tid, exc)
        time.sleep(1)
    return False


def _post_report(parent_tid, sub_id, agent_name, task, status, summary) -> bool:
    """把结果作为一条消息写回派发它的对话。"""
    agent = agent_name or "默认"
    lines = [f"**子对话回报 · {_REPORT_LABEL.get(status, status)}**（{agent}，{sub_id}）",
             f"- 任务：{task[:200]}",
             f"- {'结果' if status == 'done' else '原因'}：{summary[:1200]}"]
    msg = {"id": uuid.uuid4().hex, "type": "ai",
           "content": "\n".join(lines),
           "additional_kwargs": {"message_kind": dispatch.TASK_REPORT, "subconversation_report": {
               "sub_id": sub_id, "agent": agent,
               "task": task[:300], "status": status,
               "summary": summary[:CARD_MAX_CHARS]}}}
    for _ in range(REPORT_TRIES):
        try:
            lg_client.post(f"/threads/{parent_tid}/state", {"values": {"messages": [msg]}})
            return True
        except Exception as exc:
            _log.warning("子对话 %s 的结果卡没写进 %s，稍后再试：%s", sub_id, parent_tid, exc)
            time.sleep(2)
    return False


def _claim_wake(parent_tid: str, sub_id: str) -> tuple[list[tuple], int] | None:
    """同一轮派出的都齐了，就由这一次来唤醒：返回 ([(id, 任务, 状态, 结果)], 连续派单轮数)，否则 None。"""
    with db.connect() as c:
        db.lock_until_commit(c, db.LOCK_WAKE_PARENT, parent_tid)
        me = c.execute("select provenance->>'batch', coalesce((provenance->>'chain')::int, 0) "
                       "from subconversations where id=%s", (sub_id,)).fetchone()
        if not me or not me[0]:
            return None
        batch, chain = me
        rows = c.execute(
            "select id, task, status, result_summary, reported_at is not null, "
            "woke_at is not null, wake_parent from subconversations "
            "where parent_thread_id=%s and provenance->>'batch'=%s and reply='resume' order by created_at",
            (parent_tid, batch)).fetchall()
        if not dispatch.batch_ready([(status, reported, woke, wake)
                                     for _id, _task, status, _res, reported, woke, wake in rows]):
            return None
        c.execute("update subconversations set woke_at=now() where id = any(%s)",
                  ([r[0] for r in rows],))
    return [r[:4] for r in rows], chain


def _start_parent_run(parent_tid: str, text: str, chain: int) -> str:
    # id 前缀让前端不把这条系统消息画成用户气泡
    return lg_client.post(f"/threads/{parent_tid}/runs", {
        "assistant_id": lg_client.ASSISTANT, "multitask_strategy": "reject",   # 排在别人后面的话，前一轮停在卡上时会把卡冲掉
        "metadata": {"dispatch_round": chain + 1},   # 只跟这一轮，见 runctx.turn_ref
        "input": {"messages": [{"role": "human",
                                "id": "do-not-render-wake-" + uuid.uuid4().hex,
                                "content": text}]}})["run_id"]


def ask_parent(parent_tid: str, sub_id: str) -> str | None:
    """子对话有话要问：主对话空着就唤醒它来答，返回那一轮的 run id。
    它正忙、正在收别的结果、或挂着审批卡，就返回 None，由监视环下一轮再来，不会冲掉审批卡。"""
    lock = _lock_of(parent_tid)
    if not lock.acquire(blocking=False):
        return None
    try:
        if not _is_free(parent_tid):
            return None
        questions = mailbox.take_questions(parent_tid, sub_id)
        if not questions:   # 刚好被主对话自己开口的那一轮看到了
            return None
        with db.connect() as c:
            chain = c.execute("select coalesce((provenance->>'chain')::int, 0) from subconversations where id=%s",
                              (sub_id,)).fetchone()[0]
        try:
            run_id = _start_parent_run(parent_tid, dispatch.question_text([q[1:] for q in questions]), chain)
        except Exception as exc:
            mailbox.put_back([q[0] for q in questions])
            if getattr(exc, "code", None) == 409:   # 刚好被别的一轮占了
                return None
            raise
    finally:
        lock.release()
    runctx.record_event_to(parent_tid, "parent_woken", children=[sub_id], run=run_id, reason="question")
    return run_id


def _wake_parent(parent_tid: str, sub_id: str) -> None:
    claimed = _claim_wake(parent_tid, sub_id)
    if not claimed:
        return
    children, chain = claimed
    run_id = _start_when_free(parent_tid, dispatch.wake_text(children), chain)
    if not run_id:
        return
    runctx.record_event_to(parent_tid, "parent_woken", children=[r[0] for r in children], run=run_id)
    _wait_run_end(parent_tid, run_id)
    conversations.bump_rev(parent_tid)


def _start_when_free(parent_tid: str, text: str, chain: int) -> str | None:
    """等主对话空了再唤醒它；刚好被用户的消息占了就接着等。等太久返回 None，结果卡已经在对话里。"""
    end = time.monotonic() + PARENT_WAIT_S
    while time.monotonic() < end and _wait_parent_free(parent_tid):
        try:
            return _start_parent_run(parent_tid, text, chain)
        except urllib.error.HTTPError as exc:
            if exc.code != 409:
                raise
            time.sleep(1)
    _log.warning("对话 %s 一直没空下来，没能唤醒它合成答复", parent_tid)
    return None


def _wait_run_end(tid: str, run_id: str) -> None:
    for _ in range(SYNTHESIS_WAIT_S):   # 每秒看一次
        time.sleep(1)
        try:
            if lg_client.get(f"/threads/{tid}/runs/{run_id}").get("status") not in lg_client.ACTIVE_RUN:
                return
        except Exception as exc:
            _log.debug("合成答复的状态暂时查不到：%s", exc)
