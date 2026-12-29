-- agent-backend 的业务表：子对话、审批、例行任务、对话与任务登记、cell 与 fork、协调器。
create table if not exists subconversations (
  id text primary key,
  parent_thread_id text not null,
  child_thread_id text,
  agent_name text,
  task text not null,
  status text not null default 'running',
  result_summary text,
  created_at timestamptz not null default now(),
  finished_at timestamptz,
  -- Agent 层（docs/agent-layer/01）追加：
  progress text,
  tick_at timestamptz,
  cancel_requested boolean not null default false,
  wake_parent boolean not null default false,
  provenance jsonb,
  level text,
  result_path text
);

create table if not exists approval_levels (
  subject text primary key,
  level text not null
);

create table if not exists approved_commands (
  cmd_sha256 text primary key,
  action text,
  created_at timestamptz not null default now()
);

create table if not exists routines (
  name text primary key,
  owner text not null default 'main',
  interval_hours int not null default 24,
  enabled boolean not null default true,
  brief_thread_id text,
  next_due timestamptz not null default now()
);
-- 占用（防同一轮重复启动）、本轮已试次数、最近一次失败与成功
alter table routines add column if not exists attempts int not null default 0;
alter table routines add column if not exists claimed_until timestamptz;
alter table routines add column if not exists last_error text;
alter table routines add column if not exists last_error_at timestamptz;
alter table routines add column if not exists last_ok_at timestamptz;

create table if not exists routine_state (
  routine text not null,
  check_name text not null,
  cursor text not null default '0',
  primary key (routine, check_name)
);

create table if not exists decide_log (
  id bigserial primary key,
  ts timestamptz not null default now(),
  scene text,
  model text,
  ms int,
  result jsonb
);

-- 常驻队友名册（docs/agent-layer/05）：具名 agent → 它的常驻 thread。
-- thread_id 为空 = 已重置，下次派发新建。
create table if not exists teammates (
  agent_name text primary key,
  thread_id text,
  task_count int not null default 0,
  updated_at timestamptz not null default now()
);
-- 与其余业务表一致：anon 角色经 Supabase Data API 零权限
alter table teammates enable row level security;

insert into approval_levels values ('default', 'approve-for-me')
  on conflict (subject) do nothing;
insert into routines (name, owner, interval_hours, next_due)
  values ('daily-brief', 'main', 24, now()) on conflict (name) do nothing;
insert into routine_state values ('daily-brief', 'inbox', '0') on conflict do nothing;
insert into routine_state values ('daily-brief', 'subs', '0') on conflict do nothing;

-- cell 休眠 / 唤醒：warden 停闲置的 cell，编排层工具按需叫醒。
-- cell = compose 的 service 名；runtime-cell 不登记 = 不休眠。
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

-- 主对话 / 侧聊 / 任务登记
create table if not exists conversations (
  thread_id text primary key,
  kind text not null check (kind in ('main','side')),
  parent_thread_id text,
  title text not null default '',
  created_at timestamptz not null default now()
);
create unique index if not exists conversations_one_main on conversations (kind) where kind = 'main';
create table if not exists agent_tasks (
  id text primary key, kind text not null, conversation_id text,
  title text not null default '', status text not null default 'queued',
  progress text, result text, ref_id text, waiting_key text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(), finished_at timestamptz
);
create table if not exists agent_task_events (
  id bigserial primary key, task_id text not null, status text not null,
  note text, at timestamptz not null default now()
);

-- 自适应节奏的当前状态（单行，id=1；协调器每次档位切换或每 PACE_STATE_WRITE_S 秒写一次）。
create table if not exists pace_state (
  id int primary key check (id = 1),
  tier text not null, since timestamptz not null default now(),
  reason text not null default '', intervals_ms jsonb not null default '{}'::jsonb,
  conditions jsonb not null default '{}'::jsonb,
  last_wake_reason text, last_wake_at timestamptz,
  wakes bigint not null default 0, switches bigint not null default 0, ticks bigint not null default 0,
  last_tick_at timestamptz, history jsonb not null default '[]'::jsonb,
  holder text, updated_at timestamptz not null default now()
);

-- warden 租约锁（见 src/agent/warden_lease.py）：持有者每 TTL/3 续期，
-- 过期后别的副本可接管，epoch 每次易主 +1。
create table if not exists warden_lease (
  name text primary key,
  holder text not null,
  epoch bigint not null default 1,
  expires_at timestamptz not null,
  acquired_at timestamptz not null default now(),
  renewed_at timestamptz not null default now()
);
alter table warden_lease enable row level security;

-- 派单模式（docs/dispatch-mode.md）
alter table if exists conversations add column if not exists rev bigint not null default 0;
alter table if exists subconversations add column if not exists reported_at timestamptz;
alter table if exists subconversations add column if not exists woke_at timestamptz;
create index if not exists agent_tasks_conv on agent_tasks (conversation_id, created_at desc);
create index if not exists agent_task_events_task on agent_task_events (task_id, id);

-- 统一事件日志（src/agent/loop_events.py）
create table if not exists loop_events (
  id bigserial primary key,
  ts timestamptz not null default now(),
  thread_id text not null,
  kind text not null,
  step integer,
  run_id text,
  payload jsonb not null default '{}'::jsonb
);
create index if not exists loop_events_thread on loop_events (thread_id, id);
create index if not exists loop_events_touched on loop_events ((payload->>'target'), id) where kind = 'touched';
