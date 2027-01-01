"""cell 的睡与醒。

睡只有 sleep_cell 一条路：协调器的闲置休眠、tools/cell_sleep_drill.py、界面上的「休眠」按钮都走它。
启停与探测的机器活一律经 providers.py。
cell_activity.state 只有 running / sleeping；正在切换时另记 transition（waking / sleeping），只供显示，
不参与任何放行判断。
云端那台机器（CLOUD）的睡醒归平台，这里只在我们发出睡 / 醒命令、平台还没确认到位的那段记 transition。
"""
import contextlib
import contextvars
import logging
import os
import time

from agent.background import pace
from agent.common import db
from agent.compute import lifecycle, providers

_log = logging.getLogger(__name__)
CELL_WAKE_TIMEOUT = 30
VM = "sandbox"            # 界面上说的「VM」：主沙箱 cell，命令都在它里面跑
ASLEEP = "sleeping"
TRANSITION_MAX_S = 100    # 启停各最多等 60 秒，唤醒再探活 30 秒；更老的切换标记当残留


# 眼下这次工具调用有没有把一台「登记醒着、其实断了」的重新拉起来。ensure_awake 写，recovery.py 读
_rescued: contextvars.ContextVar[bool] = contextvars.ContextVar("rescued", default=False)


def take_rescued() -> bool:
    was = _rescued.get()
    _rescued.set(False)
    return was


def idle_minutes() -> float:
    return float(os.environ.get("CELL_IDLE_SLEEP_MINUTES", "15"))


def probe(cell: str) -> dict:
    """经 provider 接口探一个 cell，返回里没有 error 就是通了。"""
    return providers.hatchos().probe(cell)


def touch(cell: str) -> None:
    """工具调用成功后刷新活动时间。没刷上不影响这次调用，最多早睡一会儿，下次调用会自动唤醒。"""
    try:
        with db.connect() as c:
            c.execute("update cell_activity set last_activity_at=now(), updated_at=now() "
                      "where cell=%s", (cell,))
    except Exception as exc:
        _log.warning("cell %s 的活动时间没刷上：%s", cell, exc)


def _clear_transition(cell: str, kind: str) -> None:
    try:
        with db.connect() as c:
            c.execute("update cell_activity set transition=null, transition_at=null "
                      "where cell=%s and transition=%s", (cell, kind))
    except Exception as exc:   # 只影响界面显示，过 TRANSITION_MAX_S 秒自动不算数
        _log.warning("cell %s 的切换标记没清掉：%s", cell, exc)


def _mark_waking(cell: str) -> None:
    try:
        with db.connect() as c:
            c.execute("update cell_activity set transition='waking', transition_at=now() "
                      "where cell=%s and state='sleeping'", (cell,))
    except Exception as exc:   # 只影响界面显示
        _log.warning("cell %s 的唤醒标记没写上：%s", cell, exc)


def _start_and_wait_ready(cell: str) -> str | None:
    """启动并等到探得通。成功返回 None，否则返回给模型看的原因。"""
    t0 = time.monotonic()
    err = providers.hatchos().start(cell)
    if err:
        _log.warning("cell %s 唤醒失败：%s", cell, err)
        return f"cell 唤醒失败：{cell} 启动不了（{err}），本次操作没有执行。"
    while "error" in probe(cell):
        if time.monotonic() - t0 > CELL_WAKE_TIMEOUT:
            _log.warning("cell %s 唤醒超时", cell)
            return f"cell 唤醒超时：{cell} 在 {CELL_WAKE_TIMEOUT} 秒内没有就绪，本次操作没有执行。"
        time.sleep(0.5)
    err = providers.hatchos().read_files(cell)
    if err:
        _log.warning("cell %s 醒了但读不到文件：%s", cell, err)
        return f"{cell} 醒了，但它的文件没有挂好（{err}），本次操作没有执行。"
    return None


