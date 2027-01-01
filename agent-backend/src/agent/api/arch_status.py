"""界面「架构状态」面板：整台 VM 和里面的沙箱睡着还是醒着、文件层连着没有、最近真的做过什么，以及「休眠」「唤醒」按钮。只看不动：面板每秒来问一次，绝不因此叫醒 VM。

全部现查，读不到就说读不到。各容器的镜像、端口、路径在 arch_info.py。
"""
import concurrent.futures
import contextvars
import logging
import time
import urllib.error

from agent.common import db
from agent.compute import cells, computes, machine, providers
from agent.subagents import subconversations
from integrations.hatchos import platform_client
from integrations.r2 import home_client

_log = logging.getLogger(__name__)
RECENT_MAX = 3
PLACES = ("vm", "cloud", "microvm", "fs")   # 动作记在哪一处
_pool = concurrent.futures.ThreadPoolExecutor(12, "arch")


def vm_state(state: str | None, transition: str | None, age_s: float | None, up: bool | None) -> str:
    """纯函数：登记 + 容器实况 → 显示哪个状态。两者对不上时以容器实况为准。"""
    if transition and age_s is not None and age_s < cells.TRANSITION_MAX_S:
        return "waking" if transition == "waking" else "going_to_sleep"
    if up is None:
        return "unknown"
    if up:
        return "running"
    return "sleeping" if state == "sleeping" else "stopped"   # stopped：没走休眠流程就停了


def _recents(c, tid: str, subs: list[str]) -> dict[str, list[dict]]:
    """各处最近真的发生过的动作，新的在前。来自 loop_events 的 touched 记录（执行成功后才写）。
    各端的命令只要这条对话自己跑的，和它派出去的任务（subs）跑的；文件（fs）是大家共用的，不分对话。
    一句查完：面板每秒来问，每多一句就多两趟来回。"""
    rows = c.execute("select t.target, e.* from unnest(%s::text[]) as t(target) cross join lateral ("
                     "select id, ts, payload->>'op', payload->>'detail' from loop_events "
                     "where kind='touched' and payload->>'target'=t.target "
                     "and (t.target='fs' or thread_id=%s or payload->>'sub_id' = any(%s)) order by id desc limit %s) e",
                     (list(PLACES), tid, subs, RECENT_MAX)).fetchall()
    out = {place: [] for place in PLACES}
    for place, id_, at, op, detail in rows:
        out[place].append({"id": id_, "at": at.isoformat(), "op": op, "detail": detail})
    return {place: sorted(found, key=lambda r: -r["id"]) for place, found in out.items()}


def _last_cut(c, tid: str, subs: list[str]) -> dict | None:
    """这条对话（和它派出去的任务）最近一次机器断开又接上。没有就是 None。"""
    row = c.execute("select ts, payload from loop_events where kind='cut_off' and (thread_id=%s or payload->>'sub_id' = any(%s)) "
                    "order by id desc limit 1", (tid, subs)).fetchone()
    return row and {"at": row[0].isoformat(), **{k: row[1].get(k) for k in ("env", "during", "command", "apart", "saved", "files", "seconds", "error")}}


def _activity(tid: str) -> dict:
    """读不到就给 None，界面照实说读不到，不当成「没有动作」。
    各端的命令只列这条对话的（含它派出去的任务），别的对话在跑什么不混进来；文件层是大家共用的，不分对话。"""
    try:
        with db.connect() as c:
            subs = subconversations.ids_of(c, tid) if tid else []
            return {"compute": computes.of_thread(c, tid) if tid else None, "cut": _last_cut(c, tid, subs) if tid else None,
                    **_recents(c, tid, subs)}
    except Exception as exc:
        _log.warning("读最近动作失败：%s", exc)
        return dict.fromkeys(("compute", "cut", *PLACES))


def _records() -> dict[str, tuple]:
    """HatchOS VM 和外部服务那两端的登记一次读齐：面板每秒都来问，少开一次库连接就少漏看一次短暂的切换。
    每行是 (登记的状态, 正在切换, 切换了几秒, 登记改过几秒了, 最近活动, 改动时间)。"""
    with db.connect() as c:
        rows = c.execute("select cell, state, transition, extract(epoch from now() - transition_at)::float8, "
                         "extract(epoch from now() - updated_at)::float8, last_activity_at, updated_at "
                         "from cell_activity where cell = any(%s)", ([cells.VM, *providers.CLOUD],)).fetchall()
    return {r[0]: r[1:] for r in rows}


