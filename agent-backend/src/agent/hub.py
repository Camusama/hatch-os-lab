"""对话与任务的统一模型（对照 MausBot 自己的交互模型）。

MausBot 的语义，原样照搬：
  1. 一条主对话（main）；
  2. 侧聊（side）：用 + 新建的对话，父指向主对话，但开局是一条全新的
     空白对话（不继承主对话的消息；需要背景时由用户在里面自己说）；
  3. 任务登记：凡是派出去的活（子对话 / peer / fork / worker），
     都在登记表里有一行，状态只有五种：
     queued / working / waiting_user / done / failed，
     每次状态变化记一条事件，完成后带结果。右侧面板读的就是这张表。

存储：同一个托管 PG（与 subconversations 同库），三张表
conversations / agent_tasks / agent_task_events，首次使用时自建。
子对话任务不另写一份：以 subconversations 行为准，每次读登记表时
同步（status 映射 + 是否在等用户审批），所以 spawn 路径与
_run_child 一行都不用改，也不会漏登。
peer / fork 这类同步工具由 graph.py 里的 @tracked 装饰器登记。

HTTP 接口（由 langgraph.json 的 http.app 挂在编排服务上，任一副本都能答）：
  GET  /hub/conversations            主对话（没有就建）+ 定时任务的对话 + 所有侧聊
  POST /hub/conversations/side       新建空白侧聊 {title?}（branch 参数已废弃、被忽略）
  PATCH /hub/conversations/{tid}     改标题
  DELETE /hub/conversations/{tid}    删侧聊；主对话不可删（409）。语义见 delete_conversation
  GET  /hub/tasks[?conversation=]    任务登记表快照
  GET  /hub/tasks/{id}/events        该任务的状态流转
  GET  /hub/tasks/{id}/progress      该任务的真实进度（第几步/当前在做什么/起止时间/步骤时间线）
  POST /hub/conversations/{tid}/ensure  打开对话前确保编排服务里有这条线程（修 thread not found）
  GET  /hub/conversations/{tid}/messages/{mid}/debug  该消息所属一轮的真实运行记录（只读，见 debug_view.py）
  POST /hub/tasks/{id}/approval      批准 / 拒绝子对话挂着的审批卡 {interrupt_id, decision}
  GET  /hub/arch                     架构状态：VM 睡醒 + 文件层连着没有（实况，见 cells.py）
  GET  /hub/arch/info                info 弹窗：镜像、容器、端口、路径，现查容器（见 archinfo.py）
  POST /hub/arch/vm/sleep            立刻让 VM 走正式休眠流程；有活在跑时 409
  GET  /hub/tasks/stream             SSE：登记表一有变化就推完整快照
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import ast
import json
import os
import re
import threading
import urllib.request
import uuid

STATUSES = ("queued", "working", "waiting_user", "done", "failed")
TERMINAL = ("done", "failed")
BASE = os.environ.get("SUBAGENT_BASE_URL", "http://localhost:2024")

_SCHEMA = """
create table if not exists conversations (
  thread_id text primary key,
  kind text not null check (kind in ('main','side')),
  parent_thread_id text,
  title text not null default '',
  created_at timestamptz not null default now()
);
create unique index if not exists conversations_one_main
  on conversations (kind) where kind = 'main';
