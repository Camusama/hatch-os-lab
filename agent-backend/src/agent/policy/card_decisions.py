"""一张等人决定的卡只能决定一次：先把决定落库，落成了才放行续跑；第二次起直接回「已经决定过了」。

续跑（command.resume）不管从哪来——聊天里的卡、右侧面板、子对话答复——都是往 /threads/<id>/runs*
发一个 POST，所以门就放在这里（DecideOnce 中间件）。

续跑一律从线程的最新位置接着走，请求里带来的历史位置一概不用：新卡是从流里先到页面的，那一刻页面手里的
位置还是上一张卡的，照它续跑就会把上一张批过的那一步再执行一遍（点拒绝也一样）。
也因此只收眼前挂着的卡：卡已经不在了，从最新位置续跑就不是它那一步了。

幂等键 = (线程, 卡的编号)。编号是 LangGraph 给每次停顿的 id，同一张卡不变，下一张一定不同；
内容哈希不行：同一内容可以正当地再问一次（比如上次点了拒绝）。
"""
import asyncio
import contextvars
import datetime as dt
import json
import logging
import re
import time

from agent.clients import lg_client
from agent.common import db
from agent.policy import card_rules

_log = logging.getLogger(__name__)
RUNS = re.compile(r"/threads/([^/]+)/runs(?:/stream|/wait)?/?")
_CARD_ID = re.compile(r"[0-9a-f]{32}")
_POSITION = ("checkpoint", "checkpoint_id", "checkpoint_ns", "checkpoint_map")   # 历史位置在请求里的几种写法
_SETTLE_S = 8   # 卡先到页面、后落库：线程还在跑时最多等这么久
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
            if not c.execute("insert into card_decisions (thread_id, card_id, decision, scope) values (%s, %s, %s, %s) "
                             "on conflict do nothing returning 1",
                             (thread_id, card_id, decision[:20], _known_scope(answer))).fetchone():
                raise AlreadyDecided(c.execute(
                    "select decision from card_decisions where thread_id=%s and card_id=%s",
                    (thread_id, card_id)).fetchone()[0])


def _known_scope(answer) -> str | None:
    """批到什么范围，和决定写在同一行。乱写的范围先不记，随后核对卡面时会被退回。"""
    scope = card_rules.chosen_scope(answer)
    return scope if scope in card_rules.SCOPES else None


def release(thread_id: str, card_ids: list[str]) -> None:
    """续跑没起来：决定不算数，卡还能再点。"""
    with db.connect() as c:
        c.execute("delete from card_decisions where thread_id=%s and card_id = any(%s)", (thread_id, card_ids))


def forget(c, thread_ids: list[str]) -> None:
    """线程的记录被清掉时一起清。"""
    c.execute("delete from card_decisions where thread_id = any(%s)", (thread_ids,))


def _hanging(thread_id: str, card_ids) -> dict | None:
    """这些卡现在都挂在线程的最新位置上，就给 {编号: 卡上的内容}，否则 None。先看在不在跑、再看卡：反过来会漏掉两次查询之间刚落库的。"""
    until = time.monotonic() + _SETTLE_S
    while True:
        running = lg_client.has_active_run(thread_id)
        cards = lg_client.pending_interrupts(lg_client.get(f"/threads/{thread_id}/state", timeout=5))
        shown = {c.get("id") or c.get("interrupt_id"): c.get("value") for c in cards}
        if set(card_ids) <= set(shown):
            return shown
        if not running or time.monotonic() > until:
            return None
        time.sleep(0.2)


def _check_cards(thread_id: str, answers: dict) -> tuple[int, str, str] | None:
    """放行前对着眼前的卡再核一遍：还挂着、没过期、选的范围是卡上给的。收下返回 None，否则 (HTTP 码, 代码, 给人看的话)。"""
    try:
        shown = _hanging(thread_id, answers)
    except Exception as exc:
        _log.warning("卡还在不在查不到，不放行：%s", exc)
        return 503, "card_not_checked", "暂时查不到这张卡，这次没有执行，请再点一次"
    if shown is None:
        return 409, "card_gone", "这张卡已经不在了，这次没有执行。请看最新的对话"
    for card_id, answer in answers.items():
        why = card_rules.refusal(shown[card_id], answer)
        if why:
            return 409, *why
    return None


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


def drop_position(run: dict) -> None:
    """去掉请求里的历史位置，让这一轮从线程的最新位置接着走。"""
    for part in (run, (run.get("config") or {}).get("configurable"), run.get("context")):
        for key in _POSITION if part else ():
            part.pop(key, None)


def _resume_of(body: bytes):
    """（续跑的答复, 去掉历史位置后的请求体）；不是续跑就是 (None, 原样)。"""
    try:
        run = json.loads(body)
        resume = (run.get("command") or {}).get("resume")
        if resume is None:
            return None, body
        drop_position(run)
        return resume, json.dumps(run).encode()
    except (ValueError, AttributeError, TypeError):   # 不是合法请求：交给编排服务去报错
        return None, body


class DecideOnce:
    """纯 ASGI，排在鉴权之后（落库要用登录者的归属）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        at = RUNS.fullmatch(scope.get("path", "")) if scope["type"] == "http" and scope["method"] == "POST" else None
        if not at:
            return await self.app(scope, receive, send)
        body = await read_body(receive)
        if body is None:
            return
        resume, body = _resume_of(body)
        if resume is None:
            return await self.app(scope, replay(body, receive), send)
        await self._decide(at[1], resume, scope, replay(body, receive), send)

    async def _decide(self, thread_id: str, resume, scope, receive, send):
        if not (isinstance(resume, dict) and resume and all(_CARD_ID.fullmatch(k) for k in resume)):
            return await refuse(send, 400, "card_id_required", "没写明是哪张卡，这次没有执行。请刷新页面再点一次")
        since = dt.datetime.now(dt.timezone.utc)
        try:
            await asyncio.to_thread(claim, thread_id, resume)
        except AlreadyDecided as exc:
            _log.info("线程 %s 的卡重复决定，已忽略", thread_id)
            return await refuse(send, 409, "already_decided", str(exc), decision=exc.decision)
        except Exception as exc:
            _log.warning("决定没有落库，不放行：%s", exc)
            return await refuse(send, 503, "decision_not_saved", "你的决定没有存下，这次没有执行，请再点一次")
        refused = await asyncio.to_thread(_check_cards, thread_id, resume)
        if refused:
            await asyncio.to_thread(release, thread_id, list(resume))
            return await refuse(send, *refused)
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


async def read_body(receive) -> bytes | None:
    """整个请求体；对方中途断开返回 None。"""
    body, more = b"", True
    while more:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        body, more = body + message.get("body", b""), message.get("more_body", False)
    return body


def replay(body: bytes, receive):
    """已经读出来的请求体还给后面的处理函数，之后照常收（断开通知）。"""
    given = False

    async def again():
        nonlocal given
        if given:
            return await receive()
        given = True
        return {"type": "http.request", "body": body, "more_body": False}
    return again


async def refuse(send, status: int, code: str, message: str, **more):
    body = json.dumps({"error": code, "message": message, **more}, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})
