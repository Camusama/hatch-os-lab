#!/usr/bin/env python3
"""设置页线程列表的唯一事实源：Supabase 里 LangGraph 的 checkpoints 表。
用 agent-backend 的 venv 跑（需要 psycopg）；DSN 取 agent-backend/.env 的
DATABASE_URL，不打印、不回传。输出一行 JSON：线程 id、检查点数、各线程最近检查点。"""
import json, os, pathlib, re, sys

def dsn() -> str:
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    env = pathlib.Path(__file__).resolve().parents[1] / "agent-backend" / ".env"
    for line in env.read_text().splitlines():
        m = re.match(r"\s*DATABASE_URL\s*=\s*(.*)", line)
        if m:
            return m.group(1).strip().strip("\"'")
    raise SystemExit("no DATABASE_URL")

import psycopg
with psycopg.connect(dsn(), connect_timeout=8) as c:
    ids = [r[0] for r in c.execute(
        "select thread_id from checkpoints group by thread_id order by thread_id")]
    n = c.execute("select count(*) from checkpoints").fetchone()[0]
print(json.dumps({"threadIds": ids, "checkpoints": n, "source": "supabase"}))
