-- 系统状态：连接、授权、规则、消息送达、批文。sentinel、authd、peer 用。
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
INSERT INTO connections(alias, peer) VALUES
  ('bob-link', 'bob'),
  ('alice-link', 'alice')
ON CONFLICT (alias) DO NOTHING;


-- 各 caller 允许的动作，与 services/sentinel/policy.json（引导文件）逐条一致：
-- sentinel 一读到库就以库为准，这里少一条，新库上对应动作就是 403。
-- grants 没有唯一约束，用 NOT EXISTS 保证可重复执行。
INSERT INTO grants(caller, action, target)
SELECT v.caller, v.action, v.target FROM (VALUES
  ('bob', 'may_message', 'user'), ('bob', 'may_message', 'alice'), ('alice', 'may_message', 'user'),
  ('bob', 'allowed_action', 'infer'), ('bob', 'allowed_action', 'verify_proof'), ('bob', 'allowed_action', 'verify_ticket'),
  ('alice', 'allowed_action', 'infer'), ('alice', 'allowed_action', 'verify_proof'), ('alice', 'allowed_action', 'verify_ticket'),
  ('runtime', 'allowed_action', 'infer'), ('runtime', 'allowed_action', 'safety'),
  ('main-agent', 'allowed_action', 'sandbox_exec'),
  ('main-agent', 'allowed_action', 'sandbox_skills'),
  ('main-agent', 'allowed_action', 'sandbox_skill_save'),
  ('main-agent', 'allowed_action', 'sandbox_skill_run'),
  ('main-agent', 'allowed_action', 'sandbox_files'),
  ('main-agent', 'allowed_action', 'sandbox_journal'),
  ('main-agent', 'allowed_action', 'sandbox_sessions'),
  ('main-agent', 'allowed_action', 'sandbox_processes'),
  ('main-agent', 'allowed_action', 'sandbox_checkpoint_create'),
  ('main-agent', 'allowed_action', 'sandbox_checkpoint_list'),
  ('main-agent', 'allowed_action', 'sandbox_checkpoint_restore'),
  ('main-agent', 'allowed_action', 'sandbox_checkpoint_delete'),
  ('main-agent', 'allowed_action', 'home_checkpoint_create'),
  ('main-agent', 'allowed_action', 'home_checkpoint_list'),
  ('main-agent', 'allowed_action', 'home_checkpoint_restore'),
  ('main-agent', 'allowed_action', 'home_checkpoint_delete')
) AS v(caller, action, target)
WHERE NOT EXISTS (
  SELECT 1 FROM grants g WHERE g.caller = v.caller
    AND g.action = v.action AND g.target = v.target);

INSERT INTO rules(scope, rule)
SELECT v.scope, v.rule FROM (VALUES
  ('bob',   '敏感内容须经审批卡（内容哈希绑定）后才可送达'),
  ('alice', '敏感内容须经审批卡（内容哈希绑定）后才可送达')
) AS v(scope, rule)
WHERE NOT EXISTS (SELECT 1 FROM rules r WHERE r.scope = v.scope AND r.rule = v.rule);
