"""孤儿数据的盘点与清理，由 tools/hub_cleanup.py 调用。盘点只读，清理用同一套判定。"""
import logging

from agent.common import lg_store, loop_events
from agent.threads.conversations import kept_threads, purge_threads


_log = logging.getLogger(__name__)
LIVE = "(select thread_id from conversations)"   # 现存的对话
ACTIVE_WINDOW = "10 minutes"                     # 刚有动静的线程可能是进行中的，不碰


def _count(c, sql: str, *args) -> int:
    return c.execute(sql, args or None).fetchone()[0]


def _dead_threads(c) -> list[str]:
    """有检查点或事件、但没被任何「留下的」行引用、最近也没动静的线程。"""
    in_checkpoints = set(lg_store.thread_ids(c))
    in_events = {r[0] for r in c.execute("select distinct thread_id from loop_events").fetchall()}
    recent = {r[0] for r in c.execute(
        f"select distinct thread_id from loop_events where ts > now() - interval '{ACTIVE_WINDOW}'").fetchall()}
    return sorted((in_checkpoints | in_events) - kept_threads(c, live_only=True) - recent - {loop_events.NO_THREAD})


def inventory(c) -> dict:
    """盘点（只读）。每类给出判定依据与条数；清理用同一套判定，不另起一份。"""
    orphan_tasks = c.execute(
        f"select id from agent_tasks where conversation_id is null or conversation_id not in {LIVE}").fetchall()
    orphan_subs = c.execute(
        f"select id, status from subconversations where parent_thread_id not in {LIVE}").fetchall()
    orphan_sub_ids = [r[0] for r in orphan_subs]
    return {
        "orphan_tasks": orphan_tasks,
        "orphan_task_events": _count(
            c, "select count(*) from agent_task_events where task_id = any(%s) or "
               "(task_id not in (select id from agent_tasks) and "
               " task_id not in (select id from subconversations))",
            [r[0] for r in orphan_tasks] + orphan_sub_ids),
        "orphan_subs": orphan_sub_ids,
        "orphan_subs_running": [sub_id for sub_id, status in orphan_subs if status == "running"],
        "dead_threads": _dead_threads(c),
        "kept": {"conversations": _count(c, "select count(*) from conversations"),
                 "tasks": _count(c, f"select count(*) from agent_tasks where conversation_id in {LIVE}"),
                 "subs": _count(c, f"select count(*) from subconversations where parent_thread_id in {LIVE}")},
    }


def counts(c) -> dict:
    """各表现有多少行；读不到的是 None。清理前后各取一次，对得上才算清对了。"""
    out = {}
    for t in ("conversations", "agent_tasks", "agent_task_events", "subconversations",
              "loop_events", *lg_store.TABLES):
        try:
            out[t] = c.execute(f"select count(*) from {t}").fetchone()[0]
        except Exception as exc:
            _log.warning("表 %s 数不了：%s", t, exc)
            out[t] = None
    return out


def purge_orphans(c, inv: dict | None = None) -> dict:
    """按 inventory 的判定删：孤儿任务（+事件）、父会话已不存在的子对话、
    无任何引用的线程 checkpoint 与事件日志。不碰现存对话/任务/队友/例行任务线程。"""
    inv = inv or inventory(c)
    done = {}
    t_ids = [r[0] for r in inv["orphan_tasks"]]
    sub_ids = inv["orphan_subs"]
    ids = list(dict.fromkeys(t_ids + sub_ids))
    if ids:
        done["agent_task_events"] = c.execute(
            "delete from agent_task_events where task_id = any(%s)", (ids,)).rowcount
    done["agent_task_events_orphan"] = c.execute(
        "delete from agent_task_events where task_id not in (select id from agent_tasks) "
        "and task_id not in (select id from subconversations)").rowcount
    if t_ids:
        done["agent_tasks"] = c.execute("delete from agent_tasks where id = any(%s)", (t_ids,)).rowcount
    if sub_ids:
        done["agent_tasks(sub)"] = c.execute("delete from agent_tasks where id = any(%s)", (sub_ids,)).rowcount
        done["subconversations"] = c.execute(
            f"delete from subconversations where id = any(%s) and parent_thread_id not in {LIVE}",
            (sub_ids,)).rowcount
    done["threads"] = purge_threads(c, inv["dead_threads"])
    return done
