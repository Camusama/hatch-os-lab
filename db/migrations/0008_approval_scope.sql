-- 批准分范围：只这一次 / 本对话内 / 以后都允许（docs/agent-layer/04-approval-levels.md「批准的范围」）。
-- 以前批一次就对同一内容永久放行，而界面上看不出来，所以旧记录一律作废：留着行，记上撤销时间，用到时重新问。
alter table approved_commands drop constraint approved_commands_pkey;
alter table approved_commands
  add column id bigint generated always as identity primary key,
  add column scope text not null default 'always' check (scope in ('once', 'thread', 'always')),
  add column thread_id text,          -- 范围是「一次」「本对话」时，批的是哪条对话（任务算派它的那条）
  add column place text,              -- sandbox / host / cloud；和在哪跑无关的动作为空
  add column content text,            -- 批的是什么，给设置页看
  add column ask_key text unique,     -- 「只这一次」对应的那次询问：同一次调用从头重跑，拿到的还是这一条
  add column spent text[] not null default '{}',   -- 「只这一次」在哪几道关已经用过；每道关各核销一次
  add column expires_at timestamptz,
  add column revoked_at timestamptz;
update approved_commands set revoked_at = now();
alter table approved_commands alter column scope drop default;
alter table approved_commands
  add constraint approved_commands_bound check (scope = 'always' or thread_id is not null),
  -- 直接在主人电脑上跑的，不许长期放行
  add constraint approved_commands_host check (scope <> 'always' or place is distinct from 'host');
create index approved_commands_live on approved_commands (cmd_sha256) where revoked_at is null;

-- 选的范围和决定在同一行，不会对不上
alter table card_decisions add column scope text check (scope in ('once', 'thread', 'always'));
