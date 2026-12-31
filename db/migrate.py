#!/usr/bin/env python3
"""唯一的建表入口：按序号执行 db/migrations/*.sql，每个文件一个事务，执行过的记在 schema_migrations。

    agent-backend/.venv/bin/python db/migrate.py            执行没跑过的
    agent-backend/.venv/bin/python db/migrate.py --status   只看，不改

连接串取 DATABASE_URL，其次 SENTINEL_PG_DSN（在 sentinel 容器里跑时），再其次 agent-backend/.env。
规矩：发布过的文件不许再改（会核对内容哈希），要改结构就加一个新序号的文件。
服务运行时只核对版本（src/agent/common/schema.py），不建表。
"""
import hashlib
import os
import pathlib
import sys

import psycopg

HERE = pathlib.Path(__file__).resolve().parent
LOCK = 7_000_001   # 咨询锁编号：多个进程同时迁移时排队


def files() -> list[pathlib.Path]:
    return sorted((HERE / "migrations").glob("[0-9]*.sql"))


def _env(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    f = HERE.parent / "agent-backend" / ".env"
    for line in f.read_text(encoding="utf-8").splitlines() if f.exists() else []:
        k, eq, v = line.partition("=")
        if eq and k.strip() == name:
            return v.strip().strip("\"'")
    return ""


def _read_db(c) -> tuple[dict[str, str], bool]:
    """(执行过的 {文件名: 内容哈希}, 这个库是不是 Supabase)"""
    has_table = c.execute("select to_regclass('public.schema_migrations') is not null").fetchone()[0]
    done = dict(c.execute("select name, sha256 from schema_migrations").fetchall()) if has_table else {}
    return done, c.execute("select to_regclass('auth.users') is not null").fetchone()[0]


def _ensure_checkpoint_tables(dsn: str) -> None:
    """归属隔离也要套到 LangGraph 的检查点表上；全新的库里它们还没有，让它自己先建。"""
    from langgraph.checkpoint.postgres import PostgresSaver
    with PostgresSaver.from_conn_string(dsn) as saver:
        saver.setup()


def _apply(c, name: str, sql: str, sha: str) -> bool:
    """执行一个文件并记账，同一个事务。等锁的时候别人已经跑完了就返回 False。"""
    with c.transaction():
        c.execute("select pg_advisory_xact_lock(%s)", (LOCK,))
        c.execute("create table if not exists schema_migrations (name text primary key, "
                  "sha256 text not null, applied_at timestamptz not null default now())")
        c.execute("alter table schema_migrations enable row level security")
        if c.execute("select 1 from schema_migrations where name=%s", (name,)).fetchone():
            return False
        c.execute("select set_config('app.owner_uid', %s, true)", (_env("AUTH_OWNER_UID"),))
        c.execute(sql)
        c.execute("insert into schema_migrations (name, sha256) values (%s, %s)", (name, sha))
        return True


def main() -> int:
    dsn = _env("DATABASE_URL") or _env("SENTINEL_PG_DSN")
    if not dsn:
        print("没有 DATABASE_URL", file=sys.stderr)
        return 2
    only_status = "--status" in sys.argv
    with psycopg.connect(dsn, connect_timeout=10, autocommit=True, prepare_threshold=None) as c:
        done, is_supabase = _read_db(c)
        for f in files():
            sql = f.read_text(encoding="utf-8")
            sha = hashlib.sha256(sql.encode()).hexdigest()
            needs_supabase = sql.startswith("-- requires: supabase")
            if f.name in done:
                if done[f.name] != sha:
                    print(f"{f.name}：执行过之后被改了。发布过的迁移不能改，请另加一个新文件", file=sys.stderr)
                    return 1
                print(f"已有  {f.name}")
            elif needs_supabase and not is_supabase:
                print(f"跳过  {f.name}（这个库没有 Supabase 的用户表）")
            elif only_status:
                print(f"待执行 {f.name}")
            else:
                if needs_supabase:
                    _ensure_checkpoint_tables(dsn)
                if _apply(c, f.name, sql, sha):
                    print(f"执行了 {f.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
