-- 动 VM 的统一审计（src/agent/vmops.py），与后端无关；只由后台写，不开放给请求内角色。
create table if not exists vm_audit (
  id bigserial primary key,
  ts timestamptz not null default now(),
  caller text not null,
  action text not null,
  env text not null,
  backend text not null,
  level text,
  verdict text not null,
  reason text,
  content_sha256 text not null,
  thread_id text
);
create index if not exists vm_audit_ts on vm_audit (ts desc);
alter table vm_audit enable row level security;

-- 复制 / 删除 VM 也走授权。与 services/sentinel/policy.json 一致
insert into grants(caller, action, target)
select 'main-agent', 'allowed_action', v.target from (values ('vm_fork'), ('vm_fork_drop')) as v(target)
where not exists (select 1 from grants g where g.caller = 'main-agent'
  and g.action = 'allowed_action' and g.target = v.target);
