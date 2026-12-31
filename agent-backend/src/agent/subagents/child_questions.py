"""子对话干到一半向派它的对话提问：登记问题 → 送到主对话面前 → 拿到答复，由下一回合带入续跑。

子对话那边是 ask_requester 工具，用和审批卡一样的 interrupt 停住；主对话那边是 answer_subconversation 工具。
这里由 subagents 的监视环每一轮调一次：只做眼下能做的，不阻塞、不另起线程，没做成下一轮再来。
"""
import logging

from agent.clients import lg_client
from agent.common import db, runctx
from agent.policy import decisions
from agent.subagents import child_reports, dispatch, mailbox
from agent.threads import conversations

_log = logging.getLogger(__name__)


class Dialog:
    """一个子对话这一回合里的问答。"""

    def __init__(self, sub_id: str, parent_tid: str, child_tid: str):
        self.sub_id, self.parent_tid, self.child_tid = sub_id, parent_tid, child_tid
        self.parent_run: str | None = None   # 为了答题唤醒主对话的那一轮

    def tick(self, questions: list[dict]) -> None:
        """questions = 子对话此刻停在哪几个提问上（interrupt 列表，多半是 0 或 1 个）。"""
        try:
            self._refresh_parent_view()
            for card in questions:
                self._advance(card["id"], card["value"])
        except Exception as exc:
            _log.warning("子对话 %s 的提问这一轮没处理成，下一轮再试：%s", self.sub_id, exc)

    def _refresh_parent_view(self) -> None:
        """主对话答题那一轮结束了：版本 +1，界面据此重读，看得到它说了什么。"""
        if not self.parent_run:
            return
        run = lg_client.get(f"/threads/{self.parent_tid}/runs/{self.parent_run}")
        if run.get("status") not in lg_client.ACTIVE_RUN:
            self.parent_run = None
            conversations.bump_rev(self.parent_tid)

    def _advance(self, ref: str, value: dict) -> None:
        with db.connect() as c:
            if mailbox.post(c, self.sub_id, "question", dispatch.question_body(value), ref):
                auto = decisions.auto_answer(*mailbox.question_limits(c, self.sub_id))
                if auto:
                    mailbox.post(c, self.sub_id, "answer", auto, ref)
            wants_wake, answered = mailbox.question_state(c, self.sub_id, ref)
        if answered:
            self._resume(ref)
        elif wants_wake:
            self.parent_run = child_reports.ask_parent(self.parent_tid, self.sub_id) or self.parent_run

    def _resume(self, ref: str) -> None:
        """带着答复（和期间补的话）从停住的地方起下一回合。已经送过的不再送。"""
        with db.connect() as c:
            answers = mailbox.take(c, self.sub_id, "answer", ref)
            notes = mailbox.take(c, self.sub_id, "amend") if answers else []
        if not answers:
            return
        try:
            lg_client.post(f"/threads/{self.child_tid}/runs", {
                "assistant_id": lg_client.ASSISTANT, "multitask_strategy": "reject",
                "config": {"configurable": {"subconversation_id": self.sub_id}},
                "command": {"resume": {ref: {"answer": answers[0][1], "notes": [body for _id, body in notes]}}}})
        except Exception:
            mailbox.put_back([mail_id for mail_id, _body in answers + notes])
            raise
        runctx.record_event_to(self.child_tid, "question_answered", text=answers[0][1][:200])
