"""拒收回落（deny fallback）：闸门拒绝时 loop 怎么继续，而不是整轮失败或原样重试死循环。

闸门（policy/gate.py::exec_gate）拒绝一次动作时，回给模型的不再是一句裸字符串，而是
结构化 JSON（作为这次工具调用的「结果」，不是异常）：

    {"denied": true, "action": "sandbox_exec", "reason": "sealed", "level": "sealed",
     "attempt": 1, "denials_this_turn": 1, "max_denials": 3,
     "hint": "换方案：……"}

三条硬规矩（常量见下，环境变量可覆盖；文档 docs/deny-fallback.md）：

  1. 拒收是结果不是故障：工具照常返回（带 denied:true），模型自己换方案继续，整轮不报错。
  2. 同一 (动作, 内容) 在同一轮里被拒后再提交，直接短路返回「已拒收，勿重试」，
     不再打到闸门/sentinel（防原样重试死循环）；短路也计入次数。
  3. 每轮拒收（含短路）累计达到 DENY_MAX_PER_TURN 次后，之后任何被闸门管的调用
     一律返回 exhausted:true + 「停止调用、向用户说明」，让模型收尾而不是继续撞墙。

「一轮」= 一次 run（用户发一条消息到助手答完）。账本按 thread 记在本进程内存里，
新 run 开始时（LoopEventHandler.on_chain_start）清零；审批等级被改动时也清零
（等级变了，之前的拒绝不再作数）。多副本下一轮的工具调用在同一进程内跑，
审批 interrupt 后的 resume 算新的一段（账本重置）——这是有意的简化，见文档限制一节。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# 每轮最多容忍的拒收次数（含短路的原样重试）。超过后返回 exhausted，模型必须收尾。
DENY_MAX_PER_TURN = _int("DENY_MAX_PER_TURN", 3)
_TTL_S = 3600  # 账本条目过期（防止泄漏），不是语义的一部分

_lock = threading.Lock()
_ledger: dict[str, dict] = {}   # thread_id -> {"denied": {key: n}, "total": int, "at": ts}


def _key(action: str, content: str) -> str:
    return hashlib.sha256(f"{action}\0{content}".encode()).hexdigest()[:16]


def reset(thread_id: str | None) -> None:
    """新一轮开始 / 审批等级变了：清掉这个 thread 的拒收账本。"""
    if not thread_id:
        return
    with _lock:
        _ledger.pop(thread_id, None)


def _entry(thread_id: str) -> dict:
    now = time.time()
    for t in [t for t, e in _ledger.items() if now - e["at"] > _TTL_S]:
        _ledger.pop(t, None)
    e = _ledger.setdefault(thread_id, {"denied": {}, "total": 0, "at": now})
    e["at"] = now
    return e


def _hint(action: str, level: str, reason: str) -> str:
    if reason == "owner_denied":
        return ("换方案：主人明确拒绝了这个动作。不要再提交它或它的变体；"
                "用不需要这个动作的办法完成目标，做不到就向用户说明。")
    if reason in ("level_unavailable", "approval_unavailable"):
        return ("后台暂时查不到这条对话的权限设置，为安全起见没有执行。不要马上重试；"
                "用大白话告诉用户后台暂时连不上、这件事没有做，请他稍后再说一次。")
    return (f"换方案：当前审批等级 {level} 不允许 {action} 这类动作。"
            "不要原样重试，也不要自行修改审批等级。"
            "可以改用只读类工具（如 read_home_file、list_home_skills、load_skill、list_skills、check_subconversations）"
            "完成目标中允许的部分；做不了的部分，用大白话向用户说明被拒原因，并请用户决定是否调整审批等级。")


def precheck(thread_id: str | None, action: str, content: str) -> str | None:
    """闸门评估之前先查账本。返回 JSON 字符串 = 直接短路（不再评估闸门），None = 继续评估。"""
    if not thread_id:
        return None
    k = _key(action, content)
    with _lock:
        e = _entry(thread_id)
        if e["total"] >= DENY_MAX_PER_TURN:
            return json.dumps({
                "denied": True, "exhausted": True, "action": action,
                "denials_this_turn": e["total"], "max_denials": DENY_MAX_PER_TURN,
                "hint": (f"本轮拒收次数已达上限（{DENY_MAX_PER_TURN} 次）。停止调用任何会被审批闸门拦的工具；"
                         "现在就用大白话告诉用户：哪些事被拒收了、为什么、已经完成了什么，"
                         "以及用户可以怎么做（例如调整审批等级后再说一次），然后结束本轮。"),
            }, ensure_ascii=False)
        if k in e["denied"]:
            e["denied"][k] += 1
            e["total"] += 1
            return json.dumps({
                "denied": True, "repeat": True, "action": action, "short_circuited": True,
                "attempt": e["denied"][k], "denials_this_turn": e["total"],
                "max_denials": DENY_MAX_PER_TURN,
                "hint": "已拒收，勿重试：同一个调用刚刚被拒收过，这次没有再去问闸门。"
                        "换一个不同的方案，或向用户说明做不了。",
            }, ensure_ascii=False)
    return None


def record_denial(thread_id: str | None, action: str, content: str,
                  level: str, reason: str) -> str:
    """闸门拒绝了：记账并返回结构化 JSON（作为这次工具调用的结果）。"""
    n = 1
    total = 1
    if thread_id:
        k = _key(action, content)
        with _lock:
            e = _entry(thread_id)
            e["denied"][k] = e["denied"].get(k, 0) + 1
            e["total"] += 1
            n, total = e["denied"][k], e["total"]
    return json.dumps({
        "denied": True, "action": action, "reason": reason, "level": level,
        "attempt": n, "denials_this_turn": total, "max_denials": DENY_MAX_PER_TURN,
        "hint": _hint(action, level, reason),
    }, ensure_ascii=False)


def parse_denied(text) -> dict | None:
    """工具结果是不是结构化拒绝（本模块产出的 JSON）。是就返回解析结果，不是返回 None。"""
    if not isinstance(text, str) or not text.lstrip().startswith("{"):
        return None
    try:
        d = json.loads(text)
    except ValueError:
        return None
    return d if isinstance(d, dict) and d.get("denied") is True else None


def plain(d: dict) -> str:
    """结构化拒绝 → 任务面板上给用户看的一句大白话。"""
    if d.get("reason") == "fork_cap_reached":
        return ("没有新建：复制出来的电脑数量已经到上限了。"
                "先删掉不用的那台，再说一次就能建。")
    if d.get("reason") == "owner_denied":
        return "没有执行：你没有批准这个动作。"
    if d.get("reason") == "sealed":
        return "没有执行：这条对话的权限设置不许动手。"
    if d.get("reason") in ("level_unavailable", "approval_unavailable"):
        return "没有执行：后台暂时查不到权限设置，稍后再试。"
    return "没有执行：被拦下了。"


def snapshot() -> dict:
    """状态接口用：当前账本规模（不含内容）。"""
    with _lock:
        return {"max_denials_per_turn": DENY_MAX_PER_TURN,
                "threads_tracked": len(_ledger),
                "total_denials_open_turns": sum(e["total"] for e in _ledger.values())}


# ---- fork 上限终局闩（2026-12-27）----
# fork 因数量上限被拒后，本轮内对 fork_sandbox 的任何再次调用（含换名字）一律在
# 审批闸门之前短路：不弹审批卡、不查库、不创建。只在新一轮开始时清零
# （set_thread_level 不清，免得模型靠改等级绕开）。
_fork_latch: dict[str, dict] = {}


def fork_latch_reset(thread_id: str | None) -> None:
    if thread_id:
        with _lock:
            _fork_latch.pop(thread_id, None)


def fork_latch_set(thread_id: str | None, why: str) -> None:
    if thread_id:
        with _lock:
            _fork_latch[thread_id] = {"why": why, "at": time.time(), "tries": 0}


def fork_latch_check(thread_id: str | None) -> str | None:
    """已闩上 = 返回结构化终局拒绝（JSON），None = 没闩。"""
    if not thread_id:
        return None
    with _lock:
        e = _fork_latch.get(thread_id)
        if not e or time.time() - e["at"] > _TTL_S:
            _fork_latch.pop(thread_id, None)
            return None
        e["tries"] += 1
        why = e["why"]
    return json.dumps({
        "denied": True, "final": True, "action": "fork_sandbox", "reason": "fork_cap_reached",
        "detail": why,
        "hint": ("fork 数量已达上限，这是本轮的最终结果：本轮不得再调用 fork_sandbox（换名字也不行），"
                 "也不要再请求审批。现在就用大白话告诉用户：已经有一台复制出来的在用、所以这次没有新建，"
                 "不用的那台可以让你删掉（drop_fork），之后再说一次就能建；然后结束本轮。"),
    }, ensure_ascii=False)
