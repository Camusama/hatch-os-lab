"""审批卡上除了「做什么」以外的几行：在哪跑、谁发起、什么时候失效、能批到什么范围。

选项和期限都由这里定，写在卡里；页面只照着显示。点的时候由 card_decisions.py 拿卡上写的再核对一遍（policy/card_rules.py）。
"""
import datetime as dt
import logging

from agent.common import db, runctx
from agent.common.env import env_int
from agent.policy import card_rules, decisions

_log = logging.getLogger(__name__)
CARD_LIFE_S = env_int("APPROVAL_CARD_LIFE_S", 24 * 3600)   # 主对话、侧聊里的卡；任务的卡和它最长等的时间一样


def _origin(tid: str, sub_id: str) -> dict:
    """谁发起的。查不到不耽误弹卡，只是少写个名字。"""
    try:
        with db.connect(timeout=3, tries=1) as c:
            row = (c.execute("select title from agent_tasks where id=%s", (sub_id,)) if sub_id else
                   c.execute("select title from conversations where thread_id=%s", (tid,))).fetchone()
    except Exception as exc:
        _log.warning("审批卡上写不出是谁发起的：%s", exc)
        row = None
    title = row[0] if row else ""
    return {"kind": "task", "id": sub_id, "title": title} if sub_id else {"kind": "conversation", "title": title}


def facts(place: str | None, scopes: tuple[str, ...]) -> dict:
    """拼进审批卡载荷的几个字段。"""
    now = dt.datetime.now(dt.timezone.utc)
    life = decisions.APPROVAL_WAIT_S if runctx.sub_id() else CARD_LIFE_S
    return {"where": place, "origin": _origin(runctx.thread_id(), runctx.sub_id()),
            "requested_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + dt.timedelta(seconds=life)).isoformat(timespec="seconds"),
            "options": [{"scope": s, "label": card_rules.SCOPES[s]} for s in scopes]}
