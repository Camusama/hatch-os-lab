-- 新对话默认在 E2B 跑命令。已有的对话没选过的，一直用的是 HatchOS VM，文件也在那边：写明，免得被悄悄换走。
insert into thread_compute (thread_id, compute)
select thread_id, 'sandbox' from conversations
on conflict (thread_id) do nothing;
