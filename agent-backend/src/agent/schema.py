"""业务表的建表（首次使用时）。库层之上、业务模块之下，谁都可以用。"""
import threading

from agent import db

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
_lock = threading.Lock()


def ensure() -> None:
    global _ready
    if _ready:
        return
    with _lock:
        if _ready:
            return
        with db.connect(autocommit=True) as c, c.transaction():
            c.execute("select pg_advisory_xact_lock(7, 1)")
            for stmt in _SCHEMA.split(";"):
                if stmt.strip():
                    c.execute(stmt)
        _ready = True
