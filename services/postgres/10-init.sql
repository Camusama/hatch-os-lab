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

INSERT INTO connections(alias, peer) VALUES
  ('bob-link', 'bob'),
  ('alice-link', 'alice')
ON CONFLICT (alias) DO NOTHING;

INSERT INTO grants(caller, action, target) VALUES
  ('bob',   'may_message', 'user'),
  ('bob',   'may_message', 'alice'),
  ('alice', 'may_message', 'user');

INSERT INTO rules(scope, rule) VALUES
  ('bob',   '敏感内容须经审批卡（内容哈希绑定）后才可送达'),
  ('alice', '敏感内容须经审批卡（内容哈希绑定）后才可送达');
