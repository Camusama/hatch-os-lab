-- 系统状态仓（原图里的 postgres）：连接、授权、规则、消息送达记录。
-- 对应原图 postgres 存的四类东西；数据落在独立的 pg_data 卷上，
-- 容器（"VM"）拆掉重建，表和行都还在。
CREATE TABLE IF NOT EXISTS connections (
  alias      TEXT PRIMARY KEY,
  peer       TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'active',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS grants (
  id     SERIAL PRIMARY KEY,
  caller TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rules (
  id    SERIAL PRIMARY KEY,
  scope TEXT NOT NULL,
  rule  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
  id           SERIAL PRIMARY KEY,
  payload      TEXT NOT NULL UNIQUE,
  delivered_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- 批文：审批决定与内容哈希绑定、单次核销（sentinel 读写，原 approvals.json）。
-- caller 为空 = 人批的，不限由哪个 peer 发；非空 = reviewer 自动放行，只认提议者。
CREATE TABLE IF NOT EXISTS approvals (
  hash       TEXT PRIMARY KEY,
  payload    TEXT NOT NULL,
  decision   TEXT NOT NULL CHECK (decision IN ('approve', 'reject')),
  used       BOOLEAN NOT NULL DEFAULT false,
  caller     TEXT,
  to_target  TEXT NOT NULL DEFAULT 'user',
  decided_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  used_at    TIMESTAMPTZ
);
-- payload 可能是敏感原文。Supabase 会把 public 下没开 RLS 的表经 REST 暴露，
-- 开 RLS 且不建策略 = 只有表属主（sentinel 的连接）能读写。
ALTER TABLE approvals ENABLE ROW LEVEL SECURITY;
-- 审批等级与命令豁免：主定义在 agent-backend/db/schema.sql，sentinel 也要读，
-- 这里放同一份幂等 DDL，只起 lab 本体时策略刷新才不会因缺表失败。
CREATE TABLE IF NOT EXISTS approval_levels (
  subject TEXT PRIMARY KEY,
  level   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approved_commands (
  cmd_sha256 TEXT PRIMARY KEY,
  action     TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO approval_levels VALUES ('default', 'approve-for-me')
ON CONFLICT (subject) DO NOTHING;

INSERT INTO connections(alias, peer) VALUES
  ('bob-link', 'bob'),
  ('alice-link', 'alice')
ON CONFLICT (alias) DO NOTHING;

INSERT INTO grants(caller, action, target) VALUES
  ('bob',   'may_message', 'user'),
  ('bob',   'may_message', 'alice'),
  ('alice', 'may_message', 'user');

-- 各 caller 允许的动作，与 services/sentinel/policy.json（引导文件）逐条一致：
-- sentinel 一读到库就以库为准，这里少一条，新库上对应动作就是 403。
-- grants 没有唯一约束，用 NOT EXISTS 保证可重复执行
-- （已有的库要手动执行这一段，本文件只在数据目录为空时自动跑）。
INSERT INTO grants(caller, action, target)
SELECT v.caller, 'allowed_action', v.target FROM (VALUES
  ('bob', 'infer'), ('bob', 'verify_proof'), ('bob', 'verify_ticket'),
  ('alice', 'infer'), ('alice', 'verify_proof'), ('alice', 'verify_ticket'),
  ('runtime', 'infer'), ('runtime', 'safety'),
  ('main-agent', 'sandbox_exec'),
  ('main-agent', 'sandbox_skills'),
  ('main-agent', 'sandbox_skill_save'),
  ('main-agent', 'sandbox_skill_run'),
  ('main-agent', 'sandbox_files'),
  ('main-agent', 'sandbox_journal'),
  ('main-agent', 'sandbox_sessions'),
  ('main-agent', 'sandbox_processes'),
  ('main-agent', 'sandbox_checkpoint_create'),
  ('main-agent', 'sandbox_checkpoint_list'),
  ('main-agent', 'sandbox_checkpoint_restore'),
  ('main-agent', 'sandbox_checkpoint_delete'),
  ('main-agent', 'home_checkpoint_create'),
  ('main-agent', 'home_checkpoint_list'),
  ('main-agent', 'home_checkpoint_restore'),
  ('main-agent', 'home_checkpoint_delete')
) AS v(caller, target)
WHERE NOT EXISTS (
  SELECT 1 FROM grants g WHERE g.caller = v.caller
    AND g.action = 'allowed_action' AND g.target = v.target);

INSERT INTO rules(scope, rule) VALUES
  ('bob',   '敏感内容须经审批卡（内容哈希绑定）后才可送达'),
  ('alice', '敏感内容须经审批卡（内容哈希绑定）后才可送达');

-- cell 休眠 / 唤醒：warden 停闲置的 cell，编排层工具按需叫醒。
-- cell = compose 的 service 名；runtime-cell 不登记 = 不休眠。
-- 编排层读写的是 DATABASE_URL 指向的库；主定义在 agent-backend/db/schema.sql。
create table if not exists cell_activity (
  cell text primary key,
  last_activity_at timestamptz,
  state text default 'running',
  updated_at timestamptz default now()
);
-- 正在唤醒 / 正在休眠（waking / sleeping），只供界面显示
alter table cell_activity add column if not exists transition text;
alter table cell_activity add column if not exists transition_at timestamptz;
alter table cell_activity enable row level security;
insert into cell_activity (cell, last_activity_at) values
  ('peer-bob', now()), ('peer-alice', now()), ('sandbox', now())
  on conflict (cell) do nothing;

-- fork 沙箱登记：id = 路由用的 env 名（fork-<8 位 hex>）。sentinel 只放行
-- status='running' 的行；容器与卷由编排层用 docker CLI 管，不在 compose 里。
-- services/postgres/10-init.sql 与 agent-backend/db/schema.sql 各有一份。
create table if not exists forks (
  id text primary key,
  name text,
  from_checkpoint text,
  container text,
  ws_volume text,
  skills_volume text,
  status text default 'running',
  created_by_thread text,
  created_at timestamptz default now(),
  dropped_at timestamptz
);
alter table forks enable row level security;
-- 子对话指定的沙箱环境，空 = 主沙箱
alter table if exists subconversations add column if not exists sandbox_env text;

-- warden 租约锁（agent-backend/src/agent/warden_lease.py 同一份）
create table if not exists warden_lease (
  name text primary key,
  holder text not null,
  epoch bigint not null default 1,
  expires_at timestamptz not null,
  acquired_at timestamptz not null default now(),
  renewed_at timestamptz not null default now()
);
alter table warden_lease enable row level security;
