"""三个纯决策：能不能派、能不能再复制一台、子对话算不算完。调用方先查事实，这里裁决，再由调用方写库。

审批裁决在 approval.py；「该不该唤醒主对话」在 dispatch.batch_ready；协调器档位在 pace.decide。
"""
import re
from dataclasses import dataclass

from agent import deny_ledger

# ------------------------------------------------------------------ 派单
MAX_PARALLEL = 4   # 同一条对话最多同时跑几个子对话


@dataclass(frozen=True)
class SpawnFacts:
    duplicate: str | None   # 同父、同任务、正在跑的那个
    looped: str | None      # 自己是被派出来的，且父对话名下正跑着同一任务
    is_child: bool          # 自己就是子对话
    running: int            # 名下正在跑的个数


def spawn_refusal(f: SpawnFacts) -> str | None:
    """不派的理由；可以派返回 None。顺序有含义：重复的先合并，不当成别的拒绝。"""
    if f.duplicate:
        return (f"同一任务已在执行（crossed/重复派发已合并）：{f.duplicate}。"
                "没有新派，用 check_subconversations 看它的进度与回报。")
    if f.looped:
        return (f"拒绝派出（crossed-handoff 回环）：派出本对话的父对话名下，"
                f"{f.looped} 正在执行同一任务，再派会形成回环或双执行。")
    if f.is_child:
        return "子对话不能再派子对话（深度限制 = 1）。"
    if f.running >= MAX_PARALLEL:
        return f"已有 {f.running} 个子对话在跑（上限 {MAX_PARALLEL}），等它们回来再派。"
    return None


# ------------------------------------------------------------------ 复制 VM
def fork_refusal(live: int, running: int, max_live: int, max_running: int) -> str | None:
    """再起一台会不会越过上限。live = 在册没删的，running = 其中醒着、占内存的。"""
    if running >= max_running:
        return f"同时运行的 fork 已有 {running} 个，达到上限 {max_running}"
    if live >= max_live:
        return f"在册的 fork 已有 {live} 个，达到总数上限 {max_live}"
    return None


# ------------------------------------------------------------------ 子对话终态
NOT_DONE = "没办成："
WORK_LIMIT_S = 600
APPROVAL_WAIT_S = 3 * 24 * 3600   # 与 OpenMausBot 的 inputWaitMs 一致


@dataclass(frozen=True)
class ChildFacts:
    run_status: str      # 最新一个 run 的状态；查不到是空
    messages: list       # 只含本次派发那一轮
    waiting: bool        # 停在审批卡上
    worked_s: float      # 干活用了多久；等主人审批的时间不算
    waited_s: float      # 等主人审批等了多久
    cancelled: bool = False


def not_done(messages: list, final: str) -> bool:
    """run 正常结束，但事没办成：它自己这样汇报，或者最后一次动手是被拒的。"""
    if re.match(r"[\s*#>_]*没办成[*_]*[：:]", final):
        return True
    last = next((m for m in reversed(messages) if m.get("type") == "tool"), None)
    return bool(last and deny_ledger.parse_denied(last.get("content")))


def child_outcome(f: ChildFacts) -> tuple[str, str] | None:
    """(终态, 给主对话看的结果)；还没完返回 None。"""
    if f.cancelled:
        return "cancelled", "子对话被主人叫停。"
    if f.waiting:   # 停在审批卡上不算结束：等主人在任务面板里批，批完从原处继续
        return ("failed", "等主人审批超时，子对话没有继续执行。") if f.waited_s >= APPROVAL_WAIT_S else None
    if f.run_status == "success":
        final = next((str(m["content"]) for m in reversed(f.messages)
                      if m.get("type") == "ai" and m.get("content")), "")
        if final:
            return ("failed" if not_done(f.messages, final) else "done"), final
        tail = ""
        if f.messages:
            last = f.messages[-1]
            tail = (f"最后一条消息类型 {last.get('type')}，"
                    f"工具调用 {[t.get('name') for t in (last.get('tool_calls') or [])]}，"
                    f"内容 {str(last.get('content', ''))[:200]}")
        return "failed", ("子对话未产出文字回报（多半是执行中途出错）。" + tail)[:800]
    if f.run_status in ("error", "interrupted", "timeout"):
        return "failed", f"子对话的 run 以 {f.run_status} 结束，未产出完整回报。"
    if f.worked_s >= WORK_LIMIT_S:
        return "failed", "子对话超时（约 10 分钟）未完成。"
    return None
