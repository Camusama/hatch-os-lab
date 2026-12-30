-- 同伴关系的代次：每次重新邀请 +1，authd 激活时写进来（docs/peer-lifecycle.md）。已有的两条是第 1 代。
alter table connections add column if not exists generation integer not null default 1;
-- 排着队的消息记下是哪一代批的：关系结束又重新邀请之后，上一代的不再送。空 = 记代次之前就在排的，不核对。
alter table outbox add column if not exists sender_generation integer;

-- 加密会话每收一帧，都经 sentinel 核对自己还是不是现在这一代。
-- carol 是演练生命周期用的内部测试同伴：没走完邀请之前是「已结束、第 0 代」，sentinel 会把它的权限清空。
insert into connections (alias, peer, status, generation) values ('carol-link', 'carol', 'ended', 0)
on conflict (alias) do nothing;
insert into grants (caller, action, target)
select v.caller, v.action, v.target from (values
  ('bob', 'allowed_action', 'verify_generation'), ('alice', 'allowed_action', 'verify_generation'),
  ('carol', 'allowed_action', 'infer'), ('carol', 'allowed_action', 'verify_proof'),
  ('carol', 'allowed_action', 'verify_ticket'), ('carol', 'allowed_action', 'verify_generation'),
  ('carol', 'may_message', 'user'), ('carol', 'may_message', 'alice')
) as v(caller, action, target)
where not exists (select 1 from grants g where g.caller = v.caller and g.action = v.action and g.target = v.target);