def _make_sure_up(cell: str, host_was_asleep: bool, t0: float) -> str | None:
    """登记醒着的，核一眼是不是真醒着：没走休眠流程就停了的（被杀、死机），重新拉起来，文件挂回原来那份。
    整台刚醒时，容器跟着回来了，但里面的程序不一定已经能接话，也要等它。"""
    died = not host_was_asleep and providers.hatchos().is_up(cell) is False
    if not (died or host_was_asleep):
        return None
    failed = _start_and_wait_ready(cell)
    if failed:
        return failed
    _attached(cell, "vm" if host_was_asleep else "cell", t0)
    if died:
        _log.warning("cell %s 登记醒着、其实断了，已重新拉起来", cell)
        _rescued.set(True)
    return None


def ensure_awake(cell: str) -> str | None:
    """动一个 cell 之前先过这里。返回 None 表示放行，返回字符串是给模型的错误。
    running 时顺手刷活动时间：这条 update 与停机抢同一把行锁，
    所以不会出现「刚查到 running、转眼就被停」。
    查不到登记就不放行，和审批一样：不知道它醒没醒，也没占住那把锁，可能正打在停机途中。"""
    t0 = time.monotonic()
    try:
        host_was_asleep = providers.hatchos().wake_host(cell)
    except RuntimeError as exc:
        _log.warning("cell %s 所在的机器没叫醒：%s", cell, exc)
        return f"{exc}，本次操作没有执行。"
    try:
        with db.connect() as c:
            if c.execute("update cell_activity set last_activity_at=now(), updated_at=now() "
                         "where cell=%s and state='running' returning 1", (cell,)).fetchone():
                return _make_sure_up(cell, host_was_asleep, t0)
            row = c.execute("select state from cell_activity where cell=%s",
                            (cell,)).fetchone()
    except Exception as exc:
        _log.warning("查不到 cell %s 的睡醒登记，不放行：%s", cell, exc)
        return f"后台暂时查不到 {cell} 是睡着还是醒着，为安全起见，本次操作没有执行。可以稍后再试。"
    if not row:
        _log.warning("cell %s 没有睡醒登记，不放行", cell)
        return f"{cell} 没有睡醒登记，不知道它能不能用，为安全起见，本次操作没有执行。"
    if row[0] == "running":   # 刚才还睡着，这一瞬间被别的调用叫醒了
        return None
    _mark_waking(cell)
    failed = _start_and_wait_ready(cell)
    if failed:
        _clear_transition(cell, "waking")
        return failed
    try:
        with db.connect() as c:
            c.execute("update cell_activity set state='running', transition=null, transition_at=null, "
                      "last_activity_at=now(), updated_at=now() where cell=%s", (cell,))
    except Exception as exc:
        # cell 确实醒了，放行；state 仍是 sleeping，下次调用再走一遍幂等唤醒
        _log.warning("cell %s 已唤醒但状态没写回：%s", cell, exc)
    _log.warning("cell %s 已唤醒，用时 %.1f 秒", cell, time.monotonic() - t0)
    _attached(cell, "vm" if host_was_asleep else "cell", t0)
    pace.wake("cell_woken")   # 新醒的 cell 要进休眠判定，协调器按它重算下次检查时间
    return None


def _attached(cell: str, scope: str, t0: float) -> None:
    """从要用它到读到文件花了多久。只记主沙箱：同伴的那几间不挂这份文件。"""
    if cell == VM:
        lifecycle.record("attach", scope, time.monotonic() - t0)


def correct_record_to_running(cell: str) -> None:
    """容器醒着但登记是 sleeping（上次唤醒没写回）：先对齐，否则睡不下去。"""
    with db.connect() as c:
        c.execute("update cell_activity set state='running' where cell=%s and state='sleeping' "
                  "and transition is null", (cell,))


@contextlib.contextmanager
def held_asleep(cell: str):
    """让 cell 睡下，这段时间里谁也叫不醒它：要叫醒的会在 _mark_waking 等这把行锁，等完再起。"""
    _, failed = sleep_cell(cell, 0)
    if failed:
        raise RuntimeError(f"没能先停下 {cell}：{failed}")
    with db.connect() as c:
        if not c.execute("select 1 from cell_activity where cell=%s and state='sleeping' and (transition is null "
                         "or transition_at < now() - make_interval(secs => %s)) for update",
                         (cell, TRANSITION_MAX_S)).fetchone():
            raise RuntimeError(f"{cell} 正被用着或正在切换，没有动它，稍后再试")
        yield


