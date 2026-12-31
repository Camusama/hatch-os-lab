"""对话：一条主对话、若干侧聊、定时任务写的对话。

  1. 一条主对话（main）；
  2. 侧聊（side）：用 + 新建，父指向主对话，但开局是一条全新的空白对话；
  3. 定时任务的对话（routine）：直接读 routines 表，只读、不可删。
"""
import logging
import re

from agent.clients import lg_client
from agent.common import db, lg_store
from agent.policy import card_decisions, grants


_log = logging.getLogger(__name__)
TITLE_MAX = 80
_CONV_COLS = "thread_id, kind, parent_thread_id, title, created_at"


def _conv_row(r):
    return {"thread_id": r[0], "kind": r[1], "parent_thread_id": r[2],
            "title": r[3], "created_at": r[4].isoformat()}


def ensure_main() -> dict:
    """主对话只有一条；没有就建（并发安全：唯一索引兜底）。"""
    with db.connect(autocommit=True) as c:
        row = c.execute(f"select {_CONV_COLS} from conversations "
                        "where kind='main'").fetchone()
        if row:
            return _conv_row(row)
        tid = lg_client.create_thread({"hub_kind": "main"}, timeout=30)
        c.execute("insert into conversations (thread_id, kind, title) "
                  "values (%s, 'main', '主对话') on conflict do nothing", (tid,))
        row = c.execute(f"select {_CONV_COLS} from conversations "
                        "where kind='main'").fetchone()
        return _conv_row(row)


def _reregister_thread(conv: dict):
    """副本的 thread 登记会丢（状态在 PG 里）；读到时补登记，幂等。"""
    meta = {"hub_kind": conv["kind"]}
    if conv.get("parent_thread_id"):
        meta["parent_thread_id"] = conv["parent_thread_id"]
    try:
        lg_client.ensure_thread(conv["thread_id"], meta, timeout=5)
    except Exception as exc:   # 列表照样能看，打开对话时还会再补
        _log.warning("线程 %s 没补上登记：%s", conv["thread_id"], exc)


ROUTINE_TITLES = {"daily-brief": "每日简报"}   # 左栏和设置页共用


def routine_conversations() -> list[dict]:
    """定时任务自己写的对话（每日简报）。直接读 routines 表，不进 conversations：
    那张表里的对话能删、能改名，还受主对话的派单护栏管，都会影响定时写入。"""
    with db.connect(autocommit=True) as c:
        rows = c.execute("select brief_thread_id, name from routines "
                         "where brief_thread_id is not null order by name").fetchall()
    return [{"thread_id": tid, "kind": "routine", "parent_thread_id": None,
             "title": ROUTINE_TITLES.get(name, name), "created_at": None}
            for tid, name in rows]


def list_conversations() -> dict:
    main = ensure_main()
    briefs = routine_conversations()
    with db.connect(autocommit=True) as c:
        rows = c.execute(f"select {_CONV_COLS} from conversations "
                         "where kind='side' order by created_at").fetchall()
    sides = [_conv_row(r) for r in rows]
    for conv in [main, *briefs, *sides]:
        _reregister_thread(conv)
    return {"main": main, "routines": briefs, "sides": sides}


def ensure_conversation(tid: str) -> dict | None:
    """打开一条对话前调用：确保编排服务里有这条线程（线程登记会因副本重启/清库丢失，
    而对话行与 checkpoint 在 PG 里）。返回对话行，外加还在跑的那几轮（active_runs，查不到是 None）：
    页面据此决定要不要接回，已经结束的再接一次，画面会停在那一轮结束时的样子。对话已不存在返回 None。"""
    with db.connect(autocommit=True) as c:
        row = c.execute(f"select {_CONV_COLS} from conversations where thread_id=%s",
                        (tid,)).fetchone()
    conv = _conv_row(row) if row else next(
        (r for r in routine_conversations() if r["thread_id"] == tid), None)
    if not conv:
        return None
    _reregister_thread(conv)
    try:
        return {**conv, "active_runs": lg_client.active_runs(tid)}
    except Exception as exc:
        _log.warning("线程 %s 有没有在跑的暂时查不到：%s", tid, exc)
        return {**conv, "active_runs": None}


def exists(tid: str) -> bool:
    """是不是界面上的对话（主对话或侧聊）。"""
    with db.connect() as c:
        return bool(c.execute("select 1 from conversations where thread_id=%s", (tid,)).fetchone())


