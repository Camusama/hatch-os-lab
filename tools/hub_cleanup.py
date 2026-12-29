#!/usr/bin/env python3
"""孤儿/残留数据盘点与清理（Supabase PG：conversations / subconversations / agent_tasks 及相关表）。

用法（在 agent-backend 的 venv 里跑，读 agent-backend/.env 的 DATABASE_URL）：
  agent-backend/.venv/bin/python tools/hub_cleanup.py            # 只盘点，不改库
  agent-backend/.venv/bin/python tools/hub_cleanup.py --apply    # 先备份被删行到 --backup 目录，再清理

判定规则全部在 agent/hub.py 的 inventory()/purge_orphans()：
  - 孤儿任务：agent_tasks.conversation_id 为空或不在 conversations；
  - 孤儿子对话：subconversations.parent_thread_id 不在 conversations（含 probe-parent-thread 之类测试残留）；
  - 悬空事件：agent_task_events 指向上述任务/子对话，或指向已不存在的任务；
  - 无引用线程：checkpoint*/loop_events 里的 thread_id，既不是现存对话、仍保留的子对话线程、
    队友线程、例行任务简报线程，且最近 10 分钟没有事件（避免误伤进行中的线程）。
现存对话、它们名下的任务与子对话、队友与例行任务线程一概不动。
"""
import argparse, datetime, json, os, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent-backend" / "src"))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / "agent-backend" / ".env")
from agent import db, hub  # noqa: E402


def backup(c, inv, dest: pathlib.Path):
    dest.mkdir(parents=True, exist_ok=True)
    ids = [r[0] for r in inv["orphan_tasks"]] + inv["orphan_subs"]
    dead = inv["dead_threads"]
    q = {
        "agent_tasks": ("select * from agent_tasks where id = any(%s)", (ids,)),
        "agent_task_events": ("select * from agent_task_events where task_id = any(%s)", (ids,)),
        "subconversations": ("select * from subconversations where id = any(%s)", (inv["orphan_subs"],)),
        "loop_events": ("select * from loop_events where thread_id = any(%s)", (dead,)),
        "checkpoints": ("select * from checkpoints where thread_id = any(%s)", (dead,)),
        "checkpoint_writes": ("select * from checkpoint_writes where thread_id = any(%s)", (dead,)),
        "checkpoint_blobs": ("select * from checkpoint_blobs where thread_id = any(%s)", (dead,)),
    }
    for name, (sql, args) in q.items():
        cur = c.execute(sql, args)
        cols = [d.name for d in cur.description]
        with open(dest / f"{name}.jsonl", "w") as f:
            for row in cur.fetchall():
                f.write(json.dumps(dict(zip(cols, row)), ensure_ascii=False, default=
                                   lambda o: o.hex() if isinstance(o, (bytes, memoryview)) else str(o)) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup", default=str(pathlib.Path.home() / "hub-cleanup-backups"))
    a = ap.parse_args()
    with db.connect(autocommit=True) as c:
        before = hub.counts(c)
        inv = hub.inventory(c)
        print("== 清理前计数", json.dumps(before, ensure_ascii=False))
        print("== 盘点")
        print(f"  孤儿任务 agent_tasks            {len(inv['orphan_tasks'])}  {[r[0] for r in inv['orphan_tasks']]}")
        print(f"  悬空/孤儿任务事件               {inv['orphan_task_events']}")
        print(f"  孤儿子对话 subconversations     {len(inv['orphan_subs'])}（其中 running 假死 {len(inv['orphan_subs_running'])}: {inv['orphan_subs_running']}）")
        print(f"  无引用线程（checkpoint/事件）   {len(inv['dead_threads'])}")
        print(f"  保留：{inv['kept']}")
        if not a.apply:
            print("（只盘点；加 --apply 执行清理）")
            return
        dest = pathlib.Path(a.backup) / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup(c, inv, dest)
        print("== 备份已写入", dest)
        done = hub.purge_orphans(c, inv)
        print("== 删除条数", json.dumps(done, ensure_ascii=False))
        after = hub.counts(c)
        print("== 清理后计数", json.dumps(after, ensure_ascii=False))
        left = hub.inventory(c)
        print("== 清理后复盘点", {k: (len(v) if isinstance(v, list) else v) for k, v in left.items()})


main()
