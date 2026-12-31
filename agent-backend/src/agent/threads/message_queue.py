"""对话忙的时候用户又发的消息：排在库里，前一轮结束了按先后一条一条发出去。

为什么不一发来就用 enqueue 起一个待跑的 run：前一轮要是停在审批卡上，编排服务照样会接着跑下一个，
新消息一写进线程，那张卡就没了（tests/message_queue_db_tests.py 有复现）。所以排着的先只是一行，
等线程真的空了（没有在跑的，也没有挂着的卡）才起 run，而且用 reject：这一瞬间被别人占了就不起，留着下次。

页面空闲时直接发的那条也过一道门（SendWhenFree）：别的页面刚好占着、或挂着卡，就回 409 must_queue，页面改成排队。

谁来推：前一轮结束（loop_callbacks.AFTER_RUN）、刚排进来、点了停止之后、协调器定期兜底（后台重启过也接得上）。
"""
import asyncio
import json
import logging
import threading
import time
import urllib.error

from agent.background import pace
from agent.common import db
from agent.policy import card_decisions
from agent.threads import conversations
from integrations import lg_client

_log = logging.getLogger(__name__)
SETTLE_S = 10          # 前一轮报完「结束」到编排服务真的放手，最多等这么久
MAX_WAITING = 20       # 一条对话最多排几条
_sweeping = threading.Lock()
LOST_GRACE_S = 15      # 起了 run 却哪都查不到，过这么久才当它没起成
# 页面接得上这一轮：和前端 lib/run-options.ts 的 RUN_OPTIONS 一致
_STREAM = {"stream_mode": ["values", "custom"], "stream_subgraphs": True, "stream_resumable": True}


def add(tid: str, message_id: str, content, context: dict | None) -> tuple[dict, int]:
    """排进来一条，能发就马上发。返回 (内容, HTTP 码)。"""
    if not content or not isinstance(content, (str, list)):
        return {"error": "消息是空的"}, 400
    if not conversations.exists(tid):
        return {"error": "not found"}, 404
    with db.connect() as c:
        db.lock_until_commit(c, db.LOCK_QUEUE, tid)
        if c.execute("select count(*) from queued_messages where thread_id=%s and run_id is null",
                     (tid,)).fetchone()[0] >= MAX_WAITING:
            return {"error": f"这条对话已经排了 {MAX_WAITING} 条，等前面的发出去再说"}, 409
        c.execute("insert into queued_messages (id, thread_id, content, context) values (%s, %s, %s, %s) "
                  "on conflict (id) do nothing",
                  (message_id, tid, json.dumps(content), json.dumps(context) if context else None))
    pace.wake("message_queued")
    pump(tid)
    return {"queued": True}, 200


def cancel(tid: str, message_id: str) -> tuple[dict, int]:
    """取消一条还没轮到的。已经开始处理的取消不了，要用停止键。"""
    with db.connect() as c:
        db.lock_until_commit(c, db.LOCK_QUEUE, tid)
        gone = c.execute("delete from queued_messages where thread_id=%s and id=%s and run_id is null returning 1",
                         (tid, message_id)).fetchone()
    return ({"cancelled": True}, 200) if gone else ({"error": "这条已经发出去了，要停就点停止"}, 409)


def pump(tid: str) -> bool:
    """线程空着就发最早的一条，返回这次发没发。几处同时来推也只会发一条：同一条对话的在锁上排队。"""
    try:
        with db.connect() as c:
            db.lock_until_commit(c, db.LOCK_QUEUE, tid)
            _drop_finished(c, tid)
            row = c.execute("select id, content, context, run_id from queued_messages where thread_id=%s "
                            "order by seq limit 1", (tid,)).fetchone()
            if not row or row[3] or not _is_free(tid):
                return False
            run_id = _start(tid, *row[:3])
            if run_id:
                c.execute("update queued_messages set run_id=%s, started_at=now() where id=%s", (run_id, row[0]))
            return bool(run_id)
    except Exception as exc:   # 留在库里，下次再推
        _log.warning("对话 %s 排着的消息这次没发出去：%s", tid, exc)
        return False


def _is_free(tid: str) -> bool:
    return (not lg_client.has_active_run(tid)
            and not lg_client.pending_interrupts(lg_client.get(f"/threads/{tid}/state", timeout=8)))


