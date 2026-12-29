"""管这条对话自己的工具：审批等级、立刻跑例行任务。"""
from langchain_core.tools import tool

from agent import db, pace, runctx
from agent.policy import approval, gate
from agent.tools import spec


@tool
@spec.declare("internal")
def set_thread_level(level: str) -> str:
    """把当前对话的审批等级改严。由松到严：full 全放行；approve-for-me 只读与安全动作自动过、
    敏感的扣卡（默认）；ask 一切执行/对外动作都要主人批准（批过的内容下次免问）；
    sealed 一切执行/对外动作一律拒绝。只能往更严改；要放宽，请用户自己到
    「设置 → 权限 → 审批等级」改。子对话会继承派出时父对话的等级。"""
    if level not in approval.LEVELS:
        return f"等级只能是 {' / '.join(approval.LEVELS)}。"
    try:
        changed, old = gate.tighten(level)
    except Exception as exc:
        return f"等级没有改：登记库连不上（{exc}）。"[:300]
    if not changed:
        return (f"没有改：现在是 {old}，{level} 更松。放宽只能由用户自己到"
                "「设置 → 权限 → 审批等级」改，我改不了。")
    if runctx.sub_id():
        return f"本次任务的审批等级已设为 {level}（只对这一次派发有效）。"
    return f"当前对话的审批等级已设为 {level}。之后派出的子对话会继承这个等级。"


@tool
@spec.declare("read")
def get_thread_level() -> str:
    """查看当前对话的生效审批等级及其来源。"""
    tid = runctx.thread_id()
    src = "全局默认"
    try:
        with db.connect() as c:
            if c.execute("select 1 from approval_levels where subject=%s",
                         (f"thread:{tid}",)).fetchone():
                src = "本对话的覆盖设置"
            elif c.execute("select 1 from subconversations where child_thread_id=%s",
                           (tid,)).fetchone():
                src = "继承自派出它的父对话"
    except Exception:
        pass
    return f"当前对话生效等级：{gate.effective_level() or '查不到（按一律拒绝处理）'}（来源：{src}）"


@tool
@spec.declare("internal")
def run_routine_now(name: str = "daily-brief") -> str:
    """立刻触发一次例行任务（routine），不用等它的定时。
    协调器会被立刻唤醒接手（忙时约 2 秒内），简报写进该 routine 的常驻简报对话。"""
    with db.connect() as c:
        row = c.execute("update routines set next_due=now(), attempts=0 where name=%s "
                        "returning name", (name,)).fetchone()
    if not row:
        return f"没有名为 {name} 的 routine。"
    pace.wake(f"run_routine_now:{name}")
    return f"已把 routine {name} 设为立即运行，协调器会被立刻唤醒接手（忙时约 2 秒内）。"
