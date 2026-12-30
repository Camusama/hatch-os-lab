-- 云端那台机器的睡醒归平台，我们不记；这一行只放 transition（waking / sleeping），给面板显示「唤醒中」「正在休眠」。
-- state 写 platform：协调器只停 state='running' 的，永远不会来停它。
insert into cell_activity (cell, state) values ('cloud', 'platform') on conflict (cell) do nothing;