def _next_side_title() -> str:
    """侧聊 N：取现有最大序号 +1（不再用条数+1，删过之后会撞出两个「侧聊 5」）。"""
    with db.connect(autocommit=True) as c:
        titles = [r[0] for r in c.execute(
            "select title from conversations where kind='side'").fetchall()]
    nums = [int(m.group(1)) for t in titles if (m := re.fullmatch(r"侧聊 (\d+)", t))]
    return f"侧聊 {max(nums, default=0) + 1}"


def create_side(title: str = "") -> dict:
    """+ 按钮：新建一条全新的空白侧聊，不从主对话继承任何消息。"""
    main = ensure_main()
    title = (title or "").strip()[:TITLE_MAX] or _next_side_title()
    tid = lg_client.create_thread({"hub_kind": "side", "parent_thread_id": main["thread_id"]}, timeout=30)
    with db.connect(autocommit=True) as c:
        c.execute("insert into conversations (thread_id, kind, parent_thread_id, title) "
                  "values (%s, 'side', %s, %s)", (tid, main["thread_id"], title))
        row = c.execute(f"select {_CONV_COLS} from conversations where thread_id=%s",
                        (tid,)).fetchone()
    return _conv_row(row)


class MainNotDeletable(Exception):
    pass


def _delete_loose_thread(c, tid: str) -> bool:
    """不是对话、也没有被任何登记引用的线程（直连接口留下的残留）：连记录一起清掉。
    子对话、队友、例行简报的线程不归这里删，返回 False。"""
    if not purge_threads(c, [tid]).get("checkpoints"):
        return False
    c.execute("delete from approval_levels where subject=%s", (f"thread:{tid}",))
    c.execute("delete from thread_compute where thread_id=%s", (tid,))
    grants.forget(c, [tid])
    _forget_thread(tid)
    return True


def _forget_thread(tid: str) -> None:
    try:
        lg_client.request("DELETE", f"/threads/{tid}", timeout=10)
    except Exception as exc:   # 线程已不在或副本暂不可达：记录已删，残留线程不再被列出
        _log.info("线程 %s 在编排服务里的登记没删成：%s", tid, exc)


def _delete_tasks(c, conversation_id: str, finished_subs: list[str]) -> None:
    """对话名下的任务登记，连同已结束的子对话的登记，一起删。"""
    c.execute("delete from agent_task_events where task_id in "
              "(select id from agent_tasks where conversation_id=%s)", (conversation_id,))
    c.execute("delete from agent_tasks where conversation_id=%s", (conversation_id,))
    if finished_subs:
        c.execute("delete from agent_task_events where task_id = any(%s)", (finished_subs,))
        c.execute("delete from agent_tasks where id = any(%s)", (finished_subs,))
        c.execute("delete from subconversations where id = any(%s)", (finished_subs,))


def delete_conversation(tid: str) -> bool:
    """删除一条侧聊。返回 False = 不存在；主对话抛 MainNotDeletable。

    语义：
      - 对话记录：conversations 行 + 该线程在编排服务里的消息/检查点一并删除；
      - 它名下的任务登记（agent_tasks 及其 agent_task_events）一并删除，
        右侧面板随之消失；不留孤儿行。
      - 它名下派出的子对话：已结束的连同其任务登记、线程 checkpoint 与事件日志一并删
        （队友线程、仍被别处引用的线程不动）；仍在跑的先置 cancel_requested，
        行留给监视环（约 3 秒内读到），它收尾后由 drop_leftover 清；
      - 同一时刻其它地方已把它删了 → 返回 False（调用方按「已不存在」处理）。
    """
    with db.connect() as c:   # 一个事务：要么全删，要么都在
        # 锁的顺序与 tasks.mirror 一致：先子对话、再对话。正在写进度的写完再删，
        # 之后来写的发现对话没了就不写，所以不会互相等死，也不会把删掉的任务又写回来
        subs = c.execute("select id, child_thread_id, status from subconversations "
                         "where parent_thread_id=%s order by id for update", (tid,)).fetchall()
        row = c.execute("select kind from conversations where thread_id=%s for update",
                        (tid,)).fetchone()
        if not row:
            return _delete_loose_thread(c, tid)
        if row[0] == "main":
            raise MainNotDeletable()
        running = [sub_id for sub_id, _thread, status in subs if status == "running"]
        finished = [(sub_id, thread) for sub_id, thread, status in subs if status != "running"]
        if running:
            c.execute("update subconversations set cancel_requested=true "
                      "where id = any(%s)", (running,))
        _delete_tasks(c, tid, [sub_id for sub_id, _thread in finished])
        c.execute("delete from conversations where thread_id=%s", (tid,))
        c.execute("delete from thread_compute where thread_id=%s", (tid,))
        grants.forget(c, [tid])
        c.execute("delete from queued_messages where thread_id=%s", (tid,))
        threads = [tid] + [thread for _id, thread in finished if thread]
        c.execute("delete from approval_levels where subject = any(%s)", ([f"thread:{t}" for t in threads],))
        gone = _purgeable(c, threads)
        purge_threads(c, gone)
    for t in gone:   # 编排服务里的登记也要清：留着的话，停在审批上的会让协调器以为还有人在等
        _forget_thread(t)
    return True