def _vm(records: dict[str, tuple]) -> dict:
    state, transition, age, _, used, changed = records.get(cells.VM) or (None,) * 6
    whole = machine.state()
    shown = (vm_state(state, transition, age, providers.hatchos().is_up(cells.VM)) if whole == "awake"
             else machine.cell_state(state, whole))
    return {"cell": cells.VM, "idle_sleep_minutes": cells.idle_minutes(), "state": shown,
            "last_activity_at": used and used.isoformat(), "changed_at": changed and changed.isoformat()}


def _cloud(records: dict[str, tuple], compute: str) -> str:
    """外部服务那一端的机器：我们发了睡 / 醒命令、平台还没确认到位时报正在切换，其余问平台。
    平台的状态查询没有中间状态：刚开始醒就报 running，刚开始睡就报 cold。"""
    _, transition, age, since_change, *_ = records.get(compute) or (None,) * 6
    if transition and age is not None and age < cells.TRANSITION_MAX_S:
        return vm_state(None, transition, age, None)
    # 切换完之前看到的不算数。登记读不到就按平常的记几秒
    return providers.cloud_state(compute) if since_change is None else providers.cloud_state(compute, max_age_s=since_change)


def _fs() -> dict:
    """文件层：真去列一次家目录根（只读），不经过沙箱。
    它直接跑在 Mac 上，不随整台 VM 睡；只有部署成同一台时才会跟着睡，那不是故障。"""
    switching = ("asleep", "waking", "going_to_sleep")
    whole = platform_client.state(home_client.url())
    if whole in switching:
        return {"state": whole}
    seen = _look_at_home()
    if seen["state"] == "disconnected":   # 刚才还醒着、一问就断：先看是不是正好开始停，别把睡下说成故障
        whole = platform_client.state(home_client.url())
    return {"state": whole} if whole in switching else seen


def _look_at_home() -> dict:
    t0 = time.monotonic()
    try:
        home_client.request("/list?path=.", timeout=4, look=True)
        return {"state": "connected", "latency_ms": round((time.monotonic() - t0) * 1000)}
    except urllib.error.HTTPError as exc:
        return {"state": "disconnected", "reason": f"文件服务报错 HTTP {exc.code}"}
    except Exception:
        return {"state": "disconnected", "reason": "文件服务没有响应"}


def _records_and_vm() -> tuple[dict, dict]:
    records = {}
    try:
        records = _records()
        return records, _vm(records)
    except Exception as exc:
        _log.warning("读 VM 状态失败：%s", exc)
        return records, {"cell": cells.VM, "state": "unknown"}


def _at_once(*fns) -> list:
    """几件互不相干的查询同时做，总时间是最慢的那件，不是加起来。登录者身份一起带过去。"""
    waiting = [_pool.submit(contextvars.copy_context().run, fn) for fn in fns]
    return [w.result() for w in waiting]


def arch_status(tid: str = "") -> dict:
    """tid 是界面上打开的对话：选哪个算力端、最近跑过哪些命令是按对话的，其余是全局实况。"""
    (records, vm), act, fs, whole, ends = _at_once(
        _records_and_vm, lambda: _activity(tid), _fs, machine.view, computes.options)
    return {"machine": whole, "vm": {**vm, "recent": act["vm"]},
            "compute": {"current": act["compute"], "options": ends,
                        "machine": _cloud(records, act["compute"]) if act["compute"] in providers.CLOUD else None,
                        "recent": {end: act[end] for end in providers.CLOUD}},
            "cut": act["cut"], "fs": {**fs, "recent": act["fs"]}}


def _busy() -> str | None:
    return machine.busy()


def switch_machine(up: bool) -> tuple[dict, int]:
    """界面上整台 VM 的「唤醒」「休眠」按钮，等平台层办完才返回。"""
    now = machine.state()
    if now == ("awake" if up else "asleep"):
        return arch_status(), 200
    if now != ("asleep" if up else "awake"):
        return {"error": "整台 VM 正在切换状态或状态不明，稍后再试。"}, 409
    try:
        why = platform_client.wake() if up else machine.sleep_now()
    except Exception as exc:
        _log.warning("手动开关整台 VM 失败：%s: %s", type(exc).__name__, exc)
        return {"error": f"{'唤醒' if up else '休眠'}没有成功：后台暂时连不上。"}, 503
    if why:
        return {"error": why if why.endswith("。") else f"{'唤醒' if up else '休眠'}没有成功：{why}"}, 409
    _log.warning("整台 VM 由用户在界面上手动%s", "唤醒" if up else "休眠")
    return arch_status(), 200