def files_let_go(area: str):
    """这处文件要整个换成另一版：挂着它的那台机器先睡下。你的文件没有机器挂着。"""
    return held_asleep(VM) if area == "sandbox" else contextlib.nullcontext()


@contextlib.contextmanager
def _cloud_switching(compute: str, kind: str):
    """从发出命令到平台确认到位（或失败）为止，标着正在切换。记在库里：几个副本轮流答面板，都要看得到。"""
    try:
        with db.connect() as c:
            c.execute("update cell_activity set transition=%s, transition_at=now(), updated_at=now() "
                      "where cell=%s", (kind, compute))
    except Exception as exc:   # 只影响界面显示
        _log.warning("%s 的切换标记没写上：%s", compute, exc)
    try:
        yield
    finally:
        try:
            with db.connect() as c:   # updated_at 告诉各副本：在这之前看到的状态不算数了
                c.execute("update cell_activity set transition=null, transition_at=null, updated_at=now() "
                          "where cell=%s and transition=%s", (compute, kind))
        except Exception as exc:   # 过 TRANSITION_MAX_S 秒自动不算数
            _log.warning("%s 的切换标记没清掉：%s", compute, exc)


def wake_cloud(compute: str) -> str | None:
    """在外部服务的机器上动手之前：睡着就先叫醒，等平台说醒好了再放行。没配好、还没建的不在这里管，执行时会说清楚。
    compute 是端名（providers.CLOUD），也是 cell_activity 里只记 transition 的那一行。"""
    if providers.missing(compute) or providers.cloud_state(compute, max_age_s=0) != "sleeping":
        return None
    with _cloud_switching(compute, "waking"):
        err = providers.cloud(compute).start("sandbox")
    if err:
        _log.warning("%s 的机器唤醒失败：%s", compute, err)
        return f"要用的那台机器没有叫醒（{err}），本次操作没有执行。"
    return None


def renew_cloud(compute: str) -> str | None:
    """换一台新机器，接上同一个 ~。成功是 None，否则是原因。"""
    with _cloud_switching(compute, "waking"):
        try:
            providers.cloud(compute).renew("sandbox")
        except Exception as exc:
            _log.warning("%s 没换成新机器：%s", compute, exc)
            return str(exc)[:200]
    return None


def sleep_cloud(compute: str) -> str | None:
    """让那台机器现在就睡，等平台说睡下了才返回。成功是 None，否则是原因。"""
    with _cloud_switching(compute, "sleeping"):
        return providers.cloud(compute).stop("sandbox")


def sleep_cell(cell: str, idle_s: float) -> tuple[bool, str | None]:
    """闲置满 idle_s 秒就停掉。返回 (这次是否睡下, 失败原因)；没到时间或正被占用是 (False, None)。
    停机期间一直握着该行的锁，此时来的工具调用会等到停完、看见 sleeping 再唤醒，
    不会打到半停的容器。"""
    due = "cell=%s and state='running' and now() - last_activity_at >= make_interval(secs => %s)"
    args = (cell, idle_s)
    with db.connect() as c:   # 单独提交，停机那几秒里界面才看得到
        if not c.execute("update cell_activity set transition='sleeping', transition_at=now() "
                         f"where {due} returning 1", args).fetchone():
            return False, None
    slept = False
    try:
        with db.connect() as c:
            if not c.execute(f"select 1 from cell_activity where {due} "
                             "for update skip locked", args).fetchone():
                return False, None
            t0 = time.monotonic()
            err = providers.hatchos().stop(cell)
            if err:
                return False, err
            took = time.monotonic() - t0
            c.execute("update cell_activity set state='sleeping', transition=null, transition_at=null, "
                      "updated_at=now() where cell=%s", (cell,))
        slept = True
        if cell == VM:
            lifecycle.record("release", "cell", took)
        return True, None
    finally:
        if not slept:
            _clear_transition(cell, "sleeping")
