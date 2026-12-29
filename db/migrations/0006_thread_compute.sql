-- 算力端：每条对话选命令在哪跑（docs/compute-switch.md）。没有行 = 沙箱。
create table if not exists thread_compute (
  thread_id text primary key,
  compute text not null check (compute in ('sandbox', 'host', 'cloud')),
  updated_at timestamptz not null default now()
);
alter table thread_compute enable row level security;

-- 在主人的电脑上跑命令是单独的一个动作，和沙箱里跑命令分开授权
insert into grants(caller, action, target)
select 'main-agent', 'allowed_action', 'host_exec'
where not exists (select 1 from grants where caller = 'main-agent'
  and action = 'allowed_action' and target = 'host_exec');

-- 归属隔离，与 0004 同一套；没有 Supabase 用户表的库跳过
do $$ begin
  if to_regclass('auth.users') is null then return; end if;
  alter table thread_compute add column owner_uid uuid not null default public.app_default_owner();
  create policy owner_only on thread_compute to app_user
    using (owner_uid = (select auth.uid())) with check (owner_uid = (select auth.uid()));
  grant select, insert, update, delete on thread_compute to app_user;
  revoke all on thread_compute from anon, authenticated;
end $$;

-- 架构面板每秒按端各取最近几条；没有记录的那一端没有索引就要扫全表
create index if not exists loop_events_touched on loop_events ((payload->>'target'), id desc) where kind = 'touched';
