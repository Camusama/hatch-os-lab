-- 按编号停一条正在跑的命令、接着听它的输出。与 services/sentinel/policy.json 一致。
insert into grants (caller, action, target)
select 'main-agent', 'allowed_action', t from (values ('sandbox_output'), ('sandbox_stop')) as v(t)
where not exists (select 1 from grants g where g.caller = 'main-agent' and g.action = 'allowed_action' and g.target = v.t);
