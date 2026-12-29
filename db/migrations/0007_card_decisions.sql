-- 等人决定的卡（审批卡、任务的提问）只能决定一次（docs/human-loop-and-recovery.md「一张卡只决定一次」）。
-- card_id = LangGraph 给这次停顿的编号：同一张卡不变，下一张卡一定不同。主键就是幂等键。
create table if not exists card_decisions (
  thread_id text not null,
  card_id text not null,
  decision text not null,
  decided_at timestamptz not null default now(),
  primary key (thread_id, card_id)
);
alter table card_decisions enable row level security;

-- 归属隔离，与 0004 同一套；没有 Supabase 用户表的库跳过
do $$ begin
  if to_regclass('auth.users') is null then return; end if;
  alter table card_decisions add column owner_uid uuid not null default public.app_default_owner();
  create policy owner_only on card_decisions to app_user
    using (owner_uid = (select auth.uid())) with check (owner_uid = (select auth.uid()));
  grant select, insert, update, delete on card_decisions to app_user;
  revoke all on card_decisions from anon, authenticated;
end $$;
