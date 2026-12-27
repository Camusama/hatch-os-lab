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
  GET  /hub/conversations            主对话（没有就建）+ 所有侧聊
  POST /hub/conversations/side       新建空白侧聊 {title?}（branch 参数已废弃、被忽略）
  PATCH /hub/conversations/{tid}     改标题
  DELETE /hub/conversations/{tid}    删侧聊；主对话不可删（409）。语义见 delete_conversation
  GET  /hub/tasks[?conversation=]    任务登记表快照
  GET  /hub/tasks/{id}/events        该任务的状态流转
  GET  /hub/tasks/stream             SSE：登记表一有变化就推完整快照
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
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
"""
_ready = False
_ready_lock = threading.Lock()


def _pg():
    import psycopg
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10,
                           autocommit=True)


def ensure_schema():
    global _ready
    if _ready:
        return
    with _ready_lock:
        if _ready:
            return
        with _pg() as c:
            c.execute("select pg_advisory_lock(7, 1)")
            try:
                for stmt in _SCHEMA.split(";"):
                    if stmt.strip():
                        c.execute(stmt)
            finally:
                c.execute("select pg_advisory_unlock(7, 1)")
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


def list_conversations() -> dict:
    main = ensure_main()
    with _pg() as c:
        rows = c.execute(f"select {_CONV_COLS} from conversations "
                         "where kind='side' order by created_at").fetchall()
    sides = [_conv_row(r) for r in rows]
    for conv in [main, *sides]:
        _reregister(conv)
    return {"main": main, "sides": sides}


def create_side(title: str = "", branch: bool = False) -> dict:
    """+ 按钮：新建一条全新的空白侧聊。

    不再从主对话继承任何消息（branch 参数仅为兼容旧调用方保留，被忽略）。
    """
    main = ensure_main()
    with _pg() as c:
        n = c.execute("select count(*) from conversations where kind='side'"
                      ).fetchone()[0]
    title = (title or "").strip()[:80] or f"侧聊 {n + 1}"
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
      - 已派出的子对话本身（subconversations 表与其线程）不动，也不强杀：
        它们只是不再出现在任务面板里（登记表只同步仍存在的对话名下的子对话）。
    """
    ensure_schema()
    with _pg() as c:
        row = c.execute("select kind from conversations where thread_id=%s",
                        (tid,)).fetchone()
        if not row:
            return False
        if row[0] == "main":
            raise MainNotDeletable()
        c.execute("delete from agent_task_events where task_id in "
                  "(select id from agent_tasks where conversation_id=%s)", (tid,))
        c.execute("delete from agent_tasks where conversation_id=%s", (tid,))
        c.execute("delete from conversations where thread_id=%s", (tid,))
    try:
        _http("DELETE", f"/threads/{tid}", timeout=10)
    except Exception:
        pass  # 线程已不在或副本暂不可达：记录已删，残留线程不再被列出
    return True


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


_FAIL = re.compile(r"^.{0,24}(失败|出错|拒绝|错误|不存在|error)", re.I | re.S)


def tracked(kind: str, title_fn):
    """给同步工具登记任务：进入 working，返回 done/failed，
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
                    bad = bool(_FAIL.search(text))
                    task_update(tid, "failed" if bad else "done",
                                "完成" if not bad else "失败", result=text)
                except Exception:
                    pass
            return out
        return inner
    return deco


_SUB_QUEUED = ("排队中",)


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
            "result_summary, progress, created_at, finished_at, cancel_requested "
            "from subconversations where parent_thread_id = any(%s) "
            "order by created_at desc limit 200", (list(convs),)).fetchall()
        for (sid, parent, child, agent, task, st, res, prog, created, fin, cancel) in subs:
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
            title = (f"[{agent}] " if agent else "") + task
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
                              "updated_at=now(), finished_at=%s where id=%s",
                              (new, prog, res, fin if new in TERMINAL else None, sid))
                elif new not in TERMINAL:
                    c.execute("update agent_tasks set progress=%s where id=%s "
                              "and progress is distinct from %s", (prog, sid, prog))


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

    async def tasks(req: Request):
        conv = req.query_params.get("conversation", "")
        return JSONResponse({"tasks": await _run(list_tasks, conv)})

    async def events(req: Request):
        return JSONResponse({"events": await _run(task_events, req.path_params["id"])})

    async def stream(req: Request):
        async def gen():
            last = None
            beat = 0
            while True:
                if await req.is_disconnected():
                    return
                try:
                    snap = await _run(list_tasks, "")
                    digest = hashlib.md5(json.dumps(
                        [(t["id"], t["status"], t["progress"], t["updated_at"])
                         for t in snap]).encode()).hexdigest()
                    if digest != last:
                        last = digest
                        yield {"event": "tasks", "data": json.dumps({"tasks": snap})}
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
        Route("/hub/conversations/{tid}", rename, methods=["PATCH"]),
        Route("/hub/conversations/{tid}", delete, methods=["DELETE"]),
        Route("/hub/tasks/stream", stream, methods=["GET"]),
        Route("/hub/tasks/{id}/events", events, methods=["GET"]),
        Route("/hub/tasks", tasks, methods=["GET"]),
    ])


app = _build_app()
