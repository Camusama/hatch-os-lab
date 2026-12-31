"""算力端：这条对话的命令在哪跑（对照 MiniMax Code，见 docs/compute-switch.md）。

  microvm  E2B                   外部服务上的微型虚拟机，用完就停；文件不在机器里，存在 R2，配好了才能选
  sandbox  HatchOS VM（默认）    本机的一个容器，完整的 Linux
  cloud    Sprites               一台云端整机，文件同样存在 R2，配好了才能选

各端是独立的环境，文件互相看不见，也不同步；换端只换以后的命令在哪跑，不搬文件。
E2B 和 Sprites 走同一套接法（integrations/rented.py）：机器可以睡、可以换，文件一直在 R2。
按对话存在 thread_compute；派出去的任务在登记时定死，之后主对话再切也不影响它。
"""
import logging

from agent.common import db, runctx
from agent.compute import providers
from agent.subagents import subconversations
from integrations import lg_client

_log = logging.getLogger(__name__)
DEFAULT = "sandbox"
LABEL = {"microvm": "E2B", "sandbox": "HatchOS VM", "cloud": "Sprites"}
_AREA = {"main": "sandbox", "microvm": "microvm", "cloud": "cloud"}   # 命令跑的环境 → 它的 /workspace 在 files_client 的哪一处
BUSY = "这条对话正在回复，或停着等你批准。等它结束再切。"


class Unavailable(Exception):
    """选不了，原因直接给人看。"""


def current() -> str:
    """当前 run 用哪个端。查不到就抛异常，调用方不许猜。"""
    return _chosen(runctx.thread_id(), runctx.sub_id())


def _chosen(tid: str, sub_id: str) -> str:
    if not tid:
        return DEFAULT
    with db.connect() as c:
        row = (c.execute("select provenance->>'compute' from subconversations where id=%s", (sub_id,)) if sub_id else
               c.execute("select compute from thread_compute where thread_id=%s", (tid,))).fetchone()
    return row[0] if row and row[0] else DEFAULT


def where(tid: str, sub_id: str, env: str) -> str:
    """那条对话里的一次调用实际在哪个环境跑，和 pin_env 当时定下的一样。"""
    chosen = _chosen(tid, sub_id)
    return env if env.startswith("fork-") or chosen == DEFAULT else chosen


def _home_of(env: str) -> str | None:
    """fork-<id> 归哪一端；查不到是 None，交给执行层去说清楚。"""
    try:
        with db.connect() as c:
            row = c.execute("select container from forks where id=%s", (env,)).fetchone()
        return providers.compute_of_handle(row[0]) if row else None
    except Exception as exc:
        _log.warning("查不到 %s 归哪一端：%s", env, exc)
        return None


def wrong_end(env: str, compute: str) -> str | None:
    """这台复制出来的机器不在这一端时，给出原因。"""
    owner = _home_of(env)
    if owner and owner != compute:
        return f"没有执行：这条对话现在用的是 {LABEL[compute]}，{env} 是 {LABEL[owner]} 那边的。要用它，先切回 {LABEL[owner]}。"
    return None


def _pick(env: str) -> tuple[str, str | None]:
    """(这次在哪个环境跑, 不能跑的原因)。env 是模型传的：main、fork-<id> 或空。"""
    env = env or "main"
    try:
        compute = current()
    except Exception as exc:
        _log.warning("查不到这条对话用哪个算力端，不执行：%s", exc)
        return env, "后台暂时查不到这条对话的命令该在哪跑，为安全起见没有执行。可以稍后再试。"
    if compute not in LABEL:
        return env, "没有执行：这个任务当初派到的那一端已经去掉了。照实告诉用户，要做的话重新派一次。"
    if env.startswith("fork-"):
        return env, wrong_end(env, compute)
    if compute == DEFAULT:
        return env, (None if env not in LABEL else
                     f"没有执行：这条对话现在用的是 {LABEL[DEFAULT]}。用户要求换到 {LABEL[env]} 时，先用 switch_compute 切。")
    if env not in ("main", compute):
        return env, f"没有执行：这条对话现在用的是 {LABEL[compute]}，{env} 是 {LABEL[DEFAULT]} 那边的。要用它，先切回 {LABEL[DEFAULT]}。"
    return compute, None


def pin_env(env: str = "main", **_) -> dict | str:
    """给要动机器的工具用：过闸之前把端定下来，审批卡上写的和真正执行的是同一个端。"""
    where, refusal = _pick(env)
    return refusal or {"env": where}


def pin_files() -> dict | str:
    """给不经机器、直接改 /workspace 的工具用：这条对话那台机器的文件在存储服务的哪一处。复制出来的不行：文件在它自己盘上。"""
    where, refusal = _pick("main")
    if refusal:
        return refusal
    fork = subconversations.agent_and_env(runctx.sub_id())[1] if runctx.sub_id() else ""
    if fork.startswith("fork-"):
        return f"没有执行：这个任务用的是复制出来的 {fork}，它的文件用 sandbox_exec（带 env）看和改。"
    return {"area": _AREA[where]}


def machine_env() -> str:
    """闸门之前的只读预查用：现在说的是哪台机器。查不到按 HatchOS VM 算，真正动手前 pin_env 会再查、查不到就不做。"""
    try:
        now = current()
    except Exception:
        return "main"
    return now if now in providers.CLOUD else "main"


def options() -> list[dict]:
    """各端此刻能不能选。"""
    out = []
    for name, label in LABEL.items():
        why = providers.missing(name)
        out.append({"id": name, "label": label, "ready": not why, "reason": why})
    return out


def cloud_name() -> str:
    """Sprites 主机器的名字，和命令里 hostname 答的一致，免得助手认不出自己在哪。"""
    return providers.cloud_name()


def of_thread(c, tid: str) -> str | None:
    """界面上这条对话选的端；不是界面上的对话返回 None。"""
    row = c.execute("select coalesce(t.compute, %s) from conversations v left join thread_compute t "
                    "using (thread_id) where v.thread_id=%s", (DEFAULT, tid)).fetchone()
    return row[0] if row else None


def switch(tid: str, compute: str) -> None:
    """切换。选不了抛 Unavailable。"""
    if compute not in LABEL:
        raise Unavailable(f"只能选 {' / '.join(LABEL)}。")
    why = providers.missing(compute)
    if why:
        raise Unavailable(f"{LABEL[compute]} 现在选不了：{why}。")
    with db.connect() as c:
        if of_thread(c, tid) is None:
            raise Unavailable("这条对话不能切换。")
        c.execute("insert into thread_compute (thread_id, compute) values (%s, %s) on conflict (thread_id) "
                  "do update set compute=excluded.compute, updated_at=now()", (tid, compute))
    runctx.record_event_to(tid, "compute_switched", to=compute)


def switch_by_owner(tid: str, compute: str) -> tuple[dict, int]:
    """主人在面板上点的。正在回复或停在审批卡上时不许切：批到一半换端，卡上写的就不作数了。"""
    try:
        if lg_client.has_active_run(tid) or lg_client.pending_interrupts(lg_client.get(f"/threads/{tid}/state", timeout=8)):
            return {"error": BUSY}, 409
        switch(tid, compute)
    except Unavailable as exc:
        return {"error": str(exc)}, 409
    except Exception as exc:
        _log.warning("切换算力端失败：%s", exc)
        return {"error": "没有切换：后台暂时连不上。"}, 503
    return {"compute": compute}, 200