def renew_machine() -> tuple[dict, int]:
    """界面上的「换一台」：整台 VM 换成新的，数据盘和 R2 里的文件都不动。"""
    try:
        why = machine.renew_now()
    except Exception as exc:
        _log.warning("换一台新 VM 失败：%s: %s", type(exc).__name__, exc)
        return {"error": "没有换成：后台暂时连不上。"}, 503
    if why:
        return {"error": why if why.endswith("。") else f"没有换成：{why}"}, 409
    _log.warning("整台 VM 由用户在界面上换成了新的一台")
    return arch_status(), 200


def sleep_cloud(compute: str, tid: str) -> tuple[dict, int]:
    """界面上让外部服务那一端的机器睡下。平台闲置一会儿自己也会停，这只是提前。"""
    if compute not in providers.CLOUD:
        return {"error": "没有这一端。"}, 404
    try:
        why = providers.missing(compute)
        if why:
            return {"error": why}, 409
        now = _cloud(_records(), compute)
        if now in ("sleeping", "absent"):
            return arch_status(tid), 200
        if now != "running":
            return {"error": f"{computes.LABEL[compute]} 正在切换状态或状态不明，稍后再试。"}, 409
        why = _busy()
        if why:
            return {"error": why}, 409
        owner = db.current_uid.set(None)   # 鉴权中间件已确认是主人；cell_activity 只许后台身份写
        try:
            err = cells.sleep_cloud(compute)
        finally:
            db.current_uid.reset(owner)
    except Exception as exc:
        _log.warning("让 %s 的机器休眠失败：%s: %s", compute, type(exc).__name__, exc)
        return {"error": "休眠没有成功：后台暂时连不上。"}, 503
    return ({"error": f"休眠没有成功：{err}"}, 502) if err else (arch_status(tid), 200)


def renew_cloud(compute: str, tid: str) -> tuple[dict, int]:
    """界面上的「换一台」：删掉现在这台，开一台新的，接上同一个 ~。只有文件不跟着机器走的那端能换。"""
    if compute not in providers.CLOUD:
        return {"error": "没有这一端"}, 404
    why = providers.missing(compute) or _busy()
    if why or not providers.cloud(compute).renewable:
        return {"error": why or "这一端的文件在机器自己的盘上，换了就没了，所以不能换。"}, 409
    owner = db.current_uid.set(None)   # 同上
    try:
        err = cells.renew_cloud(compute)
    finally:
        db.current_uid.reset(owner)
    return ({"error": f"没有换成：{err}"}, 502) if err else (arch_status(tid), 200)


def hibernate() -> tuple[dict, int]:
    """界面「休眠」按钮：不等闲置时间，立刻走正式休眠流程。返回 (响应, HTTP 码)。"""
    # 鉴权中间件已确认是主人；cell_activity 只许后台身份写。只影响本次调用所在的上下文副本
    db.current_uid.set(None)
    try:
        now = _vm(_records())["state"]
        if now == "sleeping":
            return arch_status(), 200
        if now != "running":
            return {"error": "沙箱正在切换状态或状态不明，稍后再试。"}, 409
        why = _busy()
        if why:
            return {"error": why}, 409
        cells.correct_record_to_running(cells.VM)
        slept, err = cells.sleep_cell(cells.VM, 0)
    except Exception as exc:
        _log.warning("手动休眠失败：%s: %s", type(exc).__name__, exc)
        return {"error": "休眠没有成功：后台暂时连不上。"}, 503
    if err:
        _log.warning("手动休眠失败：%s", err)
        return {"error": "休眠没有成功：沙箱停不下来。"}, 502
    if not slept:
        return {"error": "沙箱刚好被用到，没有休眠，请再试一次。"}, 409
    _log.warning("cell %s 由用户在界面上手动休眠", cells.VM)
    return arch_status(), 200
