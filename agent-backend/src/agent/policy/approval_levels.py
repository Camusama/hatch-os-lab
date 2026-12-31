"""审批等级的读写（设置页「权限 → 审批等级」与 tools/approval_levels.py 共用）。

放宽只有这一个入口，由主人在界面上操作；助手自己的工具走 policy/gate.py 的 tighten，只能改严。
没有缓存：闸门每次现查同一张表，改完下一次动作就生效。
"""
import re

from agent.common import db, lg_store
from agent.policy import approval

_SUBJECT = re.compile(r"default|thread:[0-9A-Za-z_-]{1,80}")


def snapshot() -> dict:
    with db.connect(autocommit=True) as c:
        rows = dict(c.execute("select subject, level from approval_levels").fetchall())
        threads = lg_store.thread_ids(c)
    return {"ok": True, "levels": list(approval.LEVELS),
            "default": rows.get("default", approval.DEFAULT_LEVEL),
            "overrides": {k[7:]: v for k, v in rows.items() if k.startswith("thread:")},
            "threadIds": threads, "source": "supabase"}


def change(subject: str, level: str | None) -> dict:
    """level 为 None = 清掉覆盖、跟随默认。参数不对抛 ValueError。"""
    if not _SUBJECT.fullmatch(subject or ""):
        raise ValueError("bad subject")
    if level is None and subject == "default":
        raise ValueError("default cannot be deleted")
    if level is not None and level not in approval.LEVELS:
        raise ValueError("level must be one of " + "/".join(approval.LEVELS))
    with db.connect(autocommit=True) as c:
        if level is None:
            c.execute("delete from approval_levels where subject=%s", (subject,))
        else:
            c.execute("insert into approval_levels (subject, level) values (%s,%s) "
                      "on conflict (subject) do update set level=excluded.level", (subject, level))
    return snapshot()
