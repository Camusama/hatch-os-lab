"""管这条对话自己的工具：审批等级、命令在哪跑、立刻跑例行任务。"""
import logging

from langchain_core.tools import tool

from agent.background import pace, routines
from agent.common import runctx
from agent.compute import computes
from agent.policy import approval, gate
from agent.tools import spec

_log = logging.getLogger(__name__)


@tool
@spec.declare("internal")
def set_thread_level(level: str) -> str:
    """把当前对话的审批等级改严。由松到严：full 全放行；approve-for-me 只读与安全动作自动过、
    敏感的扣卡（默认）；ask 一切执行/对外动作都要主人批准（主人在卡上选批到什么范围）；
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
    asks = "之后要批准的动作会先弹卡给用户，动作有了结果就是他已经点过批准。" if level == "ask" else ""
    return f"当前对话的审批等级已设为 {level}。{asks}之后派出的子对话会继承这个等级。"


@tool
@spec.declare("read")
def get_thread_level() -> str:
    """查看当前对话的生效审批等级及其来源。"""
    try:
        source = gate.level_source()
    except Exception as exc:   # 等级本身照样能报，来源说不清就按默认说
        _log.warning("审批等级的来源查不到：%s", exc)
        source = "全局默认"
    return f"当前对话生效等级：{gate.effective_level() or '查不到（按一律拒绝处理）'}（来源：{source}）"


@tool
@spec.declare("internal")
def run_routine_now(name: str = "daily-brief") -> str:
    """立刻触发一次例行任务（routine），不用等它的定时。
    协调器会被立刻唤醒接手（忙时约 2 秒内），简报写进该 routine 的常驻简报对话。"""
    if not routines.make_due_now(name):
        return f"没有运行：没有名为 {name} 的定时任务，或者它暂停着（用户可以在「设置 → 通用 → 定时任务」里恢复）。"
    pace.wake(f"run_routine_now:{name}")
    return f"已把 routine {name} 设为立即运行，协调器会被立刻唤醒接手（忙时约 2 秒内）。"


@tool
@spec.declare("internal")
def switch_compute(target: str = "") -> str:
    """看或换这条对话的命令在哪跑。target：microvm E2B（默认，机器随用随换，整个 ~ 都留着）、cloud Sprites（云端整机，文件在它自己盘上）、hatch_cloud HatchOS（Sprites）（整套 HatchOS 装在另一台云端机器里，复现 Muse 用的）、sandbox HatchOS VM（本机的虚拟机，探索用）；留空只查看。
    只在用户明确要求时才切，不要因为一端办不成就自己换到另一端。立刻生效，下一条命令就在新的那端跑。
    各端是独立的环境，文件互相看不见、也不同步，切换不搬任何文件。"""
    try:
        now = computes.current()
        if not target:
            named = f"（机器名 {computes.cloud_name()}）" if now == "cloud" else ""
            return f"现在在 {computes.LABEL[now]} 跑{named}。可选：" + "；".join(
                f"{o['id']}（{o['label']}{'' if o['ready'] else '，' + o['reason']}）" for o in computes.options())
        if runctx.sub_id():
            return "没有切换：任务在哪跑是派出时定好的，只有主对话能切。"
        computes.switch(runctx.thread_id(), target)
    except computes.Unavailable as exc:
        return f"没有切换，现在还是原来那端。{exc}"
    except Exception as exc:
        _log.warning("算力端没切成：%s", exc)
        return "没有切换：后台暂时连不上。"
    if target == now:
        return f"没有变化：本来就在 {computes.LABEL[now]}。"
    extra = {"cloud": f"从 Sprites 机器 {computes.cloud_name()} 的 /workspace 开始，文件和装过的软件都在它自己的盘上。" if target == "cloud" else "",
             "microvm": "从 /workspace 开始。整个 ~ 都是持久的：文件、装在 ~ 里的工具和登录，换了机器都在；用 apt 装到系统里的会随机器没。",
             "hatch_cloud": "命令先过那台机器里的审批那一关，再进里面的沙箱，从 /workspace 开始。文件在那台机器自己的盘上；找记忆也用它里面的索引。"}.get(target, "")
    return f"已切到 {computes.LABEL[target]}（原来是 {computes.LABEL[now]}）。{extra}两边的文件互相看不见，也没有搬动任何文件。"
