"""孤儿数据的盘点与清理，由 tools/hub_cleanup.py 调用。盘点只读，清理用同一套判定。"""
from agent import lg_store
from agent.conversations import kept_threads, purge_threads


def inventory(c) -> dict:
    """盘点（只读）。每类给出判定依据与条数；apply 用同一套判定，不另起一份。"""
    live = "(select thread_id from conversations)"
    one = lambda sql, *a: c.execute(sql, a or None).fetchone()[0]
    orphan_subs = c.execute(
        f"select id, child_thread_id from subconversations where parent_thread_id not in {live}"
    ).fetchall()
    orphan_sub_ids = [r[0] for r in orphan_subs]
    # 孤儿子对话的线程：仅当没有被「留下的」行引用时才清
    keep_after = kept_threads(c, live_only=True)
    cp_threads = set(lg_store.thread_ids(c))
    ev_threads = {r[0] for r in c.execute("select distinct thread_id from loop_events").fetchall()}
    recent = {r[0] for r in c.execute(
        "select distinct thread_id from loop_events where ts > now() - interval '10 minutes'"
    ).fetchall()}  # 刚有动静的线程可能是进行中的，不碰
    dead_threads = sorted((cp_threads | ev_threads) - keep_after - recent - {"-"})
    return {
        "orphan_tasks": c.execute(
            f"select id from agent_tasks where conversation_id is null or conversation_id not in {live}"
        ).fetchall(),
        "orphan_task_events": one(
            "select count(*) from agent_task_events where task_id = any(%s) or "
            "(task_id not in (select id from agent_tasks) and "
            " task_id not in (select id from subconversations))",
            [r[0] for r in c.execute(
                f"select id from agent_tasks where conversation_id is null or conversation_id not in {live}"
            ).fetchall()] + orphan_sub_ids),
        "orphan_subs": orphan_sub_ids,
        "orphan_subs_running": [r[0] for r in c.execute(
            f"select id from subconversations where parent_thread_id not in {live} and status='running'"
        ).fetchall()],
        "dead_threads": dead_threads,
        "kept": {"conversations": one("select count(*) from conversations"),
                 "tasks": one(f"select count(*) from agent_tasks where conversation_id in {live}"),
                 "subs": one(f"select count(*) from subconversations where parent_thread_id in {live}")},
    }


def counts(c) -> dict:
    out = {}
    for t in ("conversations", "agent_tasks", "agent_task_events", "subconversations",
              "loop_events", *lg_store.TABLES):
        try:
            out[t] = c.execute(f"select count(*) from {t}").fetchone()[0]
        except Exception:
            out[t] = None
    return out


def purge_orphans(c, inv: dict | None = None) -> dict:
    """按 inventory 的判定删：孤儿任务（+事件）、父会话已不存在的子对话、
    无任何引用的线程 checkpoint 与事件日志。不碰现存对话/任务/队友/例行任务线程。"""
    inv = inv or inventory(c)
    live = "(select thread_id from conversations)"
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
            f"delete from subconversations where id = any(%s) and parent_thread_id not in {live}",
            (sub_ids,)).rowcount
    done["threads"] = purge_threads(c, inv["dead_threads"])
    return done
