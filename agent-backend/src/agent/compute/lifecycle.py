"""开机、关机各花多久，两个数分开记（docs/fs-as-state-guidance.md 的要求）：

  attach   从命令要用这台机器，到在里面真的读到文件。只有机器睡着、要现开时才记
  release  从决定停，到机器停好、文件放掉、别处可以接手。闲着等的那段不算

scope：cell 只开关沙箱；vm 连整台 VM 一起。记在 loop_events 的 lifecycle 事件里。
"""
import logging
import statistics

from agent.common import db, loop_events

_log = logging.getLogger(__name__)
RECENT = 20
LABEL = {("attach", "cell"): "只叫醒沙箱，到读到文件", ("attach", "vm"): "整台 VM 从关着开起来，到读到文件",
         ("release", "cell"): "沙箱停下、放掉文件", ("release", "vm"): "整台 VM 停好"}


def record(what: str, scope: str, seconds: float) -> None:
    loop_events.emit("lifecycle", None, what=what, scope=scope, ms=round(seconds * 1000))


def recent() -> list[str]:
    """每种最近几次的中位数和最慢，一种一行；查不到就空着。"""
    try:
        with db.connect() as c:
            rows = c.execute(
                "select what, scope, array_agg(ms) from (select payload->>'what' as what, payload->>'scope' as scope, "
                "(payload->>'ms')::float8 as ms, row_number() over (partition by payload->>'what', payload->>'scope' order by id desc) as n "
                "from loop_events where thread_id=%s and kind='lifecycle') t where n <= %s group by what, scope", (loop_events.NO_THREAD, RECENT)).fetchall()
    except Exception as exc:
        _log.warning("开关机耗时查不到：%s", exc)
        return []
    took = {(what, scope): ms for what, scope, ms in rows}
    return [f"{label}：通常 {statistics.median(took[k]) / 1000:.1f} 秒，最慢 {max(took[k]) / 1000:.1f} 秒（最近 {len(took[k])} 次）。"
            for k, label in LABEL.items() if k in took]
