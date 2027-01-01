-- 第四端：整套 HatchOS 装在一台 Sprites 里（docs/muse-in-hatchos.md 第六节）。
alter table thread_compute drop constraint thread_compute_compute_check;
alter table thread_compute add constraint thread_compute_compute_check check (compute in ('sandbox', 'cloud', 'microvm', 'hatch_cloud'));
alter table file_points drop constraint file_points_area_check;
alter table file_points add constraint file_points_area_check check (area in ('home', 'sandbox', 'microvm', 'cloud', 'hatch_cloud'));
insert into cell_activity (cell, state) values ('hatch_cloud', 'platform') on conflict (cell) do nothing;
