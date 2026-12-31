-- 去掉「本地电脑」这一端；Sprites 的文件也放进 R2，动手之前同样记一版。
-- 连接器的四张表留着不动：里面是以前跑过什么的记录，删不删另说。
update thread_compute set compute = 'sandbox' where compute = 'host';
alter table thread_compute drop constraint thread_compute_compute_check;
alter table thread_compute add constraint thread_compute_compute_check check (compute in ('sandbox', 'cloud', 'microvm'));
delete from grants where action = 'allowed_action' and target = 'host_exec';
alter table file_points drop constraint file_points_area_check;
alter table file_points add constraint file_points_area_check check (area in ('home', 'sandbox', 'microvm', 'cloud'));
