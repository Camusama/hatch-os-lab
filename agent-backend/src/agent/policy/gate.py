"""审批闸门：查等级与批文、弹审批卡、记拒收账。裁决本身在 approval.py。

工具不自己调这里：每个工具用 tools/spec.py 声明性质，装配时统一套上（spec.arm）。
MCP 工具由 mcp_tools.py 调 exec_gate。
"""
import logging

from agent import db, deny_ledger, runctx
from agent.policy import approval

_log = logging.getLogger(__name__)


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


def is_approved(sha: str) -> bool | None:
    try:
        with db.connect() as c:
            return bool(c.execute("select 1 from approved_commands where cmd_sha256=%s",
                                  (sha,)).fetchone())
    except Exception as exc:
        _log.warning("批文查不到，按拒绝处理：%s", exc)
        return None


def remember_approval(sha: str, action: str) -> None:
    try:
        with db.connect() as c:
            c.execute("insert into approved_commands (cmd_sha256, action) "
                      "values (%s, %s) on conflict do nothing", (sha, action))
    except Exception as exc:
        _log.warning("批文没有存下，下次同一内容会再问：%s", exc)


def exec_gate(action: str, content: str, effect: str = "external") -> str | None:
    """返回 None 表示放行，返回字符串表示拒绝。
    拒绝是结构化 JSON（denied/reason/level/hint，见 deny_ledger.py），作为工具结果
    回给模型换方案；同一调用被拒后再提交会在评估前直接短路，每轮次数有上限。"""
    if approval.decide(None, effect)[0] == "allow":
        return None   # 只读与内部登记：不查库
    tid = runctx.thread_id()
    short = deny_ledger.precheck(tid, action, content)
    if short is not None:
        runctx.record_event("tool_gated", action=action, verdict="deny", reason="repeat_or_exhausted",
                  short_circuit=True)
        return short
    level = effective_level()
    sha = approval.digest(content)
    approved = is_approved(sha) if approval.decide(level, effect)[0] == "ask" else False
    verdict, reason = approval.decide(level, effect, approved)
    seen = {"action": action, "level": level, "effect": effect}
    if level == "ask":
        seen["hash"] = sha[:16]
    if verdict == "ask":
        from langgraph.types import interrupt
        try:
            d = interrupt({"type": "approval_request", "action": action,
                           "content": content, "hash": sha,
                           "reason": "当前审批等级 ask：该动作需主人批准（批过一次后，同一内容下次免问）"})
        except BaseException:
            runctx.record_event("tool_gated", verdict="ask", **seen)
            raise
        if isinstance(d, dict) and d.get("decision") == "approve":
            remember_approval(sha, action)
            verdict, reason = "allow", "owner_approved"
        else:
            verdict, reason = "deny", "owner_denied"
    runctx.record_event("tool_gated", verdict=verdict, reason=reason, **seen)
    if verdict == "allow":
        return None
    return deny_ledger.record_denial(tid, action, content, level or "unknown", reason)


def tighten(level: str) -> tuple[bool, str | None]:
    """把当前对话的等级改严（或不变）。返回 (改了没有, 改之前的等级)。
    放宽一律不改：被管的一方不能改松管它的规则，放宽只有设置页一个入口。
    读现值与写新值在同一把锁里，并行的两次调用不会互相盖成更松的。"""
    tid, sub_id = runctx.thread_id(), runctx.sub_id()
    with db.connect() as c:
        c.execute("select pg_advisory_xact_lock(4, hashtext(%s))", (sub_id or tid,))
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