def drop_leftover(sub_id: str) -> None:
    """删对话时还在跑、被叫停的子对话收尾后调：父对话已经没了就连登记和记录一起清。"""
    with db.connect() as c:
        row = c.execute("select child_thread_id, parent_thread_id from subconversations s "
                        "where id=%s and cancel_requested and status <> 'running' "
                        "and not exists (select 1 from conversations v "
                        "where v.thread_id = s.parent_thread_id) for update", (sub_id,)).fetchone()
        if not row:
            return
        c.execute("delete from subconversations where id=%s", (sub_id,))
        gone = _purgeable(c, list(row))   # 收尾时又往父对话记过事件，一起清
        purge_threads(c, gone)
    for t in gone:
        _forget_thread(t)


def _purgeable(c, tids: list) -> list[str]:
    """去重、去空，再去掉还被引用的。"""
    keep = kept_threads(c)
    return [t for t in dict.fromkeys(tids) if t and t not in keep]


def kept_threads(c, live_only: bool = False) -> set[str]:
    """不许清的线程：现存对话、登记着的子对话、队友、例行简报。
    live_only：子对话只算父对话还在的那些（盘点孤儿时用）。"""
    subs = "select child_thread_id from subconversations"
    if live_only:
        subs += " where parent_thread_id in (select thread_id from conversations)"
    return {r[0] for r in c.execute(
        "select thread_id from conversations union select thread_id from teammates "
        f"union select brief_thread_id from routines union {subs}").fetchall() if r[0]}


def purge_threads(c, tids: list[str]) -> dict:
    """删这些线程的 checkpoint 与事件日志；仍被引用的线程一律跳过。"""
    todo = _purgeable(c, tids)
    if not todo:
        return {}
    card_decisions.forget(c, todo)
    return {**lg_store.purge(c, todo), "loop_events": c.execute(
        "delete from loop_events where thread_id = any(%s)", (todo,)).rowcount}


def rename_conversation(tid: str, title: str) -> dict | None:
    """改标题，空的不改。返回对话行；没有这条返回 None。"""
    with db.connect(autocommit=True) as c:
        c.execute("update conversations set title=coalesce(nullif(%s, ''), title) where thread_id=%s",
                  (title.strip()[:TITLE_MAX], tid))
        row = c.execute(f"select {_CONV_COLS} from conversations where thread_id=%s",
                        (tid,)).fetchone()
    return _conv_row(row) if row else None


def bump_rev(tid: str) -> None:
    """后台往这条对话写了东西（结果卡 / 一轮答复）：版本 +1，前端据此重读。"""
    with db.connect(autocommit=True) as c:
        c.execute("update conversations set rev=rev+1 where thread_id=%s", (tid,))


def running() -> list[str]:
    """此刻正在回复（或排队等着跑）的线程，左栏据此标「正在运行」。"""
    return sorted(lg_client.busy_threads())


def revs() -> dict[str, int]:
    """每条对话的版本号，变了前端就重读。定时任务的对话用最近一次成功的时间当版本号。"""
    with db.connect(autocommit=True) as c:
        return dict(c.execute(
            "select thread_id, rev from conversations where rev > 0 union all "
            "select brief_thread_id, extract(epoch from last_ok_at)::bigint from routines "
            "where brief_thread_id is not null and last_ok_at is not null").fetchall())
