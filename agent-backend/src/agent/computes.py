"""算力端：这条对话的命令在哪跑（对照 MiniMax Code，见 docs/compute-switch.md）。

  sandbox  沙箱（默认）    本机的一个容器
  host     本地电脑        经连接器在用户的 Mac 上跑，不在沙箱里
  cloud    云端            配好了才能选

各端是独立的环境，文件互相看不见，也不同步；换端只换以后的命令在哪跑，不搬文件。
按对话存在 thread_compute；派出去的任务在登记时定死，之后主对话再切也不影响它。
"""
import logging

from agent import db, lg_client, runctx, vmprovider

_log = logging.getLogger(__name__)
DEFAULT = "sandbox"
LABEL = {"sandbox": "沙箱", "host": "本地电脑", "cloud": "云端"}
BUSY = "这条对话正在回复，或停着等你批准。等它结束再切。"


class Unavailable(Exception):
    """选不了，原因直接给人看。"""


def current() -> str:
    """当前 run 用哪个端。查不到就抛异常，调用方不许猜。"""
    tid, sub_id = runctx.thread_id(), runctx.sub_id()
    if not tid:
        return DEFAULT
    with db.connect() as c:
        row = (c.execute("select provenance->>'compute' from subconversations where id=%s", (sub_id,)) if sub_id else
               c.execute("select compute from thread_compute where thread_id=%s", (tid,))).fetchone()
    return row[0] if row and row[0] else DEFAULT


def _pick(env: str) -> tuple[str, str | None]:
    """(这次在哪个环境跑, 不能跑的原因)。env 是模型传的：main、fork-<id> 或空。"""
    env = env or "main"
    try:
        compute = current()
    except Exception as exc:
        _log.warning("查不到这条对话用哪个算力端，不执行：%s", exc)
        return env, "后台暂时查不到这条对话的命令该在哪跑，为安全起见没有执行。可以稍后再试。"
    if compute == DEFAULT:
        return env, (None if env not in LABEL else
                     f"没有执行：这条对话现在用的是沙箱。用户要求换到{LABEL[env]}时，先用 switch_compute 切。")
    if env not in ("main", compute):
        return env, f"没有执行：这条对话现在用的是{LABEL[compute]}，{env} 是沙箱那边的。要用它，先切回沙箱。"
    return compute, None


def pin_env(env: str = "main", **_) -> dict | str:
    """给「跑命令」用：过闸之前把端定下来，审批卡上写的和真正执行的是同一个端。"""
    where, refusal = _pick(env)
    return refusal or {"env": where}


def sandbox_only(env: str = "main", **_) -> dict | str:
    """给只有沙箱才有的能力用：脚本型技能、存档、复制。"""
    where, refusal = _pick(env)
    if refusal:
        return refusal
    if where in LABEL:
        return (f"没有执行：这个功能只在沙箱里有，这条对话现在用的是{LABEL[where]}。"
                "告诉用户要先切回沙箱；用户同意再切，不要自己切。")
    return {}


def options() -> list[dict]:
    """各端此刻能不能选。"""
    out = []
    for name, label in LABEL.items():
        why = vmprovider.missing(name)
        out.append({"id": name, "label": label, "ready": not why, "reason": why})
    return out


def of_thread(c, tid: str) -> str | None:
    """界面上这条对话选的端；不是界面上的对话返回 None。"""
    row = c.execute("select coalesce(t.compute, %s) from conversations v left join thread_compute t "
                    "using (thread_id) where v.thread_id=%s", (DEFAULT, tid)).fetchone()
    return row[0] if row else None


def switch(tid: str, compute: str) -> None:
    """切换。选不了抛 Unavailable。"""
    if compute not in LABEL:
        raise Unavailable(f"只能选 {' / '.join(LABEL)}。")
    why = vmprovider.missing(compute)
    if why:
        raise Unavailable(f"{LABEL[compute]}现在选不了：{why}。")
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
