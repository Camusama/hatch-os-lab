"""派活的对话与子对话之间的信箱（dispatch_mail 表，只有这里写）。对照 OpenMausBot 的 inbox 与 amendments。

  report    子 → 主：poll 档的任务结束了，结果在登记行里，等主对话自己来读
  question  子 → 主：干到一半的提问。resume 档由系统唤醒主对话来答，poll 档等它下次开口
  answer    主 → 子：对提问的答复，ref 与问题相同
  amend     主 → 子：中途补的话。它和答复都由子对话的下一回合带入
read_at 空 = 对方还没看到。信随登记行一起删（外键级联）。
"""
import logging
import os
import uuid

from langchain_core.messages import BaseMessage, HumanMessage

from agent.common import db
from agent.subagents import dispatch

_log = logging.getLogger(__name__)


def post(c, sub_id: str, kind: str, body: str = "", ref: str | None = None) -> bool:
    """放一封信。同一个 ref 已经有了就不重复放，返回 False。"""
    return bool(c.execute("insert into dispatch_mail (sub_id, kind, ref, body) values (%s,%s,%s,%s) "
                          "on conflict (sub_id, kind, ref) do nothing returning 1",
                          (sub_id, kind, ref, body)).fetchone())


def take(c, sub_id: str, kind: str, ref: str | None = None) -> list[tuple[int, str]]:
    """取走给子对话的信并标为已读：[(信的 id, 正文)]，先到的在前。没送成用 put_back 放回去。"""
    return sorted(c.execute("update dispatch_mail set read_at=now() where sub_id=%s and kind=%s "
                            "and read_at is null and (%s::text is null or ref=%s) returning id, body",
                            (sub_id, kind, ref, ref)).fetchall())


def put_back(mail_ids: list[int]) -> None:
    with db.connect() as c:
        c.execute("update dispatch_mail set read_at=null where id = any(%s)", (mail_ids,))


def amend(parent: str, sub_id: str, text: str) -> str | None:
    """给还没结束的子对话补一句。返回它此刻的状态，只有 running 才真的放进去了；
    不是这条对话派出的返回 None。锁住登记行：要么它收尾前读得到，要么这里看到它已经结束。"""
    with db.connect() as c:
        row = c.execute("select status, cancel_requested from subconversations "
                        "where id=%s and parent_thread_id=%s for update", (sub_id, parent)).fetchone()
        if not row:
            return None
        status = "cancelled" if row[1] else row[0]
        if status == "running":
            post(c, sub_id, "amend", text)
    return status


_OPEN = ("q.kind='question' and not exists (select 1 from dispatch_mail a "
         "where a.sub_id=q.sub_id and a.kind='answer' and a.ref=q.ref)")   # 还没有答复的提问


def answer(parent: str, sub_id: str, text: str) -> tuple[str, int]:
    """答子对话最早那个还没答的问题。返回 (结果, 还剩几个没答)；
    结果：ok / unknown 不是这条对话派出的 / ended 已经结束 / nothing 没在问。"""
    with db.connect() as c:
        row = c.execute("select status, cancel_requested from subconversations "
                        "where id=%s and parent_thread_id=%s for update", (sub_id, parent)).fetchone()
        if not row:
            return "unknown", 0
        if row[0] != "running" or row[1]:
            return "ended", 0
        asked = c.execute(f"select q.id, q.ref from dispatch_mail q where q.sub_id=%s and {_OPEN} order by q.id",
                          (sub_id,)).fetchall()
        if not asked:
            return "nothing", 0
        post(c, sub_id, "answer", text, asked[0][1])
        c.execute("update dispatch_mail set read_at=coalesce(read_at, now()) where id=%s", (asked[0][0],))
    return "ok", len(asked) - 1


def question_limits(c, sub_id: str) -> tuple[str, int]:
    """(这个子对话的回报方式, 一共问了几次)，decisions.auto_answer 用。"""
    return c.execute("select s.reply, (select count(*) from dispatch_mail m where m.sub_id=s.id and m.kind='question') "
                     "from subconversations s where s.id=%s", (sub_id,)).fetchone()


def question_state(c, sub_id: str, ref: str) -> tuple[bool, bool]:
    """(要不要现在去唤醒主对话, 有没有答复)。poll 档不唤醒；主对话已经看到过的也不再唤醒。"""
    return c.execute(f"select q.read_at is null and s.reply='resume', not ({_OPEN}) from dispatch_mail q "
                     "join subconversations s on s.id=q.sub_id where q.sub_id=%s and q.kind='question' and q.ref=%s",
                     (sub_id, ref)).fetchone()


def take_questions(parent: str, sub_id: str | None = None) -> list[tuple]:
    """取走给这条对话的未读提问并标为已读：[(信的 id, 子对话 id, 任务, 问题)]。"""
    with db.connect() as c:
        return sorted(c.execute(
            "update dispatch_mail q set read_at=now() from subconversations s "
            f"where s.id=q.sub_id and s.parent_thread_id=%s and s.status='running' and q.read_at is null and {_OPEN} "
            "and (%s::text is null or s.id=%s) returning q.id, s.id, s.task, q.body",
            (parent, sub_id, sub_id)).fetchall())


def mark_reports_read(sub_ids: list[str]) -> None:
    """主对话用查看工具读到了这几份汇报。"""
    if not sub_ids:
        return
    with db.connect() as c:
        c.execute("update dispatch_mail set read_at=now() where kind='report' and read_at is null "
                  "and sub_id = any(%s)", (sub_ids,))


def take_reports(parent: str) -> list[tuple]:
    """取走这条对话的未读汇报并标为已读：[(id, 任务, 状态, 结果)]，先到的在前。"""
    with db.connect() as c:
        rows = c.execute(
            "update dispatch_mail m set read_at=now() from subconversations s "
            "where s.id=m.sub_id and s.parent_thread_id=%s and m.kind='report' and m.read_at is null "
            "returning m.id, s.id, s.task, s.status, s.result_summary", (parent,)).fetchall()
    return [r[1:] for r in sorted(rows)]


def material(messages: list[BaseMessage], configurable: dict) -> list[HumanMessage]:
    """主对话新一轮开口前要先看到的系统材料：未读汇报、还没看到的提问。没有就是空列表。
    写进对话历史（界面不显示），以后几轮也看得到。只在一轮的开头取，子对话不取。"""
    tid = configurable.get("thread_id")
    if (not tid or configurable.get("subconversation_id") or not os.environ.get("DATABASE_URL")
            or not messages or messages[-1].type != "human"):
        return []
    try:
        reports, questions = take_reports(tid), take_questions(tid)
    except Exception as exc:   # 读不到不影响这一轮；信还是未读，下一轮再取
        _log.warning("对话 %s 的信箱这次没取到：%s", tid, exc)
        return []
    texts = ([dispatch.inbox_text(reports)] if reports else []) + (
        [dispatch.question_text([q[1:] for q in questions])] if questions else [])
    return [HumanMessage(id="do-not-render-mail-" + uuid.uuid4().hex, content=text) for text in texts]
