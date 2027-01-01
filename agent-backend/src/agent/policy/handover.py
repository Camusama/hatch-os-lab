"""把主人定的规矩交给装在别处的那套 HatchOS：它里面的审批那一关也要照办，不能只靠这边这一道。

等级每次整份带过去，所以在设置里改了，下一件事就按新的来。批准只带这一次的：那边核销完就没了。
读不到就抛，调用方不做。"""
from agent.common import db, runctx
from agent.policy import approval
from integrations.hatchos import rules


def write(action: str = "", payload: dict | None = None) -> None:
    """action 和 payload 是这次要做的事；主人批过它，就把这张批文也带上。"""
    with db.connect() as c:
        levels = dict(c.execute("select subject, level from approval_levels "
                                "where subject = 'default' or left(subject, 7) = 'caller:'").fetchall())
    # 在那台机器自己看来，它的沙箱就是 main
    grant = approval.digest(approval.action_content(action, payload or {})) if action and runctx.approval_id() else None
    rules.carried.set({"levels": levels, "grant": grant})
