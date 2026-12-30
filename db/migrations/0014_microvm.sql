-- 第四个算力端 microvm（界面上叫 Sandbox）：外部服务上的微型虚拟机，文件在 R2。
alter table thread_compute drop constraint thread_compute_compute_check;
alter table thread_compute add constraint thread_compute_compute_check check (compute in ('sandbox', 'host', 'cloud', 'microvm'));
alter table file_points drop constraint file_points_area_check;
alter table file_points add constraint file_points_area_check check (area in ('home', 'sandbox', 'microvm'));
-- 和 cloud 那一行一样，只放 transition，见 0012
insert into cell_activity (cell, state) values ('microvm', 'platform') on conflict (cell) do nothing;
