"""审批闸门：查等级与批文、弹审批卡、记拒收账。裁决本身在 approval.py。

工具不自己调这里：每个工具用 tools/spec.py 声明性质，装配时统一套上（spec.arm）。
MCP 工具由 mcp_tools.py 调 exec_gate。
"""
import logging
import re

from agent.common import db, runctx
from agent.policy import approval_cards, deny_ledger, grants
from agent.policy import approval, card_rules

_log = logging.getLogger(__name__)
ASK_REASON = "当前审批等级 ask：该动作需主人批准"
HOST_REASON = "这条命令会直接在你的 Mac 上跑，不在沙箱里，所以不管什么等级都要你先批准"


def _level_in(c, tid: str, sub_id: str) -> str:
    """thread 覆盖 → 子对话继承派出时的等级 → 全局默认。
    被派出的 run 只认自己那行登记的等级：常驻 thread 会先后替不同等级的
    父对话干活，不能串用别次派发的等级或留下的覆盖。"""
    if sub_id:
        row = c.execute("select level from subconversations where id=%s", (sub_id,)).fetchone()
        if row and row[0]:
            return approval.normalize(row[0])
    for sql, arg in (
            ("select level from approval_levels where subject=%s", f"thread:{tid}"),
            ("select level from subconversations where child_thread_id=%s "
             "order by created_at desc limit 1", tid),
            ("select level from approval_levels where subject=%s", "default")):
        row = c.execute(sql, (arg,)).fetchone()
        if row and row[0]:
            return approval.normalize(row[0])
    return approval.DEFAULT_LEVEL


def effective_level() -> str | None:
    """当前 run 的生效等级；库连不上返回 None，由裁决按「查不到就拒绝」处理。"""
    try:
        with db.connect() as c:
            return _level_in(c, runctx.thread_id(), runctx.sub_id())
    except Exception as exc:
        _log.warning("审批等级查不到，按拒绝处理：%s", exc)
        return None


def level_source() -> str:
    """当前对话的等级是从哪来的，给主人看的说法。"""
    tid = runctx.thread_id()
    with db.connect() as c:
        if c.execute("select 1 from approval_levels where subject=%s", (f"thread:{tid}",)).fetchone():
            return "本对话的覆盖设置"
        if c.execute("select 1 from subconversations where child_thread_id=%s", (tid,)).fetchone():
            return "继承自派出它的父对话"
    return "全局默认"


def standing_approval(sha: str) -> int | bool | None:
    """以前批过、现在还有效的批文编号；没有是 False，查不到是 None。"""
    try:
        with db.connect() as c:
            return grants.standing(c, sha, grants.conversation(c, runctx.thread_id(), runctx.sub_id())) or False
    except Exception as exc:
        _log.warning("批文查不到，按拒绝处理：%s", exc)
        return None


def remember_approval(sha: str, action: str, content: str, scope: str) -> int | None:
    """主人刚批了：按他选的范围记下来，返回批文编号；没存下是 None。"""
    try:
        with db.connect() as c:
            return grants.give(c, sha, action=action, content=content, scope=scope,
                               conversation=grants.conversation(c, runctx.thread_id(), runctx.sub_id()),
                               place=card_rules.place_of(content), ask_key=runctx.ask_key(sha))
    except Exception as exc:
        _log.warning("批文没有存下，这次不执行：%s", exc)
        return None


def _approves(answer, sha: str, effect: str) -> bool:
    """这个答复批的是不是眼前这一条。带了核对码就必须对得上：弹卡之后内容可能变了（比如换了算力端）。
    在主人电脑上跑的，必须带核对码。"""
    if not isinstance(answer, dict) or answer.get("decision") != "approve":
        return False
    return answer.get("hash", None if effect == "host" else sha) == sha


def _ask_owner(action: str, content: str, sha: str, facts: dict) -> tuple[str, str]:
    """弹审批卡等主人决定，返回 (verdict, reason)。第一次走到这里会中断整个 run，
    主人点了之后从头重跑，interrupt 直接返回他的决定。"""
    from langgraph.types import interrupt
    place = card_rules.place_of(content)
    scopes = card_rules.scopes_for(place)
    try:
        answer = interrupt({"type": "approval_request", "action": action,
                            "content": content, "hash": sha, **approval_cards.facts(place, scopes), "timeout_s": card_rules.timeout_of(content),
                            "reason": HOST_REASON if facts["effect"] == "host" else ASK_REASON})
    except BaseException:
        runctx.record_event("tool_gated", verdict="ask", **facts)
        raise
    if not _approves(answer, sha, facts["effect"]):
        return "deny", "owner_denied"
    scope = card_rules.chosen_scope(answer)
    facts["scope"] = scope = scope if scope in scopes else "once"   # 没给的范围不认，只当作一次
    grant_id = remember_approval(sha, action, content, scope)
    if grant_id is None:
        return "deny", "approval_unavailable"
    runctx.use_approval(grant_id)
    return "allow", "owner_approved"


def exec_gate(action: str, content: str, effect: str = "external") -> str | None:
    """返回 None 表示放行，返回字符串表示拒绝。
    拒绝是结构化 JSON（denied/reason/level/hint，见 deny_ledger.py），作为工具结果
    回给模型换方案；同一调用被拒后再提交会在评估前直接短路，每轮次数有上限。"""
    if approval.decide(None, effect)[0] == "allow":
        return None   # 只读与内部登记：不查库
    runctx.use_approval(None)   # 上一次调用的批文不能带到这一次
    tid = runctx.thread_id()
    already_denied = deny_ledger.precheck(tid, action, content)
    if already_denied is not None:
        runctx.record_event("tool_gated", action=action, verdict="deny", reason="repeat_or_exhausted",
                            short_circuit=True)
        return already_denied
    level = effective_level()
    sha = approval.digest(content)
    verdict, reason = approval.decide(level, effect)
    if verdict == "ask":   # 要问主人的，先看以前批过没有
        found = standing_approval(sha)
        verdict, reason = approval.decide(level, effect, None if found is None else bool(found))
        runctx.use_approval(found or None)
    facts = {"action": action, "level": level, "effect": effect}
    if where := re.match(r"\[env=([^\]\s]+)", content):
        facts["env"] = where[1]
    if level == "ask" or effect == "host":
        facts["hash"] = sha[:16]
    if verdict == "ask":
        verdict, reason = _ask_owner(action, content, sha, facts)
    runctx.record_event("tool_gated", verdict=verdict, reason=reason, **facts)
    if verdict == "allow":
        return None
    return deny_ledger.record_denial(tid, action, content, level or "unknown", reason)


def tighten(level: str) -> tuple[bool, str | None]:
    """把当前对话的等级改严（或不变）。返回 (改了没有, 改之前的等级)。
    放宽一律不改：被管的一方不能改松管它的规则，放宽只有设置页一个入口。
    读现值与写新值在同一把锁里，并行的两次调用不会互相盖成更松的。"""
    tid, sub_id = runctx.thread_id(), runctx.sub_id()
    with db.connect() as c:
        db.lock_until_commit(c, db.LOCK_LEVEL, sub_id or tid)
        old = _level_in(c, tid, sub_id)
        if approval.is_loosening(old, level):
            return False, old
        if sub_id:   # 只改这一次派发，不在常驻 thread 上留覆盖
            c.execute("update subconversations set level=%s where id=%s", (level, sub_id))
        else:
            c.execute("insert into approval_levels (subject, level) values (%s, %s) "
                      "on conflict (subject) do update set level=excluded.level",
                      (f"thread:{tid}", level))
    deny_ledger.reset(tid)   # 等级变了，之前的拒收不再作数
    return True, old
