-- 例行任务下一次因为什么跑：到点（schedule）、手动点的（manual）、上次失败后重试（retry）。跑完记进 loop_events 给设置页看。
alter table routines add column if not exists next_trigger text not null default 'schedule'
  check (next_trigger in ('schedule', 'manual', 'retry'));
