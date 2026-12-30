-- 同伴消息的持久发件箱（services/sentinel/outbox.py）：核销批文和放进发件箱在同一个事务里，之后一直重试到送达或过期。
-- 收方按 id 去重，所以重试不会送出两份。
create table if not exists outbox (
  id uuid primary key default gen_random_uuid(),   -- 消息编号，收方凭它去重
  approval_hash text not null,
  payload text not null,
  sender text not null,
  to_target text not null,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null default now() + interval '1 day',
  attempts int not null default 0,
  next_try_at timestamptz not null default now(),
  delivered_at timestamptz,
  failed_at timestamptz,          -- 不再试了：过期，或这条连接已经断开
  last_error text
);
create index if not exists outbox_due on outbox (next_try_at) where delivered_at is null and failed_at is null;
alter table outbox enable row level security;

-- 归属隔离，与 0004 同一套；没有 Supabase 用户表的库跳过
do $$ begin
  if to_regclass('auth.users') is null then return; end if;
  alter table outbox add column owner_uid uuid not null default public.app_default_owner();
  create policy owner_only on outbox to app_user
    using (owner_uid = (select auth.uid())) with check (owner_uid = (select auth.uid()));
  grant select on outbox to app_user;
  revoke all on outbox from anon, authenticated;
end $$;