def _start(tid: str, message_id, content, context) -> str | None:
    """起一轮。刚好被别人占了（409）返回 None。"""
    body = {"messages": [{"id": str(message_id), "type": "human", "content": content}],
            **({"context": context} if context else {})}
    try:
        return lg_client.post(f"/threads/{tid}/runs", {
            "assistant_id": lg_client.ASSISTANT, "multitask_strategy": "reject", **_STREAM, "input": body},
            timeout=15)["run_id"]
    except urllib.error.HTTPError as exc:
        if exc.code == 409:
            return None
        raise


def _drop_finished(c, tid: str) -> None:
    """已经处理完的删掉。起了 run 却查不到、消息也没进对话的（后台恰好重启），放回去重新排。"""
    for message_id, run_id, age in c.execute(
            "select id, run_id, extract(epoch from now() - started_at) from queued_messages "
            "where thread_id=%s and run_id is not null", (tid,)).fetchall():
        status = _run_status(tid, run_id)
        if status in lg_client.ACTIVE_RUN or status is None and age < LOST_GRACE_S:
            continue
        if status is None and not _arrived(tid, str(message_id)):
            c.execute("update queued_messages set run_id=null, started_at=null where id=%s", (message_id,))
        else:
            c.execute("delete from queued_messages where id=%s", (message_id,))


def _run_status(tid: str, run_id: str) -> str | None:
    """None = 编排服务里没有这一轮。"""
    try:
        return lg_client.get(f"/threads/{tid}/runs/{run_id}", timeout=8).get("status")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def _arrived(tid: str, message_id: str) -> bool:
    return any(m.get("id") == message_id for m in lg_client.messages(lg_client.get(f"/threads/{tid}/state", timeout=8)))


def after_run(tid: str) -> None:
    """一轮刚结束时调。这时编排服务可能还没放手，等一下再推；没有排着的就不等。"""
    if not _anything(tid):
        return
    until = time.monotonic() + SETTLE_S
    while lg_client.has_active_run(tid) and time.monotonic() < until:
        time.sleep(0.2)
    pump(tid)


def _anything(tid: str) -> bool:
    with db.connect(autocommit=True) as c:
        return bool(c.execute("select 1 from queued_messages where thread_id=%s limit 1", (tid,)).fetchone())


def sweep() -> None:
    """协调器定期调：漏推的补上，处理完的清掉。"""
    if not _sweeping.acquire(blocking=False):   # 上一次还没做完（编排服务正卡着），不叠上去
        return
    try:
        with db.connect(autocommit=True) as c:
            threads = [r[0] for r in c.execute("select distinct thread_id from queued_messages").fetchall()]
        for tid in threads:
            pump(tid)
    except Exception as exc:
        _log.warning("排着的消息这次没检查成：%s", exc)
    finally:
        _sweeping.release()


def snapshot() -> dict[str, list[dict]]:
    """每条对话排着的消息，按先后。run_id 有值的正在处理，页面据此接上那一轮。"""
    with db.connect(autocommit=True) as c:
        rows = c.execute("select thread_id, id, content, run_id from queued_messages order by seq").fetchall()
    out: dict[str, list[dict]] = {}
    for tid, message_id, content, run_id in rows:
        out.setdefault(tid, []).append({"id": str(message_id), "content": content, "run_id": run_id})
    return out


def _new_message(body: bytes) -> dict | None:
    """页面在输入框里发的新消息（metadata.send = new）；改旧消息、重新回答、后台自己起的都不是。"""
    try:
        run = json.loads(body)
        return run if (run.get("metadata") or {}).get("send") == "new" else None
    except (ValueError, AttributeError):
        return None


def _must_wait(tid: str) -> bool:
    return not _is_free(tid) or _anything(tid)


class SendWhenFree:
    """纯 ASGI。直接发的新消息：对话空着才放行，并且一律接在最新位置后面、占着就不起。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        at = (card_decisions.RUNS.fullmatch(scope.get("path", ""))
              if scope["type"] == "http" and scope["method"] == "POST" else None)
        if not at:
            return await self.app(scope, receive, send)
        body = await card_decisions.read_body(receive)
        if body is None:
            return
        run = _new_message(body)
        if run is not None:
            if await asyncio.to_thread(_must_wait, at[1]):
                return await card_decisions.refuse(send, 409, "must_queue", "这条对话正忙，消息先排队")
            card_decisions.drop_position(run)
            body = json.dumps({**run, "multitask_strategy": "reject"}).encode()
        await self.app(scope, card_decisions.replay(body, receive), send)
