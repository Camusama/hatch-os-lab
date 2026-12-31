"""派出去的子对话的登记表（subconversations）。哪些文件可以写这张表，见 tests/layers_tests.py 的 WRITERS。

每次改动都在同一个事务里映射进任务登记表（tasks.mirror），面板只读那张表。
怎么派在 spawning.py，怎么跑在 subagents/runner.py，结果怎么送回在 child_reports.py。
"""
import json

from agent.common import db
from agent.policy.decisions import SpawnFacts
from agent.threads import tasks

STALL_MINUTES = 15   # 这么久没有心跳就判执行端已消失


def update(c, sub_id: str, waiting: bool = False, **cols) -> None:
    """改登记行；带 status 就是落终态。每次都算一次心跳。"""
    if cols.get("status"):
        c.execute("update subconversations set finished_at=now() where id=%s", (sub_id,))
    c.execute("update subconversations set tick_at=now()" + "".join(f", {k}=%s" for k in cols)
              + " where id=%s", (*cols.values(), sub_id))
    tasks.mirror(c, sub_id, waiting)


def register(c, sub_id: str, *, parent: str, child_thread: str | None, agent: str | None, task: str,
             reply: str, wake: bool, level: str, provenance: dict, sandbox_env: str | None) -> None:
    """登记一次派发。created_at 用拿到锁之后的时钟，常驻 thread 的排队顺序靠它；
    tick_at 从登记起就有值，副本此刻死掉也能被协调器判停滞。"""
    c.execute("insert into subconversations "
              "(id, parent_thread_id, child_thread_id, agent_name, task, status, reply, wake_parent, level, "
              "provenance, sandbox_env, created_at, tick_at) values (%s, %s, %s, %s, %s, "
              "'running', %s, %s, %s, %s, %s, clock_timestamp(), now())",
              (sub_id, parent, child_thread, agent, task, reply, wake, level, json.dumps(provenance), sandbox_env))
    tasks.mirror(c, sub_id)


def spawn_facts(c, parent: str, task_sha: str) -> SpawnFacts:
    """「能不能派」要看的事实，裁决在 decisions.spawn_refusal。"""
    def value(sql, *args):
        return (c.execute(sql, args).fetchone() or (None,))[0]
    return SpawnFacts(
        duplicate=value("select id from subconversations where parent_thread_id=%s and status='running' "
                        "and provenance->>'task_sha256'=%s order by created_at limit 1", parent, task_sha),
        looped=value("select o.id from subconversations me join subconversations o "
                     "on o.parent_thread_id = me.parent_thread_id where me.child_thread_id=%s "
                     "and o.status='running' and o.provenance->>'task_sha256'=%s limit 1", parent, task_sha),
        is_child=bool(value("select 1 from subconversations where child_thread_id=%s limit 1", parent)),
        running=value("select count(*) from subconversations where parent_thread_id=%s and status='running'", parent))


def require_wake(c, sub_id: str) -> None:
    """改成做完送回并唤醒。原来不是这一档的，单独算一批：它那一轮派出的可能早就唤醒过了。"""
    c.execute("update subconversations set provenance=case when reply='resume' then provenance "
              "else jsonb_set(provenance, '{batch}', to_jsonb(id)) end, reply='resume', wake_parent=true "
              "where id=%s", (sub_id,))


def ended(parent: str, sub_id: str) -> tuple | None:
    """要接着派的那个：(状态, 它的线程, agent, 沙箱环境)。不是这条对话派出的返回 None。"""
    with db.connect() as c:
        return c.execute("select status, child_thread_id, coalesce(agent_name, ''), coalesce(sandbox_env, '') "
                         "from subconversations where id=%s and parent_thread_id=%s", (sub_id, parent)).fetchone()


def ids_of(c, parent: str) -> list[str]:
    """这条对话派出去的任务。"""
    return [r[0] for r in c.execute("select id from subconversations where parent_thread_id=%s", (parent,)).fetchall()]


def lock(c, sub_id: str) -> None:
    """锁住登记行直到事务结束：收尾和补话不会互相错过。"""
    c.execute("select 1 from subconversations where id=%s for update", (sub_id,))


def cancel_requested(c, sub_id: str) -> bool | None:
    """登记行已经不在了返回 None。"""
    row = c.execute("select cancel_requested from subconversations where id=%s", (sub_id,)).fetchone()
    return row[0] if row else None


def running_before(c, sub_id: str, thread: str) -> str | None:
    """同一条常驻 thread 上，比它先登记、还没跑完的那个。"""
    row = c.execute("select id from subconversations where child_thread_id=%s "
                    "and status='running' and created_at < "
                    "(select created_at from subconversations where id=%s) "
                    "order by created_at limit 1", (thread, sub_id)).fetchone()
    return row[0] if row else None


def agent_and_env(sub_id: str) -> tuple[str, str]:
    """(帮手, 命令在哪个环境跑)。环境是 fork-<id>，或派出时定下的算力端 host / cloud；空 = 主沙箱。"""
    with db.connect() as c:
        agent, env = c.execute("select agent_name, coalesce(sandbox_env, provenance->>'compute') from subconversations "
                               "where id=%s", (sub_id,)).fetchone() or ("", "")
    return agent or "", env or ""


def request_stop(sub_id: str) -> str | None:
    """叫停。返回它此刻的状态（只有 running 才真的发出叫停）；没有这个子对话返回 None。"""
    with db.connect() as c:
        row = c.execute("select status from subconversations where id=%s", (sub_id,)).fetchone()
        if row and row[0] == "running":
            c.execute("update subconversations set cancel_requested=true where id=%s", (sub_id,))
    return row[0] if row else None


def recent(parent: str) -> list[tuple]:
    """[(id, agent, 任务, 状态, 结果, 进度, 存档路径, 距上次心跳秒数, 在等答复的问题, 汇报未读)]，新的在前。
    最近 10 条，加上更早但汇报还没读的。"""
    with db.connect() as c:
        return c.execute(
            "with mine as (select s.*, row_number() over (order by created_at desc) as nth, "
            "exists (select 1 from dispatch_mail m where m.sub_id=s.id and m.kind='report' "
            "and m.read_at is null) as unread, (select q.body from dispatch_mail q where q.sub_id=s.id "
            "and q.kind='question' and s.status='running' and not exists (select 1 from dispatch_mail a "
            "where a.sub_id=q.sub_id and a.kind='answer' and a.ref=q.ref) order by q.id limit 1) as question "
            "from subconversations s where parent_thread_id=%s) "
            "select id, agent_name, task, status, result_summary, progress, result_path, "
            "extract(epoch from (now() - tick_at))::int, question, unread "
            "from mine where nth <= 10 or unread order by nth", (parent,)).fetchall()


def mark_stalled(c) -> list[tuple]:
    """把太久没心跳的标成 stalled，返回 [(id, 父对话, agent, 任务, 结果说明)]。"""
    stalled = c.execute(
        "update subconversations set status='stalled', "
        "result_summary=coalesce(result_summary, "
        f"'协调器判定：超过 {STALL_MINUTES} 分钟无心跳，执行端可能已消失。') "
        "where status='running' and tick_at is not null "
        f"and tick_at < now() - interval '{STALL_MINUTES} minutes' "
        "returning id, parent_thread_id, agent_name, task, result_summary").fetchall()
    for sub_id, *_rest in stalled:
        tasks.mirror(c, sub_id)
    return stalled
