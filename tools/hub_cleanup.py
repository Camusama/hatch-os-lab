#!/usr/bin/env python3
"""孤儿/残留数据盘点与清理（Supabase PG：conversations / subconversations / agent_tasks 及相关表）。

用法（在 agent-backend 的 venv 里跑，读 agent-backend/.env 的 DATABASE_URL）：
  agent-backend/.venv/bin/python tools/hub_cleanup.py            # 只盘点，不改库
  agent-backend/.venv/bin/python tools/hub_cleanup.py --apply    # 先备份被删行到 --backup 目录，再清理

判定规则全部在 agent/threads/maintenance.py 的 inventory()/purge_orphans()：
  - 孤儿任务：agent_tasks.conversation_id 为空或不在 conversations；
  - 孤儿子对话：subconversations.parent_thread_id 不在 conversations（含 probe-parent-thread 之类测试残留）；
  - 悬空事件：agent_task_events 指向上述任务/子对话，或指向已不存在的任务；
  - 无引用线程：checkpoint*/loop_events 里的 thread_id，既不是现存对话、仍保留的子对话线程、
    队友线程、例行任务简报线程，且最近 10 分钟没有事件（避免误伤进行中的线程）。
现存对话、它们名下的任务与子对话、队友与例行任务线程一概不动。
"""
import argparse
import datetime
import json
import pathlib

import use_backend  # noqa: F401  让下一行找得到 agent
from agent.common import db, lg_store
from agent.threads import maintenance


def backup(c, inv, dest: pathlib.Path):
    """把要删的行逐表写成 jsonl。"""
    dest.mkdir(parents=True, exist_ok=True)
    task_ids = [r[0] for r in inv["orphan_tasks"]] + inv["orphan_subs"]
    dead = inv["dead_threads"]
    queries = {
        "agent_tasks": ("select * from agent_tasks where id = any(%s)", (task_ids,)),
        "agent_task_events": ("select * from agent_task_events where task_id = any(%s)", (task_ids,)),
        "subconversations": ("select * from subconversations where id = any(%s)", (inv["orphan_subs"],)),
        "loop_events": ("select * from loop_events where thread_id = any(%s)", (dead,)),
        **{t: (f"select * from {t} where thread_id = any(%s)", (dead,)) for t in lg_store.TABLES},
    }
    for table, (sql, args) in queries.items():
        cursor = c.execute(sql, args)
        columns = [d.name for d in cursor.description]
        with open(dest / f"{table}.jsonl", "w") as f:
            for row in cursor.fetchall():
                f.write(json.dumps(dict(zip(columns, row)), ensure_ascii=False, default=_as_text) + "\n")


def _as_text(value):
    """json 不认识的类型：二进制写十六进制，其余（时间等）写成字符串。"""
    return value.hex() if isinstance(value, (bytes, memoryview)) else str(value)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup", default=str(pathlib.Path.home() / "hub-cleanup-backups"))
    args = ap.parse_args()
    with db.connect(autocommit=True) as c:
        before = maintenance.counts(c)
        inv = maintenance.inventory(c)
        print("== 清理前计数", json.dumps(before, ensure_ascii=False))
        print("== 盘点")
        print(f"  孤儿任务 agent_tasks            {len(inv['orphan_tasks'])}  {[r[0] for r in inv['orphan_tasks']]}")
        print(f"  悬空/孤儿任务事件               {inv['orphan_task_events']}")
        print(f"  孤儿子对话 subconversations     {len(inv['orphan_subs'])}（其中 running 假死 {len(inv['orphan_subs_running'])}: {inv['orphan_subs_running']}）")
        print(f"  无引用线程（checkpoint/事件）   {len(inv['dead_threads'])}")
        print(f"  保留：{inv['kept']}")
        if not args.apply:
            print("（只盘点；加 --apply 执行清理）")
            return
        dest = pathlib.Path(args.backup) / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup(c, inv, dest)
        print("== 备份已写入", dest)
        done = maintenance.purge_orphans(c, inv)
        print("== 删除条数", json.dumps(done, ensure_ascii=False))
        after = maintenance.counts(c)
        print("== 清理后计数", json.dumps(after, ensure_ascii=False))
        left = maintenance.inventory(c)
        print("== 清理后复盘点", {k: (len(v) if isinstance(v, list) else v) for k, v in left.items()})


if __name__ == "__main__":
    main()
