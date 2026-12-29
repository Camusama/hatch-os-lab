"""cell 的睡与醒，以及界面「架构状态」读的真实现状。

从 graph.py 抽出来，是因为 hub 接口也要用，而 hub 不能 import graph（会再起一份协调器）。
睡只有 sleep_cell 一条路：协调器的闲置休眠、tools/cell_sleep_drill.py、界面上的「休眠」按钮都走它。
启停与探测的机器活一律经 agent.vmprovider。
cell_activity.state 只有 running / sleeping；正在切换时另记 transition（waking / sleeping），只供显示，
不参与任何放行判断。
"""
import json
import logging
import os
import time
import urllib.error
import urllib.request

from agent import db, vmprovider

_log = logging.getLogger(__name__)
CELL_WAKE_TIMEOUT = 30
VM = "sandbox"            # 界面上说的「VM」：主沙箱 cell，命令都在它里面跑
TRANSITION_MAX_S = 100    # 启停各最多等 60 秒，唤醒再探活 30 秒；更老的标记当残留，不显示
BUSY_MAX_AGE_S = 900      # 与协调器判 stalled 的 15 分钟一致，更老的 busy 当残留


def lifecycle(verb: str, cell: str) -> str | None:
    """经 provider 接口启停一个 cell。成功返回 None，失败返回原因。"""
    p = vmprovider.provider_for(cell)
    return p.start(cell) if verb == "start" else p.stop(cell)


def probe(cell: str) -> dict:
    """经 provider 接口探一个 cell，返回里没有 error 就是通了。"""
    return vmprovider.provider_for(cell).probe(cell)


def touch(cell: str) -> None:
    """工具调用成功后刷新活动时间；失败静默。"""
    try:
        with db.connect() as c:
            c.execute("update cell_activity set last_activity_at=now(), updated_at=now() "
                      "where cell=%s", (cell,))
    except Exception:
        pass


def _clear_transition(cell: str, kind: str) -> None:
    try:
        with db.connect() as c:
            c.execute("update cell_activity set transition=null, transition_at=null "
                      "where cell=%s and transition=%s", (cell, kind))
    except Exception:
        pass


def ensure_awake(cell: str) -> str | None:
    """调用 edge 前先过这里。返回 None 表示放行，返回字符串是给模型的错误。
    running 时顺手刷活动时间：这条 update 与停机抢同一把行锁，
    所以不会出现「刚查到 running、转眼就被停」。查不到登记也放行。"""
    try:
        with db.connect() as c:
            if c.execute("update cell_activity set last_activity_at=now(), updated_at=now() "
                         "where cell=%s and state='running' returning 1", (cell,)).fetchone():
                return None
            row = c.execute("select state from cell_activity where cell=%s",
                            (cell,)).fetchone()
    except Exception:
        return None
    if not row or row[0] != "sleeping":
        return None
    t0 = time.monotonic()
    try:
        with db.connect() as c:
            c.execute("update cell_activity set transition='waking', transition_at=now() "
                      "where cell=%s and state='sleeping'", (cell,))
    except Exception:
        pass   # 只影响界面显示
    err = lifecycle("start", cell)
    if err:
        _clear_transition(cell, "waking")
        _log.warning("cell %s 唤醒失败：%s", cell, err)
        return f"cell 唤醒失败：{cell} 启动不了（{err}），本次操作没有执行。"
    while "error" in probe(cell):
        if time.monotonic() - t0 > CELL_WAKE_TIMEOUT:
            _clear_transition(cell, "waking")
            _log.warning("cell %s 唤醒超时", cell)
            return f"cell 唤醒超时：{cell} 在 {CELL_WAKE_TIMEOUT} 秒内没有就绪，本次操作没有执行。"
        time.sleep(0.5)
    try:
        with db.connect() as c:
            c.execute("update cell_activity set state='running', transition=null, transition_at=null, "
                      "last_activity_at=now(), updated_at=now() where cell=%s", (cell,))
    except Exception as exc:
        # cell 确实醒了，放行；state 仍是 sleeping，下次调用再走一遍幂等唤醒
        _log.warning("cell %s 已唤醒但状态没写回：%s", cell, exc)
    _log.warning("cell %s 已唤醒，用时 %.1f 秒", cell, time.monotonic() - t0)
    from agent import pace
    pace.wake("cell_woken")   # 新醒的 cell 要进休眠判定，协调器按它重算下次检查时间
    return None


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
            err = lifecycle("stop", cell)
            if err:
                return False, err
            c.execute("update cell_activity set state='sleeping', transition=null, transition_at=null, "
                      "updated_at=now() where cell=%s", (cell,))
        slept = True
        return True, None
    finally:
        if not slept:
            _clear_transition(cell, "sleeping")


# ------------------------------------------------------------------ 界面「架构状态」

def vm_state(state: str | None, transition: str | None, age_s: float | None, up: bool | None) -> str:
    """纯函数：登记 + 容器实况 → 显示哪个状态。两者对不上时以容器实况为准。"""
    if transition and age_s is not None and age_s < TRANSITION_MAX_S:
        return "waking" if transition == "waking" else "going_to_sleep"
    if up is None:
        return "unknown"
    if up:
        return "running"
    return "sleeping" if state == "sleeping" else "stopped"   # stopped：没走休眠流程就停了


