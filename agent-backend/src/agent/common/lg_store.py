"""LangGraph 自己的检查点表（checkpoints / checkpoint_writes / checkpoint_blobs）。

这几张表的结构归 langgraph-checkpoint-postgres 管，升级时可能变。直接读写它们的 SQL
全在这一个文件里，别处一律调这里的函数；升级后跑 tests/run_db.sh 就能知道坏没坏。
"""
import json

TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")
SIGNALS = ("__interrupt__", "__resume__", "__error__")
_NULL_TASK = "00000000-0000-0000-0000-000000000000"


def thread_ids(c) -> list[str]:
    """有检查点的全部线程，最近动过的在前。"""
    return [r[0] for r in c.execute(
        "select thread_id from checkpoints group by thread_id order by max(checkpoint_id) desc").fetchall()]


def total(c) -> int:
    return c.execute("select count(*) from checkpoints").fetchone()[0]


def purge(c, tids: list[str]) -> dict[str, int]:
    return {t: c.execute(f"delete from {t} where thread_id = any(%s)", (tids,)).rowcount for t in TABLES}


def last_checkpoint_of_writer(c, tid: str, mid: str) -> str | None:
    """写入这条消息的那个 run 的最后一个检查点。"""
    row = c.execute(
        "select k.checkpoint_id from checkpoints k where k.thread_id=%s and k.checkpoint_ns='' "
        "and k.metadata->>'run_id' in (select p.metadata->>'run_id' from checkpoint_writes w "
        "  join checkpoints p using (thread_id, checkpoint_ns, checkpoint_id) "
        "  where w.thread_id=%s and w.channel='messages' "
        "  and position(convert_to(%s,'UTF8') in w.blob) > 0) "
        "order by k.checkpoint_id desc limit 1", (tid, tid, mid)).fetchone()
    return row[0] if row else None


def runs_of_messages(c, tid: str, message_ids: list[str]) -> list[str]:
    """产生这些消息的 run。写入挂在「上一个」检查点上，所以续跑的 run 要看它的下一个检查点。"""
    return [r[0] for r in c.execute(
        "with hit as (select distinct w.checkpoint_id from checkpoint_writes w "
        "  where w.thread_id=%s and w.checkpoint_ns='' and w.channel='messages' and exists "
        "  (select 1 from unnest(%s::text[]) x where position(convert_to(x,'UTF8') in w.blob) > 0)) "
        "select k.metadata->>'run_id' r, min(k.checkpoint_id) from checkpoints k "
        "where k.thread_id=%s and k.checkpoint_ns='' and k.metadata->>'run_id' is not null and ("
        "  k.checkpoint_id in (select checkpoint_id from hit) or "
        "  (k.parent_checkpoint_id in (select checkpoint_id from hit) and k.metadata->>'source'='loop')) "
        "group by 1 order by 2", (tid, message_ids, tid)).fetchall()]


def of_runs(c, tid: str, runs: list[str]) -> list[tuple]:
    """[(checkpoint_id, parent_checkpoint_id, ts, metadata)]，按先后。"""
    return c.execute(
        "select checkpoint_id, parent_checkpoint_id, checkpoint->>'ts', metadata from checkpoints "
        "where thread_id=%s and checkpoint_ns='' and metadata->>'run_id' = any(%s) "
        "order by checkpoint_id", (tid, runs)).fetchall()


def _jsonable(v):
    return json.loads(json.dumps(v, ensure_ascii=False, default=lambda o: (
        o.model_dump() if hasattr(o, "model_dump") else getattr(o, "__dict__", None) or str(o))))


def signals(c, tid: str, checkpoint_ids: list[str]) -> list[dict]:
    """审批卡（interrupt）、主人的决定（resume）、节点报错（error）的原文。"""
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    serde = JsonPlusSerializer()
    rows = c.execute(
        "select checkpoint_id, task_id, channel, type, blob from checkpoint_writes "
        "where thread_id=%s and checkpoint_ns='' and checkpoint_id = any(%s) "
        "and channel = any(%s) order by checkpoint_id, idx",
        (tid, checkpoint_ids, list(SIGNALS))).fetchall()
    # 同一个决定平台写两份：全局一份（空任务号）、任务一份；有任务那份就不重复列
    owned = {r[0] for r in rows if r[2] == "__resume__" and r[1] != _NULL_TASK}
    out = []
    for cid, task, ch, typ, blob in rows:
        if ch == "__resume__" and task == _NULL_TASK and cid in owned:
            continue
        try:
            val = _jsonable(serde.loads_typed((typ, bytes(blob))))
        except Exception as e:
            val = f"（无法解码：{type(e).__name__}）"
        out.append({"kind": ch.strip("_"), "checkpoint_id": cid, "task_id": task, "value": val})
    return sorted(out, key=lambda x: (x["checkpoint_id"], x["kind"] == "resume"))
