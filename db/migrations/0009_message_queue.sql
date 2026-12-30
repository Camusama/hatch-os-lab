-- 忙的时候发的消息排在服务端（docs/dispatch-mode.md「忙时发消息」）：刷新、关页面都不丢，几个页面看到同一队。
create table if not exists queued_messages (
  id uuid primary key,             -- 就是那条消息的编号：同一条重复提交只算一次
  seq bigint generated always as identity,
  thread_id text not null,
  content jsonb not null,
  context jsonb,
  created_at timestamptz not null default now(),
  run_id text,                     -- 空 = 还在排；有 = 已经轮到，正由这一轮处理
  started_at timestamptz
);
create index if not exists queued_messages_thread on queued_messages (thread_id, seq);
alter table queued_messages enable row level security;

-- 归属隔离，与 0004 同一套；没有 Supabase 用户表的库跳过
do $$ begin
  if to_regclass('auth.users') is null then return; end if;
  alter table queued_messages add column owner_uid uuid not null default public.app_default_owner();
  create policy owner_only on queued_messages to app_user
    using (owner_uid = (select auth.uid())) with check (owner_uid = (select auth.uid()));
  grant select, insert, update, delete on queued_messages to app_user;
  revoke all on queued_messages from anon, authenticated;
end $$;
