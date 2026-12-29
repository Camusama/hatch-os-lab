-- 派活的对话与子对话之间的来往（docs/dispatch-mode.md「回报三档」「中途补话」「子任务提问」）。

-- 结果怎么回来：resume = 写卡并唤醒；poll = 放进收件箱等主对话自己读；none = 什么都不回
alter table subconversations add column if not exists reply text not null default 'resume'
  check (reply in ('resume', 'poll', 'none'));

-- 信箱。read_at 空 = 对方还没看到。登记行删掉，信跟着删
create table if not exists dispatch_mail (
  id bigserial primary key,
  sub_id text not null references subconversations (id) on delete cascade,
  -- report、question：子对话 → 主对话；answer、amend：主对话 → 子对话
  kind text not null check (kind in ('report', 'question', 'answer', 'amend')),
  ref text,          -- 提问与它的答复用同一个 ref（子对话停住的那个 interrupt）
  body text not null default '',
  created_at timestamptz not null default now(),
  read_at timestamptz,
  unique (sub_id, kind, ref)   -- 同一个问题只登记一次、只答一次；ref 为空的不受限
);
create index if not exists dispatch_mail_unread on dispatch_mail (sub_id, kind) where read_at is null;
alter table dispatch_mail enable row level security;

-- 归属隔离，与 0004 同一套；没有 Supabase 用户表的库跳过
do $$ begin
  if to_regclass('auth.users') is null then return; end if;
  alter table dispatch_mail add column owner_uid uuid not null default public.app_default_owner();
  create policy owner_only on dispatch_mail to app_user
    using (owner_uid = (select auth.uid())) with check (owner_uid = (select auth.uid()));
  grant select, insert, update, delete on dispatch_mail to app_user;
  grant usage, select on sequence dispatch_mail_id_seq to app_user;
  revoke all on dispatch_mail from anon, authenticated;
  revoke all on sequence dispatch_mail_id_seq from anon, authenticated;
end $$;
