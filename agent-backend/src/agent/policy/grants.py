"""批文：主人批准过什么、批到什么范围（表 approved_commands，见 docs/agent-layer/04-approval-levels.md）。

  once    只这一次：绑着那一次询问，每道关（执行层、sentinel）各核销一次，用过就没了
  thread  本对话内：这条对话和它派出去的任务里，同样的内容不再问
  always  以后都允许：哪条对话都不再问；设置页列得出来、撤得掉

放行时闸门把批文编号交给 runctx，后面几道关拿编号来核销，不各自按内容去找：按内容找分不清是哪一次。
每次都现查库，所以撤销马上生效。
"""
from agent.common import db
from agent.policy import approval

ONCE_MINUTES = 10   # 批完马上就执行；过了还没用上的不再算数


def conversation(c, tid: str, sub_id: str) -> str:
    """批准算在哪条对话头上：任务算派它的那条。"""
    if sub_id:
        row = c.execute("select parent_thread_id from subconversations where id=%s", (sub_id,)).fetchone()
        if row:
            return row[0]
    return tid


def standing(c, sha: str, conversation: str) -> int | None:
    """这条内容在这条对话里有没有长期有效的批准，返回编号。「只这一次」的不算。"""
    row = c.execute(f"select id from approved_commands where cmd_sha256=%s and {approval.GRANT_LIVE} "
                    "and (scope='always' or scope='thread' and thread_id=%s) order by id desc limit 1",
                    (sha, conversation)).fetchone()
    return row[0] if row else None


def give(c, sha: str, *, action: str, content: str, scope: str, conversation: str, place: str | None, ask_key: str) -> int:
    """记下一次批准，返回编号。同一次询问从头重跑时拿到的还是原来那条，不会多出一次。"""
    if scope != "once":
        found = standing(c, sha, conversation)
        if found:
            return found
        ask_key = None
    made = c.execute(
        "insert into approved_commands (cmd_sha256, action, content, scope, thread_id, place, ask_key, expires_at) "
        "values (%s, %s, %s, %s, %s, %s, %s, case when %s='once' then now() + make_interval(mins => %s) end) "
        "on conflict (ask_key) do nothing returning id",
        (sha, action, content[:4000], scope, None if scope == "always" else conversation, place, ask_key,
         scope, ONCE_MINUTES)).fetchone()
    return (made or c.execute("select id from approved_commands where ask_key=%s", (ask_key,)).fetchone())[0]


def spend(c, grant_id: int | None, sha: str, gate: str) -> bool:
    """过一道关。「只这一次」的在每道关只过得去一次；判断和记账是同一条语句，同时来的只有一个成。"""
    return grant_id is not None and bool(c.execute(approval.SPEND_GRANT, approval.spend_args(grant_id, sha, gate)).fetchone())


def listing() -> list[dict]:
    """还在生效的长期批准，给设置页。"""
    with db.connect(autocommit=True) as c:
        rows = c.execute(
            "select g.id, g.scope, g.action, g.place, g.content, g.created_at, v.title from approved_commands g "
            f"left join conversations v on v.thread_id = g.thread_id where g.scope <> 'once' and {approval.GRANT_LIVE} "
            "order by g.id desc").fetchall()
    return [{"id": i, "scope": scope, "action": action, "place": place, "content": content,
             "created_at": at.isoformat(), "conversation": title}
            for i, scope, action, place, content, at, title in rows]


def revoke(grant_id: int) -> bool:
    """撤销一条。返回 False = 没有这条，或已经撤过。"""
    with db.connect(autocommit=True) as c:
        return bool(c.execute("update approved_commands set revoked_at=now() where id=%s and revoked_at is null "
                              "returning 1", (grant_id,)).fetchone())


def forget(c, thread_ids: list[str]) -> None:
    """对话删掉时，只在它里面有效的批准一起删。"""
    c.execute("delete from approved_commands where thread_id = any(%s)", (thread_ids,))