create table if not exists agent_tasks (
  id text primary key,
  kind text not null,
  conversation_id text,
  title text not null default '',
  status text not null default 'queued',
  progress text,
  result text,
  ref_id text,
  waiting_key text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  finished_at timestamptz
);
create index if not exists agent_tasks_conv on agent_tasks (conversation_id, created_at desc);
create table if not exists agent_task_events (
  id bigserial primary key,
  task_id text not null,
  status text not null,
  note text,
  at timestamptz not null default now()
);
create index if not exists agent_task_events_task on agent_task_events (task_id, id);
alter table conversations add column if not exists rev bigint not null default 0;
alter table if exists subconversations add column if not exists reported_at timestamptz;
alter table if exists subconversations add column if not exists woke_at timestamptz;
"""
_ready = False
_ready_lock = threading.Lock()


def _pg():
    from agent import db
    return db.connect(autocommit=True)


def ensure_schema():
    global _ready
    if _ready:
        return
    with _ready_lock:
        if _ready:
            return
        with _pg() as c, c.transaction():
            c.execute("select pg_advisory_xact_lock(7, 1)")
            for stmt in _SCHEMA.split(";"):
                if stmt.strip():
                    c.execute(stmt)
        _ready = True


def _http(method, path, obj=None, timeout=30):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=None if obj is None else json.dumps(obj).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


# ---------------------------------------------------------------- 对话

def _conv_row(r):
    return {"thread_id": r[0], "kind": r[1], "parent_thread_id": r[2],
            "title": r[3], "created_at": r[4].isoformat()}


_CONV_COLS = "thread_id, kind, parent_thread_id, title, created_at"


def ensure_main() -> dict:
    """主对话只有一条；没有就建（并发安全：唯一索引兜底）。"""
    ensure_schema()
    with _pg() as c:
        row = c.execute(f"select {_CONV_COLS} from conversations "
                        "where kind='main'").fetchone()
        if row:
            return _conv_row(row)
        tid = _http("POST", "/threads", {"metadata": {
            "graph_id": "agent", "hub_kind": "main"}})["thread_id"]
        c.execute("insert into conversations (thread_id, kind, title) "
                  "values (%s, 'main', '主对话') on conflict do nothing", (tid,))
        row = c.execute(f"select {_CONV_COLS} from conversations "
                        "where kind='main'").fetchone()
        return _conv_row(row)


def _reregister(conv: dict):
    """副本的 thread 登记会丢（状态在 PG 里）；读到时补登记，幂等。"""
    meta = {"graph_id": "agent", "hub_kind": conv["kind"]}
    if conv.get("parent_thread_id"):
        meta["parent_thread_id"] = conv["parent_thread_id"]
    try:
        _http("POST", "/threads", {"thread_id": conv["thread_id"],
                                   "if_exists": "do_nothing", "metadata": meta},
              timeout=5)
    except Exception:
        pass


_ROUTINE_TITLES = {"daily-brief": "每日简报"}


def routine_conversations() -> list[dict]:
    """定时任务自己写的对话（每日简报）。直接读 routines 表，不进 conversations：
    那张表里的对话能删、能改名，还受主对话的派单护栏管，都会影响定时写入。"""
    with _pg() as c:
        rows = c.execute("select brief_thread_id, name from routines "
                         "where brief_thread_id is not null order by name").fetchall()
    return [{"thread_id": tid, "kind": "routine", "parent_thread_id": None,
             "title": _ROUTINE_TITLES.get(name, name), "created_at": None}
            for tid, name in rows]


def list_conversations() -> dict:
    main = ensure_main()
    routines = routine_conversations()
    with _pg() as c:
        rows = c.execute(f"select {_CONV_COLS} from conversations "
                         "where kind='side' order by created_at").fetchall()
    sides = [_conv_row(r) for r in rows]
    for conv in [main, *routines, *sides]:
        _reregister(conv)
    return {"main": main, "routines": routines, "sides": sides}


def ensure_conversation(tid: str) -> dict | None:
    """打开一条对话前调用：确保编排服务里有这条线程（线程登记会因副本重启/清库丢失，
    而对话行与 checkpoint 在 PG 里）。返回对话行；对话已不存在返回 None。"""
    ensure_schema()
    with _pg() as c:
        row = c.execute(f"select {_CONV_COLS} from conversations where thread_id=%s",
                        (tid,)).fetchone()
    conv = _conv_row(row) if row else next(
        (r for r in routine_conversations() if r["thread_id"] == tid), None)
    if conv:
        _reregister(conv)
    return conv


def _next_side_title() -> str:
    """侧聊 N：取现有最大序号 +1（不再用条数+1，删过之后会撞出两个「侧聊 5」）。"""
    with _pg() as c:
        titles = [r[0] for r in c.execute(
            "select title from conversations where kind='side'").fetchall()]
    nums = [int(m.group(1)) for t in titles if (m := re.fullmatch(r"侧聊 (\d+)", t))]
    return f"侧聊 {max(nums, default=0) + 1}"


def create_side(title: str = "", branch: bool = False) -> dict:
    """+ 按钮：新建一条全新的空白侧聊。

    不再从主对话继承任何消息（branch 参数仅为兼容旧调用方保留，被忽略）。
    """
    main = ensure_main()
    title = (title or "").strip()[:80] or _next_side_title()
    tid = _http("POST", "/threads", {"metadata": {
        "graph_id": "agent", "hub_kind": "side",
        "parent_thread_id": main["thread_id"]}})["thread_id"]
    with _pg() as c:
        c.execute("insert into conversations (thread_id, kind, parent_thread_id, title) "
                  "values (%s, 'side', %s, %s)", (tid, main["thread_id"], title))
        row = c.execute(f"select {_CONV_COLS} from conversations where thread_id=%s",
                        (tid,)).fetchone()
    return _conv_row(row)


class MainNotDeletable(Exception):
    pass


def delete_conversation(tid: str) -> bool:
    """删除一条侧聊。返回 False = 不存在；主对话抛 MainNotDeletable。

    语义：
      - 对话记录：conversations 行 + 该线程在编排服务里的消息/检查点一并删除；
      - 它名下的任务登记（agent_tasks 及其 agent_task_events）一并删除，
        右侧面板随之消失；不留孤儿行。
      - 它名下派出的子对话：已结束的连同其任务登记、线程 checkpoint 与事件日志一并删
        （队友线程、仍被别处引用的线程不动）；仍在跑的先置 cancel_requested，
        行留给监视环收尾，之后由 purge_orphans 清；
      - 同一时刻其它地方已把它删了 → 返回 False（调用方按「已不存在」处理）。
    """
    ensure_schema()
    with _pg() as c:
        row = c.execute("select kind from conversations where thread_id=%s",
                        (tid,)).fetchone()
        if not row:
            return False
        if row[0] == "main":
            raise MainNotDeletable()
        subs = c.execute("select id, child_thread_id, status from subconversations "
                         "where parent_thread_id=%s", (tid,)).fetchall()
        # 仍在跑的子对话：先请求叫停（监视环约 3 秒内读到），行留给它自己收尾，
        # 之后由 purge_orphans 清；已结束的当场连同任务登记一起删。
        running = [s_[0] for s_ in subs if s_[2] == "running"]
        if running:
            c.execute("update subconversations set cancel_requested=true "
                      "where id = any(%s)", (running,))
        done_ids = [s_[0] for s_ in subs if s_[2] != "running"]
        c.execute("delete from agent_task_events where task_id in "
                  "(select id from agent_tasks where conversation_id=%s)", (tid,))
        c.execute("delete from agent_tasks where conversation_id=%s", (tid,))
        if done_ids:
            c.execute("delete from agent_task_events where task_id = any(%s)", (done_ids,))
            c.execute("delete from agent_tasks where id = any(%s)", (done_ids,))
            c.execute("delete from subconversations where id = any(%s)", (done_ids,))
        c.execute("delete from conversations where thread_id=%s", (tid,))
        # 级联：线程自己的审批等级覆盖（approval_levels 的 thread:<id> 行）一并清掉
        c.execute("delete from approval_levels where subject = any(%s)",
                  ([f"thread:{t}" for t in [tid] + [s_[1] for s_ in subs
                    if s_[1] and s_[2] != "running"]],))
        _purge_threads(c, [tid] + [s_[1] for s_ in subs if s_[1] and s_[2] != "running"])
    try:
        _http("DELETE", f"/threads/{tid}", timeout=10)
    except Exception:
        pass  # 线程已不在或副本暂不可达：记录已删，残留线程不再被列出
    return True


def _referenced_threads(c) -> set[str]:
    """仍被引用、不许清的线程：现存对话、仍登记的子对话的线程、队友线程、例行任务简报线程。"""
    out: set[str] = set()
    for sql in ("select thread_id from conversations",
                "select child_thread_id from subconversations",
                "select thread_id from teammates",
                "select brief_thread_id from routines"):
        try:
            out |= {r[0] for r in c.execute(sql).fetchall() if r[0]}
        except Exception:
            pass  # 表不存在（全新库）
    return out


_THREAD_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints", "loop_events")


def _purge_threads(c, tids: list[str]) -> dict:
    """删这些线程的 checkpoint 与事件日志；仍被引用的线程一律跳过。"""
    keep = _referenced_threads(c)
    todo = [t for t in dict.fromkeys(tids) if t and t not in keep]
    counts = {}
    if not todo:
        return counts
    for t in _THREAD_TABLES:
        try:
            cur = c.execute(f"delete from {t} where thread_id = any(%s)", (todo,))
            counts[t] = cur.rowcount
        except Exception:
            counts[t] = 0
    return counts


def rename_conversation(tid: str, title: str) -> dict | None:
    ensure_schema()
    with _pg() as c:
        c.execute("update conversations set title=%s where thread_id=%s",
                  (title.strip()[:80], tid))
        row = c.execute(f"select {_CONV_COLS} from conversations where thread_id=%s",
                        (tid,)).fetchone()
    return _conv_row(row) if row else None


# ---------------------------------------------------------------- 任务登记

def _event(c, task_id, status, note=None):
    c.execute("insert into agent_task_events (task_id, status, note) values (%s,%s,%s)",
              (task_id, status, note))


def task_start(kind: str, title: str, conversation_id: str = "",
               ref_id: str = "", status: str = "working",
               waiting_key: str = "") -> str:
    """登记一个任务。同一审批（waiting_key）恢复重跑时续用原行，不新开。"""
    ensure_schema()
    with _pg() as c:
        if waiting_key:
            row = c.execute("select id from agent_tasks where waiting_key=%s and "
                            "status='waiting_user'", (waiting_key,)).fetchone()
            if row:
                _set(c, row[0], "working", "审批已处理，继续执行")
                return row[0]
        tid = f"{kind[:3]}-{uuid.uuid4().hex[:8]}"
        c.execute("insert into agent_tasks (id, kind, conversation_id, title, status, "
                  "ref_id, waiting_key) values (%s,%s,%s,%s,%s,%s,%s)",
                  (tid, kind, conversation_id or None, title[:300], status,
                   ref_id or None, waiting_key or None))
        _event(c, tid, status, "已登记")
        return tid


def _set(c, task_id, status, note=None, result=None, progress=None):
    row = c.execute("select status from agent_tasks where id=%s", (task_id,)).fetchone()
    if not row:
        return
    changed = row[0] != status
    c.execute("update agent_tasks set status=%s, updated_at=now(), "
              "progress=coalesce(%s, progress), result=coalesce(%s, result), "
              "finished_at=case when %s then now() else finished_at end "
              "where id=%s",
              (status, progress, result, status in TERMINAL, task_id))
    if changed:
        _event(c, task_id, status, note)


def task_update(task_id: str, status: str, note: str | None = None,
                result: str | None = None, progress: str | None = None):
    assert status in STATUSES
    with _pg() as c:
        _set(c, task_id, status, note, (result or "")[:4000] or None, progress)


def outcome(text: str, succeeded) -> tuple[str, str, str]:
    """工具返回了 ≠ 事办成了。返回 (状态, 流转备注, 面板上显示的结果)。
    succeeded(text) 由各工具自己给出；结构化拒绝一律不算完成。
    以前是在开头 24 个字里找「失败 / 拒绝」等字样、找不到就算完成，
    「{"denied": true…}」和「fork 被拒」都漏了过去。"""
    from agent import deny_ledger
    d = deny_ledger.parse_denied(text)
    if d:
        return "failed", "被拒绝，没有执行", deny_ledger.plain(d)
    return ("done", "完成", text) if succeeded(text) else ("failed", "失败", text)


def tracked(kind: str, title_fn, succeeded):
    """给同步工具登记任务：进入 working，返回后按 succeeded 判 done/failed，
    被 interrupt 打断 waiting_user，其它异常 failed。登记本身出错不影响工具。"""
    def deco(fn):
        @functools.wraps(fn)
        def inner(*a, **kw):
            tid = None
            try:
                try:
                    from langgraph.config import get_config
                    conv = get_config()["configurable"].get("thread_id", "")
                except Exception:
                    conv = ""
                title = title_fn(*a, **kw)
                key = hashlib.sha256(f"{conv}|{kind}|{title}".encode()).hexdigest()[:24]
                tid = task_start(kind, title, conv, waiting_key=key)
            except Exception:
                tid = None
            try:
                out = fn(*a, **kw)
            except BaseException as e:
                if tid:
                    try:
                        if type(e).__name__ == "GraphInterrupt":
                            task_update(tid, "waiting_user", "等用户审批")
                        else:
                            task_update(tid, "failed", "工具异常", result=str(e)[:500])
                    except Exception:
                        pass
                raise
            if tid:
                try:
                    text = out if isinstance(out, str) else str(out)
                    status, note, shown = outcome(text, succeeded)
                    task_update(tid, status, note, result=shown)
                except Exception:
                    pass
            return out
        return inner
    return deco


_SUB_QUEUED = ("排队中",)


def bump_rev(tid: str) -> None:
    """后台往这条对话写了东西（结果卡 / 合成答复）：版本 +1，前端据此重读。"""
    ensure_schema()
    with _pg() as c:
        c.execute("update conversations set rev=rev+1 where thread_id=%s", (tid,))


def revs() -> dict[str, int]:
    """每条对话的版本号，变了前端就重读。定时任务的对话用最近一次成功的时间当版本号。"""
    with _pg() as c:
        return dict(c.execute(
            "select thread_id, rev from conversations where rev > 0 union all "
            "select brief_thread_id, extract(epoch from last_ok_at)::bigint from routines "
            "where brief_thread_id is not null and last_ok_at is not null").fetchall())


def _child_approval(child_tid) -> dict | None:
    """子对话当前挂着的第一张审批卡：{interrupt_id, value}。"""
    st = _http("GET", f"/threads/{child_tid}/state", timeout=5)
    its = list(st.get("interrupts") or [])
    for t in st.get("tasks") or []:
        its += t.get("interrupts") or []
    if not its:
        return None
    return {"interrupt_id": its[0].get("id") or its[0].get("interrupt_id"),
            "value": its[0].get("value")}


def decide_task(task_id: str, interrupt_id: str, decision: str) -> tuple[dict, int]:
    """主人在任务面板里批准 / 拒绝一张子对话的审批卡，子对话从原处继续。
    interrupt_id 必须是当前这张卡：界面上看到的和实际批的不是同一张就拒绝。"""
    if decision not in ("approve", "reject"):
        return {"error": "decision 只能是 approve 或 reject"}, 400
    with _pg() as c:
        row = c.execute("select child_thread_id from subconversations "
                        "where id=%s and status='running'", (task_id,)).fetchone()
    if not row or not row[0]:
        return {"error": "任务不存在或已结束"}, 404
    card = _child_approval(row[0])
    if not card or card["interrupt_id"] != interrupt_id:
        return {"error": "这张审批卡已经处理过或换了内容，请看最新的"}, 409
    _http("POST", f"/threads/{row[0]}/runs", {
        "assistant_id": "agent", "multitask_strategy": "reject",
        "config": {"configurable": {"subconversation_id": task_id}},
        "command": {"resume": {interrupt_id: {"decision": decision}}}})
    return {"ok": True}, 200


def _interrupted(child_tid) -> bool:
    try:
        st = _http("GET", f"/threads/{child_tid}/state", timeout=5)
        return bool(st.get("interrupts") or any(
            t.get("interrupts") for t in (st.get("tasks") or [])))
    except Exception:
        return False


def sync_subconversations():
    """把 subconversations 行映射进登记表（以它为准），记录状态流转。"""
    ensure_schema()
    with _pg() as c:
        convs = {r[0] for r in c.execute("select thread_id from conversations").fetchall()}
        if not convs:
            return
        subs = c.execute(
            "select id, parent_thread_id, child_thread_id, agent_name, task, status, "
            "result_summary, progress, created_at, finished_at, cancel_requested, "
            "provenance->>'title' "
            "from subconversations where parent_thread_id = any(%s) "
            "order by created_at desc limit 200", (list(convs),)).fetchall()
        for (sid, parent, child, agent, task, st, res, prog, created, fin, cancel, name) in subs:
            row = c.execute("select status from agent_tasks where id=%s", (sid,)).fetchone()
            if st == "running":
                if prog is None or prog.startswith(_SUB_QUEUED):
                    new = "queued"
                elif child and _interrupted(child):
                    new = "waiting_user"
                else:
                    new = "working"
            elif st == "done":
                new = "done"
            else:  # failed / cancelled / 其它终态 → failed（面板只有五种状态）
                new = "failed"
            note = {"done": "子对话完成", "failed": "已叫停" if st == "cancelled" or cancel
                    else "子对话失败"}.get(new, prog)
            title = (f"[{agent}] " if agent else "") + (name or task)
            if not row:
                c.execute("insert into agent_tasks (id, kind, conversation_id, title, "
                          "status, progress, result, ref_id, created_at, finished_at) "
                          "values (%s,'subconversation',%s,%s,%s,%s,%s,%s,%s,%s)",
                          (sid, parent, title[:300], new, prog, res, child, created,
                           fin if new in TERMINAL else None))
                c.execute("insert into agent_task_events (task_id, status, note, at) "
                          "values (%s,%s,%s,%s)", (sid, "queued", "已登记", created))
                if new != "queued":
                    _event(c, sid, new, note)
            else:
                if row[0] != new:
                    _event(c, sid, new, note)
                    c.execute("update agent_tasks set status=%s, progress=%s, result=%s, "
                              "updated_at=now(), finished_at=%s, ref_id=coalesce(%s, ref_id) "
                              "where id=%s",
                              (new, prog, res, fin if new in TERMINAL else None, child, sid))
                elif new not in TERMINAL:
                    c.execute("update agent_tasks set progress=%s, ref_id=coalesce(%s, ref_id) "
                              "where id=%s and (progress is distinct from %s or "
                              "ref_id is distinct from coalesce(%s, ref_id))",
                              (prog, child, sid, prog, child))


# ---------------------------------------------------------------- 孤儿盘点 / 清理

def inventory(c) -> dict:
    """盘点（只读）。每类给出判定依据与条数；apply 用同一套判定，不另起一份。"""
    live = "(select thread_id from conversations)"
    one = lambda sql, *a: c.execute(sql, a or None).fetchone()[0]
    orphan_subs = c.execute(
        f"select id, child_thread_id from subconversations where parent_thread_id not in {live}"
    ).fetchall()
    orphan_sub_ids = [r[0] for r in orphan_subs]
    # 孤儿子对话的线程：仅当没有被「留下的」行引用时才清
    keep_after = {r[0] for r in c.execute("select thread_id from conversations").fetchall()}
    for sql in ("select thread_id from teammates", "select brief_thread_id from routines"):
        try:
            keep_after |= {r[0] for r in c.execute(sql).fetchall() if r[0]}
        except Exception:
            pass
    for (t,) in c.execute("select child_thread_id from subconversations "
                          f"where parent_thread_id in {live}").fetchall():
        keep_after.add(t)
    cp_threads = {r[0] for r in c.execute("select distinct thread_id from checkpoints").fetchall()}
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
              "checkpoints", "checkpoint_blobs", "checkpoint_writes", "loop_events"):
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
    done["threads"] = _purge_threads(c, inv["dead_threads"])
    return done


# ---------------------------------------------------------------- 任务进度（真实记录）

def _step_label(kind: str, p: dict) -> str:
    if kind == "run_started":
        return "开始处理：" + (p.get("input") or "")[:60]
    if kind == "step":
        return f"调用模型（上下文 {p.get('input_messages', '?')} 条消息）"
    if kind == "message":
        calls = p.get("tool_calls") or []
        if p.get("role") == "assistant":
            return ("模型决定调用：" + "、".join(calls)) if calls else "模型给出回复"
        return "收到消息"
    if kind == "tool_proposed":
        return f"执行工具 {p.get('tool')}：{(p.get('input') or '')[:80]}"
    if kind == "tool_gated":
        return f"闸门裁决 {p.get('action')}：{p.get('verdict')}"
    if kind == "tool_executed":
        return "工具返回" + ("" if p.get("ok", True) else "（失败）")
    if kind == "interrupted":
        return "等待审批"
    if kind == "resumed":
        return "审批已处理，继续"
    if kind == "compaction":
        return "折叠历史"
    if kind == "dispatch_required":
        return "主对话动手次数用完，要求派单"
    if kind == "step_limit":
        return "临近/触达步数上限"
    if kind == "run_finished":
        return {"succeeded": "已完成", "failed": "失败", "interrupted": "等审批中断",
                "step_limit": "触达步数上限"}.get(p.get("outcome"), "已结束")
    return kind


def _full_command(p: dict) -> str | None:
    """sandbox_exec 的完整命令。入参是字典的文本；旧记录截断过、解析不了，返回 None。"""
    if p.get("tool") != "sandbox_exec":
        return None
    try:
        return ast.literal_eval(p.get("input") or "")["command"]
    except (ValueError, SyntaxError, KeyError, TypeError):
        return None


def task_progress(task_id: str) -> dict | None:
    """进度来自后端真实记录：子对话读它线程上的 loop_events（run/step/tool 事件），
    其余任务读 agent_task_events。没有记录的字段返回 null，由前端如实显示「暂无」。"""
    import datetime as _dt
    ensure_schema()
    with _pg() as c:
        t = c.execute(f"select {_TASK_COLS} from agent_tasks where id=%s", (task_id,)).fetchone()
        if not t:
            return None
        task = _task_row(t)
        started = begin = t[8]
        finished = t[10]
        now = _dt.datetime.now(_dt.timezone.utc)
        out = {"task_id": task_id, "status": task["status"], "kind": task["kind"],
               "started_at": started.isoformat(),
               "finished_at": finished.isoformat() if finished else None,
               "now": now.isoformat(), "round": 0, "step": None, "step_limit": None,
               "current": None, "steps": [], "source": "task_events", "approval": None}
        child = None
        if task["kind"] == "subconversation":
            r = c.execute("select child_thread_id from subconversations where id=%s",
                          (task_id,)).fetchone()
            child = (r[0] if r else None) or task["ref_id"]
            if task["status"] == "queued":
                child = None   # 还没轮到：线程上现在跑的是同一队友的上一个任务
            elif child:        # 队友线程多个任务共用：从上一个任务结束处数起
                r = c.execute(
                    "select max(p.finished_at) from subconversations p join subconversations me "
                    "on me.child_thread_id=p.child_thread_id and p.created_at < me.created_at "
                    "where me.id=%s", (task_id,)).fetchone()
                begin = max(started, r[0]) if r and r[0] else started
        if child and task["status"] == "waiting_user":
            try:
                out["approval"] = _child_approval(child)
            except Exception:
                pass
        if child:
            until = (finished + _dt.timedelta(seconds=30)) if finished else now
            rows = c.execute(
                "select id, ts, kind, step, run_id, payload from loop_events "
                "where thread_id=%s and kind <> 'touched' and ts >= %s and ts <= %s order by id",
                (child, begin - _dt.timedelta(seconds=1 if begin == started else 0), until)).fetchall()
            if rows:
                out["source"] = "loop_events"
                tool_name = {}
                steps = []
                asking = False
                base = None   # 常驻队友的线程步数是历次累计的，只数本次任务用掉的
                for (_i, ts, kind, st, run_id, p) in rows:
                    if st is not None:
                        base = st - 1 if base is None else base
                        st = st - base
                    if kind == "tool_proposed":
                        tool_name[run_id] = p.get("tool")
                    label = _step_label(kind, p)
                    if kind == "tool_gated":
                        asking = p.get("verdict") == "ask"
                    elif kind in ("step", "tool_executed"):
                        asking = False
                    elif kind == "run_finished" and asking:
                        label = "停下等你审批"   # 挂在审批卡上的 run 也以 succeeded 收尾
                    if kind == "tool_executed" and tool_name.get(run_id):
                        label = f"工具 {tool_name[run_id]} 返回" + ("" if p.get("ok", True) else "（失败）")
                    if kind == "step":
                        out["round"] += 1
                        out["step"] = st
                        if p.get("limit"):
                            out["step_limit"] = p["limit"]
                    elif kind == "tool_proposed" and st is not None:
                        out["step"] = max(out["step"] or 0, st)
                    steps.append({"at": ts.isoformat(), "kind": kind, "step": st, "label": label,
                                  "command": _full_command(p) if kind == "tool_proposed" else None})
                out["steps"] = steps
                out["current"] = steps[-1]["label"]
                if task["status"] in TERMINAL:
                    out["current"] = "已结束：" + ("完成" if task["status"] == "done" else "失败")
        if out["source"] == "task_events":
            ev = c.execute("select status, note, at from agent_task_events where task_id=%s order by id",
                           (task_id,)).fetchall()
            out["steps"] = [{"at": e[2].isoformat(), "kind": "status", "step": None,
                             "label": (e[1] or e[0])} for e in ev]
            if task["status"] not in TERMINAL:
                out["current"] = task["progress"] or (out["steps"][-1]["label"] if out["steps"] else None)
            else:
                out["current"] = "已结束：" + ("完成" if task["status"] == "done" else "失败")
    return out


_TASK_COLS = ("id, kind, conversation_id, title, status, progress, result, ref_id, "
              "created_at, updated_at, finished_at")


def _task_row(r):
    return {"id": r[0], "kind": r[1], "conversation_id": r[2], "title": r[3],
            "status": r[4], "progress": r[5], "result": r[6], "ref_id": r[7],
            "created_at": r[8].isoformat(), "updated_at": r[9].isoformat(),
            "finished_at": r[10].isoformat() if r[10] else None}


def list_tasks(conversation: str = "", limit: int = 100) -> list[dict]:
    sync_subconversations()
    with _pg() as c:
        if conversation:
            rows = c.execute(f"select {_TASK_COLS} from agent_tasks where "
                             "conversation_id=%s order by created_at desc limit %s",
                             (conversation, limit)).fetchall()
        else:
            rows = c.execute(f"select {_TASK_COLS} from agent_tasks "
                             "where conversation_id in (select thread_id from conversations) "
                             "order by created_at desc limit %s", (limit,)).fetchall()
    return [_task_row(r) for r in rows]


def task_events(task_id: str) -> list[dict]:
    ensure_schema()
    with _pg() as c:
        rows = c.execute("select status, note, at from agent_task_events "
                         "where task_id=%s order by id", (task_id,)).fetchall()
    return [{"status": r[0], "note": r[1], "at": r[2].isoformat()} for r in rows]


# ---------------------------------------------------------------- HTTP

def _build_app():
    from sse_starlette.sse import EventSourceResponse
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def _run(fn, *a):
        return await asyncio.to_thread(fn, *a)

    async def conversations(req: Request):
        return JSONResponse(await _run(list_conversations))

    async def side(req: Request):
        try:
            body = await req.json()
        except Exception:
            body = {}
        out = await _run(create_side, body.get("title", ""))
        return JSONResponse(out)

    async def delete(req: Request):
        try:
            ok = await _run(delete_conversation, req.path_params["tid"])
        except MainNotDeletable:
            return JSONResponse({"error": "主对话不可删除"}, status_code=409)
        return JSONResponse({"deleted": True} if ok else {"error": "not found"},
                            status_code=200 if ok else 404)

    async def rename(req: Request):
        body = await req.json()
        out = await _run(rename_conversation, req.path_params["tid"],
                         body.get("title", ""))
        return JSONResponse(out or {"error": "not found"}, status_code=200 if out else 404)

    async def ensure(req: Request):
        out = await _run(ensure_conversation, req.path_params["tid"])
        return JSONResponse(out or {"error": "not found"}, status_code=200 if out else 404)

    async def debug(req: Request):
        from agent import debug_view
        out = await _run(debug_view.message_debug, req.path_params["tid"], req.path_params["mid"])
        return JSONResponse(out or {"error": "这条消息没有落进检查点，查不到运行记录"},
                            status_code=200 if out else 404)

    async def progress(req: Request):
        out = await _run(task_progress, req.path_params["id"])
        return JSONResponse(out or {"error": "not found"}, status_code=200 if out else 404)

    async def tasks(req: Request):
        conv = req.query_params.get("conversation", "")
        return JSONResponse({"tasks": await _run(list_tasks, conv)})

    async def approval(req: Request):
        body = await req.json()
        out, code = await _run(decide_task, req.path_params["id"],
                               str(body.get("interrupt_id", "")), body.get("decision", ""))
        return JSONResponse(out, status_code=code)

    async def events(req: Request):
        return JSONResponse({"events": await _run(task_events, req.path_params["id"])})

    async def engine(req: Request):
        from agent import engines, deny_ledger
        return JSONResponse({**engines.status(), "deny_fallback": deny_ledger.snapshot()})

    async def pace_state(req: Request):
        from agent import pace

        def read():
            with _pg() as c:
                c.execute(pace._STATE_SCHEMA)
                r = c.execute(
                    "select tier, extract(epoch from since)::float8, reason, intervals_ms, conditions, "
                    "last_wake_reason, extract(epoch from last_wake_at)::float8, wakes, switches, ticks, "
                    "extract(epoch from last_tick_at)::float8, history, holder, "
                    "extract(epoch from updated_at)::float8, extract(epoch from now())::float8 "
                    "from pace_state where id=1").fetchone()
            if not r:
                return {"tier": None, "note": "协调器尚未写入状态（无副本当选或刚启动）",
                        "intervals_ms": pace.intervals_ms()}
            return {"tier": r[0], "since": r[1], "reason": r[2], "intervals_ms": r[3],
                    "conditions": r[4], "last_wake_reason": r[5], "last_wake_at": r[6],
                    "wakes": r[7], "switches": r[8], "ticks": r[9], "last_tick_at": r[10],
                    "history": r[11], "coordinator": r[12], "state_updated_at": r[13],
                    "now": r[14], "busy_linger_s": pace.busy_linger_s(),
                    "sweep_min_s": pace.sweep_min_s(),
                    "rules": {"busy": "有 running 的子对话在干活，或刚有活动（余温内）",
                              "parked": "无在干活的子对话，但有线程挂在审批卡上等主人（24 小时内）",
                              "idle": "无运行/挂起的子对话且活动余温已过；新事件经 NOTIFY 唤醒回 busy"}}
        return JSONResponse(await _run(read))

    async def arch(req: Request):
        from agent import cells
        return JSONResponse(await _run(cells.arch_status))

    async def arch_info(req: Request):
        from agent import archinfo
        return JSONResponse(await _run(archinfo.info))

    async def vm_sleep(req: Request):
        from agent import cells
        out, code = await _run(cells.hibernate)
        return JSONResponse(out, status_code=code)

    async def stream(req: Request):
        async def gen():
            last = None
            beat = 0
            while True:
                if await req.is_disconnected():
                    return
                try:
                    snap = await _run(list_tasks, "")
                    rv = await _run(revs)
                    digest = hashlib.md5(json.dumps(
                        [(t["id"], t["status"], t["progress"], t["updated_at"])
                         for t in snap] + [sorted(rv.items())]).encode()).hexdigest()
                    if digest != last:
                        last = digest
                        yield {"event": "tasks", "data": json.dumps({"tasks": snap, "revs": rv})}
                    else:
                        beat += 1
                        if beat % 15 == 0:
                            yield {"event": "ping", "data": "{}"}
                except Exception as e:  # 库暂时不可达：告知前端，下一轮再试
                    yield {"event": "error", "data": json.dumps({"error": str(e)[:200]})}
                await asyncio.sleep(1.0)
        return EventSourceResponse(gen(), headers={"Cache-Control": "no-cache"})

    return Starlette(routes=[
        Route("/hub/conversations", conversations, methods=["GET"]),
        Route("/hub/conversations/side", side, methods=["POST"]),
        Route("/hub/conversations/{tid}/ensure", ensure, methods=["POST"]),
        Route("/hub/conversations/{tid}/messages/{mid}/debug", debug, methods=["GET"]),
        Route("/hub/tasks/{id}/progress", progress, methods=["GET"]),
        Route("/hub/conversations/{tid}", rename, methods=["PATCH"]),
        Route("/hub/conversations/{tid}", delete, methods=["DELETE"]),
        Route("/hub/tasks/stream", stream, methods=["GET"]),
        Route("/hub/tasks/{id}/approval", approval, methods=["POST"]),
        Route("/hub/tasks/{id}/events", events, methods=["GET"]),
        Route("/hub/tasks", tasks, methods=["GET"]),
        Route("/hub/engine", engine, methods=["GET"]),
        Route("/hub/pace", pace_state, methods=["GET"]),
        Route("/hub/arch", arch, methods=["GET"]),
        Route("/hub/arch/info", arch_info, methods=["GET"]),
        Route("/hub/arch/vm/sleep", vm_sleep, methods=["POST"]),
    ])


app = _build_app()
