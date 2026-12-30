-- 本机连接器（docs/local-connector.md）：配对、命令编号与状态、审计。
create table if not exists connector_codes (
  code_sha256 text primary key,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  used_at timestamptz                  -- 用掉、作废都记在这里；只能用一次
);
create table if not exists connector_nodes (
  node_id text primary key,
  token_sha256 text not null unique,   -- 口令只在用户的 Mac 上，这里只有哈希
  display_name text not null,
  platform text,
  version text,
  commands jsonb not null default '{}',
  problem text,                        -- 连接器自己报的「现在还不能跑命令」的原因
  status text not null default 'paired' check (status in ('paired', 'revoked')),
  paired_at timestamptz not null default now(),
  last_seen timestamptz,
  revoked_at timestamptz
);
-- 同时只配一台
create unique index if not exists connector_one_paired on connector_nodes ((true)) where status = 'paired';
create table if not exists connector_invokes (
  id text primary key,
  node_id text not null,
  call_key text unique,                -- 同一次工具调用从头重跑时认出来，不发第二遍
  command text not null,
  params jsonb not null,
  timeout_ms int not null check (timeout_ms between 1 and 600000),
  content_sha256 text not null,
  grant_id bigint,                     -- 凭哪条批文；只读的命令没有
  thread_id text,
  status text not null default 'sent' check (status in ('sent', 'started', 'done', 'unknown')),
  ok boolean,
  payload jsonb,
  error text,
  sent_at timestamptz not null default now(),
  delivered_at timestamptz,
  started_at timestamptz,
  ended_at timestamptz
);
create index if not exists connector_invokes_open on connector_invokes (node_id, sent_at) where status in ('sent', 'started');
create table if not exists connector_audit (
  id bigserial primary key,
  ts timestamptz not null default now(),
  event text not null,
  node_id text,
  invoke_id text,
  detail text
);
alter table connector_codes enable row level security;
alter table connector_nodes enable row level security;
alter table connector_invokes enable row level security;
alter table connector_audit enable row level security;

-- 归属隔离，与 0004 同一套；没有 Supabase 用户表的库跳过
do $$ declare t text; begin
  if to_regclass('auth.users') is null then return; end if;
  foreach t in array array['connector_codes', 'connector_nodes', 'connector_invokes', 'connector_audit'] loop
    execute format('alter table %I add column owner_uid uuid not null default public.app_default_owner()', t);
    execute format('create policy owner_only on %I to app_user using (owner_uid = (select auth.uid())) '
                   'with check (owner_uid = (select auth.uid()))', t);
    execute format('grant select, insert, update on %I to app_user', t);
    execute format('revoke all on %I from anon, authenticated', t);
  end loop;
  grant usage on sequence connector_audit_id_seq to app_user;
end $$;