RECENT_MAX = 3


def _recent(c, target: str) -> list[dict]:
    """最近真的发生过的动作，新的在前。来自 loop_events 的 touched 记录（执行成功后才写）。"""
    rows = c.execute("select id, ts, payload->>'op', payload->>'detail' from loop_events "
                     "where kind='touched' and payload->>'target'=%s order by id desc limit %s",
                     (target, RECENT_MAX)).fetchall()
    return [{"id": r[0], "at": r[1].isoformat(), "op": r[2], "detail": r[3]} for r in rows]


def _activity() -> dict:
    """读不到就给 None，界面照实说读不到，不当成「没有动作」。"""
    try:
        with db.connect() as c:
            return {t: _recent(c, t) for t in ("vm", "fs")}
    except Exception as exc:
        _log.warning("读最近动作失败：%s", exc)
        return {"vm": None, "fs": None}


def idle_minutes() -> float:
    return float(os.environ.get("CELL_IDLE_SLEEP_MINUTES", "15"))


def _vm() -> dict:
    out = {"cell": VM, "last_activity_at": None, "changed_at": None,
           "idle_sleep_minutes": idle_minutes()}
    up = vmprovider.provider_for(VM).is_up(VM)
    with db.connect() as c:
        r = c.execute("select state, transition, extract(epoch from now() - transition_at)::float8, "
                      "last_activity_at, updated_at from cell_activity where cell=%s", (VM,)).fetchone()
    if not r:
        return {**out, "state": vm_state(None, None, None, up)}
    return {**out, "state": vm_state(r[0], r[1], r[2], up),
            "last_activity_at": r[3] and r[3].isoformat(), "changed_at": r[4] and r[4].isoformat()}


def _home_get(path: str) -> dict:
    req = urllib.request.Request(
        os.environ.get("HOME_API_URL", "http://localhost:18083") + path,
        headers={"X-Home-Token": os.environ.get("HOME_API_TOKEN", "")})
    with urllib.request.urlopen(req, timeout=4) as r:
        return json.loads(r.read())


def _fs() -> dict:
    """文件层：真去列一次家目录根（只读），不经过 VM。
    卷没挂上时服务照样会答，但根是空的，不能算连着。"""
    t0 = time.monotonic()
    try:
        entries = _home_get("/list?path=.").get("entries") or []
        ms = round((time.monotonic() - t0) * 1000)
        if not entries:
            return {"state": "disconnected", "reason": "文件服务在，但家目录没有挂上"}
        waiting = sum(1 for r in _home_get("/staged").get("staged", []) if r.get("status") == "pending")
        return {"state": "connected", "latency_ms": ms, "pending_writes": waiting}
    except urllib.error.HTTPError as exc:
        return {"state": "disconnected", "reason": f"文件服务报错 HTTP {exc.code}"}
    except Exception:
        return {"state": "disconnected", "reason": "文件服务没有响应"}


def arch_status() -> dict:
    try:
        vm = _vm()
    except Exception as exc:
        _log.warning("读 VM 状态失败：%s", exc)
        vm = {"cell": VM, "state": "unknown"}
    act = _activity()
    return {"vm": {**vm, "recent": act["vm"]}, "fs": {**_fs(), "recent": act["fs"]}}


def _busy() -> str | None:
    """有活在跑就不能睡，否则会把跑到一半的命令掐断。"""
    import datetime as dt
    from agent import hub
    with db.connect() as c:
        if c.execute("select 1 from subconversations where status='running' limit 1").fetchone():
            return "有任务正在进行，等它结束再休眠。"
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=BUSY_MAX_AGE_S)
    rows = hub._http("POST", "/threads/search", {"status": "busy", "limit": 50}, timeout=8)
    if any(dt.datetime.fromisoformat(r["updated_at"]) >= cutoff for r in rows):
        return "有对话正在回复，等它说完再休眠。"
    return None


def hibernate() -> tuple[dict, int]:
    """界面「休眠」按钮：不等闲置时间，立刻走正式休眠流程。返回 (响应, HTTP 码)。"""
    # 鉴权中间件已确认是主人；cell_activity 只许后台身份写。只影响本次调用所在的上下文副本
    db.current_uid.set(None)
    try:
        now = _vm()["state"]
        if now == "sleeping":
            return arch_status(), 200
        if now != "running":
            return {"error": "VM 正在切换状态或状态不明，稍后再试。"}, 409
        why = _busy()
        if why:
            return {"error": why}, 409
        with db.connect() as c:   # 容器醒着但登记是 sleeping（上次唤醒没写回）：先对齐，否则睡不下去
            c.execute("update cell_activity set state='running' where cell=%s and state='sleeping' "
                      "and transition is null", (VM,))
        slept, err = sleep_cell(VM, 0)
    except Exception as exc:
        _log.warning("手动休眠失败：%s: %s", type(exc).__name__, exc)
        return {"error": "休眠没有成功：后台暂时连不上。"}, 503
    if err:
        _log.warning("手动休眠失败：%s", err)
        return {"error": "休眠没有成功：VM 停不下来。"}, 502
    if not slept:
        return {"error": "VM 刚好被用到，没有休眠，请再试一次。"}, 409
    _log.warning("cell %s 由用户在界面上手动休眠", VM)
    return arch_status(), 200
