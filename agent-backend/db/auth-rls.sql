-- 登录后的数据归属：每行一个 owner_uid，RLS 按 auth.uid() 隔离，存量回填到主人。
-- 用法：psql "$DATABASE_URL" -v owner_uid=<主人在 auth.users 里的 id> -f agent-backend/db/auth-rls.sql
-- 幂等，可重复执行；以后新增业务表，把表名加进下面的列表再跑一次。
\set ON_ERROR_STOP on
begin;
set local lock_timeout = '10s';

-- 主人（单行）。外键保证 UID 真实存在，且主人账号不会被误删。
create table if not exists app_owner (
  id int primary key default 1 check (id = 1),
  uid uuid not null references auth.users (id) on delete restrict
);
alter table app_owner enable row level security;
insert into app_owner (uid) values (:'owner_uid') on conflict (id) do nothing;
select uid = :'owner_uid'::uuid as owner_matches from app_owner \gset
\if :owner_matches
\else
  \echo '主人已是另一个 UID，拒绝改动归属'
  select 'owner mismatch'::int;
\endif

-- 请求内的执行角色：受 RLS 约束、不能登录，也没授给 authenticator，Data API 用不了它
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'app_user') then
    create role app_user nologin;
  end if;
end $$;
grant app_user to postgres;
grant authenticated to app_user;   -- 只为用到 auth.uid()；authenticated 的表权限在文末收回
grant usage on schema public to app_user;

-- 新行归谁：请求内 = 登录者；后台进程 = 主人
create or replace function app_default_owner() returns uuid
  language sql stable security definer set search_path = ''
  as $$ select coalesce(auth.uid(), (select uid from public.app_owner)) $$;

do $$
declare t text;
begin
  foreach t in array array[
    'conversations', 'agent_tasks', 'agent_task_events', 'subconversations', 'loop_events',
    'checkpoints', 'checkpoint_blobs', 'checkpoint_writes',
    'approval_levels', 'approvals', 'approved_commands', 'decide_log',
    'routines', 'routine_state', 'teammates', 'forks'
  ] loop
    execute format('alter table %I add column if not exists owner_uid uuid', t);
    execute format('alter table %I alter column owner_uid set default public.app_default_owner()', t);
    execute format('update %I set owner_uid = (select uid from app_owner) where owner_uid is null', t);
    execute format('alter table %I alter column owner_uid set not null', t);
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists owner_only on %I', t);
    execute format('create policy owner_only on %I to app_user '
                   'using (owner_uid = (select auth.uid())) '
                   'with check (owner_uid = (select auth.uid()))', t);
    execute format('grant select, insert, update, delete on %I to app_user', t);
  end loop;

  -- 运行状态（协调器节奏、沙箱醒睡）：同样归 UID，由后台写，请求内只读自己的
  foreach t in array array['pace_state', 'cell_activity'] loop
    execute format('alter table %I add column if not exists owner_uid uuid', t);
    execute format('alter table %I alter column owner_uid set default public.app_default_owner()', t);
    execute format('update %I set owner_uid = (select uid from app_owner) where owner_uid is null', t);
    execute format('alter table %I alter column owner_uid set not null', t);
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists shared_read on %I', t);
    execute format('drop policy if exists owner_only on %I', t);
    execute format('create policy owner_only on %I for select to app_user '
                   'using (owner_uid = (select auth.uid()))', t);
    execute format('grant select on %I to app_user', t);
  end loop;
end $$;
grant usage, select on all sequences in schema public to app_user;

-- 前端会带公开 key，Data API 从此对外可达；本项目不用它，整体收回权限（含以后新建的表）
revoke all on all tables in schema public from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;
revoke execute on function app_default_owner() from public, anon, authenticated;
grant execute on function app_default_owner() to app_user, service_role;
alter default privileges in schema public revoke all on tables from anon, authenticated;
alter default privileges in schema public revoke all on sequences from anon, authenticated;
commit;
