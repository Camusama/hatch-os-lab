#!/usr/bin/env python3
"""设置页「审批等级」的后端：读写 Supabase 的 approval_levels 表。
用法：approval_levels.py list | set <subject> <level> | delete <subject>
subject 只认 'default' 或 'thread:<id>'；level 取 agent-backend graph.py 里
LEVELS 那一套（这里直接从源码读，不另起一份枚举）。每次调用直连一次库，
没有任何缓存——后端 _effective_level() 每次工具调用现查同一张表，所以改完即时生效。
DSN 取 agent-backend/.env 的 DATABASE_URL，不打印。输出一行 JSON。"""
import json, os, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

def dsn():
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    for line in (ROOT / "agent-backend" / ".env").read_text().splitlines():
        m = re.match(r"\s*DATABASE_URL\s*=\s*(.*)", line)
        if m:
            return m.group(1).strip().strip("\"'")
    raise SystemExit("no DATABASE_URL")

def levels():
    src = (ROOT / "agent-backend" / "src" / "agent" / "graph.py").read_text()
    m = re.search(r"^LEVELS\s*=\s*\(([^)]*)\)", src, re.M)
    return tuple(re.findall(r"[\"']([^\"']+)[\"']", m.group(1)))

def fail(msg):
    print(json.dumps({"ok": False, "error": msg})); sys.exit(1)

import psycopg
LV = levels()
cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
subj = sys.argv[2] if len(sys.argv) > 2 else ""
if cmd in ("set", "delete") and not re.fullmatch(r"default|thread:[0-9A-Za-z_-]{1,80}", subj):
    fail("bad subject")
with psycopg.connect(dsn(), connect_timeout=8, autocommit=True) as c:
    if cmd == "set":
        lvl = sys.argv[3] if len(sys.argv) > 3 else ""
        if lvl not in LV:
            fail("level must be one of " + "/".join(LV))
        c.execute("insert into approval_levels (subject, level) values (%s,%s) "
                  "on conflict (subject) do update set level=excluded.level", (subj, lvl))
    elif cmd == "delete":
        if subj == "default":
            fail("default cannot be deleted")
        c.execute("delete from approval_levels where subject=%s", (subj,))
    rows = dict(c.execute("select subject, level from approval_levels").fetchall())
    threads = [r[0] for r in c.execute(
        "select thread_id from checkpoints group by thread_id order by max(checkpoint_id) desc")]
print(json.dumps({"ok": True, "levels": list(LV),
                  "default": rows.get("default", "approve-for-me"),
                  "overrides": {k[7:]: v for k, v in rows.items() if k.startswith("thread:")},
                  "threadIds": threads, "source": "supabase"}))
