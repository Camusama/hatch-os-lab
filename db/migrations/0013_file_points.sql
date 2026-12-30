-- 一轮对话第一次要动文件之前，那处文件当时是哪一版。对话退回时凭它找回当时的文件（docs/storage-layer.md）。
-- version_id 是存储服务那边的版本编号；那边只留最近一批，太老的找不到就如实说。
create table if not exists file_points (
  id bigserial primary key,
  thread_id text not null,
  sub_id text,                       -- 派出去的任务动的：退回派它的那条对话时也要算上
  run_id text not null,
  area text not null check (area in ('home', 'sandbox')),
  version_id text not null,
  created_at timestamptz not null default now(),
  unique (run_id, area)
);
create index if not exists file_points_thread on file_points (thread_id, created_at);
create index if not exists file_points_sub on file_points (sub_id, created_at) where sub_id is not null;
alter table file_points enable row level security;

-- 归属隔离，与 0004 同一套；没有 Supabase 用户表的库跳过
do $$ begin
  if to_regclass('auth.users') is null then return; end if;
  alter table file_points add column owner_uid uuid not null default public.app_default_owner();
  create policy owner_only on file_points to app_user
    using (owner_uid = (select auth.uid())) with check (owner_uid = (select auth.uid()));
  grant select on file_points to app_user;
  revoke all on file_points from anon, authenticated;
end $$;
