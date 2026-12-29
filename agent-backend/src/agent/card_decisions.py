"""一张等人决定的卡只能决定一次：先把决定落库，落成了才放行续跑；第二次起直接回「已经决定过了」。

续跑（command.resume）不管从哪来——聊天里的卡、右侧面板、子对话答复——都是往 /threads/<id>/runs*
发一个 POST，所以门就放在这里（DecideOnce 中间件）。不能只看线程现在停没停：请求可以带着旧的历史位置，
从旧卡那里把已经批过的那一步重跑一遍。

幂等键 = (线程, 卡的编号)。编号是 LangGraph 给每次停顿的 id，同一张卡不变，下一张一定不同；
内容哈希不行：同一内容可以正当地再问一次（比如上次点了拒绝）。
"""
import asyncio
import contextvars
import datetime as dt
import json
import logging
import re

from agent import db, lg_client

_log = logging.getLogger(__name__)
_RUNS = re.compile(r"/threads/([^/]+)/runs(?:/stream|/wait)?/?")
_CARD_ID = re.compile(r"[0-9a-f]{32}")
_WORDS = {"approve": "批准", "reject": "拒绝"}

# 这次请求已经过了门。thread_owner.py 据此拦下从别的口子进来的续跑
passed: contextvars.ContextVar[bool] = contextvars.ContextVar("card_decision_passed", default=False)


class AlreadyDecided(Exception):
    def __init__(self, decision: str):
        self.decision = decision
        said = f"（{_WORDS[decision]}）" if decision in _WORDS else ""
        super().__init__(f"这张卡已经决定过了{said}，这次没有再执行")


def previous(thread_id: str, card_id: str) -> AlreadyDecided | None:
    with db.connect(autocommit=True) as c:
        row = c.execute("select decision from card_decisions where thread_id=%s and card_id=%s",
                        (thread_id, card_id)).fetchone()
    return AlreadyDecided(row[0]) if row else None


def claim(thread_id: str, answers: dict) -> None:
    """把这些卡的决定一起落库。有一张已经决定过就都不落，抛 AlreadyDecided。
    同时来的两次由主键排队，只有一次落得成，跨副本也成立。"""
    with db.connect() as c:
        for card_id, answer in sorted(answers.items()):
            decision = str(answer.get("decision") or "answer") if isinstance(answer, dict) else "answer"
            if not c.execute("insert into card_decisions (thread_id, card_id, decision) values (%s, %s, %s) "
                             "on conflict do nothing returning 1", (thread_id, card_id, decision[:20])).fetchone():
                raise AlreadyDecided(c.execute(
                    "select decision from card_decisions where thread_id=%s and card_id=%s",
                    (thread_id, card_id)).fetchone()[0])


def release(thread_id: str, card_ids: list[str]) -> None:
    """续跑没起来：决定不算数，卡还能再点。"""
    with db.connect() as c:
        c.execute("delete from card_decisions where thread_id=%s and card_id = any(%s)", (thread_id, card_ids))


def forget(c, thread_ids: list[str]) -> None:
    """线程的记录被清掉时一起清。"""
    c.execute("delete from card_decisions where thread_id = any(%s)", (thread_ids,))


def _surely_not_started(thread_id: str, status: int | None, since: dt.datetime) -> bool:
    """4xx 是编排服务明确没收。别的失败说不准，去看有没有新的 run；看不出来就当已经起了：宁可卡点不动，不可做两次。"""
    if status and 400 <= status < 500:
        return True
    try:
        runs = lg_client.get(f"/threads/{thread_id}/runs?limit=1", timeout=5)
        return not runs or dt.datetime.fromisoformat(runs[0]["created_at"]) < since
    except Exception as exc:
        _log.warning("续跑起没起来查不到，决定先留着：%s", exc)
        return False


def _undo_if_not_started(thread_id: str, card_ids: list[str], status: int | None, since: dt.datetime) -> None:
    try:
        if _surely_not_started(thread_id, status, since):
            release(thread_id, card_ids)
    except Exception as exc:
        _log.warning("线程 %s 的续跑没起来，决定也没撤成：%s", thread_id, exc)


def _resume_of(body: bytes):
    try:
        return (json.loads(body).get("command") or {}).get("resume")
    except (ValueError, AttributeError):   # 不是合法请求：交给编排服务去报错
        return None


class DecideOnce:
    """纯 ASGI，排在鉴权之后（落库要用登录者的归属）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        at = _RUNS.fullmatch(scope.get("path", "")) if scope["type"] == "http" and scope["method"] == "POST" else None
        if not at:
            return await self.app(scope, receive, send)
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body, more = body + message.get("body", b""), message.get("more_body", False)
        resume = _resume_of(body)
        if resume is None:
            return await self.app(scope, _replay(body, receive), send)
        await self._decide(at[1], resume, scope, _replay(body, receive), send)

    async def _decide(self, thread_id: str, resume, scope, receive, send):
        if not (isinstance(resume, dict) and resume and all(_CARD_ID.fullmatch(k) for k in resume)):
            return await _refuse(send, 400, "card_id_required", "没写明是哪张卡，这次没有执行。请刷新页面再点一次")
        since = dt.datetime.now(dt.timezone.utc)
        try:
            await asyncio.to_thread(claim, thread_id, resume)
        except AlreadyDecided as exc:
            _log.info("线程 %s 的卡重复决定，已忽略", thread_id)
            return await _refuse(send, 409, "already_decided", str(exc), decision=exc.decision)
        except Exception as exc:
            _log.warning("决定没有落库，不放行：%s", exc)
            return await _refuse(send, 503, "decision_not_saved", "你的决定没有存下，这次没有执行，请再点一次")
        status = None

        async def watch(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        token = passed.set(True)
        try:
            await self.app(scope, receive, watch)
        except Exception:
            if status is None:
                status = 500
            raise
        finally:
            passed.reset(token)
            if status is not None and status >= 400:
                await asyncio.to_thread(_undo_if_not_started, thread_id, list(resume), status, since)


def _replay(body: bytes, receive):
    """已经读出来的请求体还给后面的处理函数，之后照常收（断开通知）。"""
    given = False

    async def again():
        nonlocal given
        if given:
            return await receive()
        given = True
        return {"type": "http.request", "body": body, "more_body": False}
    return again


async def _refuse(send, status: int, code: str, message: str, **more):
    body = json.dumps({"error": code, "message": message, **more}, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})
