"""派单与队友的工具，只管说明和措辞。派出的流程在 spawning.py，登记在 subconversations.py，队友在 teammates.py。"""
from langchain_core.tools import tool
from langgraph.types import interrupt

from agent.background import pace
from agent.common import runctx
from agent.policy import decisions
from agent.subagents import custom_agents, dispatch, mailbox, spawning, subconversations, teammates
from agent.tools import spec
from agent.tools.home import home_look

STALE_HINT_S = 90   # 这么久没有心跳就在进度里提一句


@tool
@spec.declare("internal", together=True)
def spawn_subconversation(task: str, agent: str = "", wake: bool = True,
                          sandbox_env: str = "", title: str = "", reply: str = "resume") -> str:
    """派出一个子对话去独立、异步地完成一个子任务，子对话有自己
    独立的上下文，能多步调工具。实质性工作都用它：两件以上的事、
    要多次调工具的、耗时的。互相独立的在同一次回复里并行派（可连派多个）。
    它立刻返回，派完就告诉用户并结束本轮；结果会自动送回来唤醒你，
    不要轮询（用户问进度时才用 check_subconversations，
    stop_subconversation 可叫停）。agent 可填家目录里定义的
    Custom Agent 名（先用 list_custom_agents 看有哪些）；
    不填时先由决策模型在名册里选最合适的一个，选不中才用默认。
    具名 agent 是常驻队友：每次都派到它自己的同一条对话里，它记得
    以前的任务（同一队友的多个任务会排队，一个个做）；默认 agent
    每次都是全新的一次性对话。同一任务正在跑时重复派发会被合并。
    title 必填：任务面板里显示的短名字，20 字以内（如「查西雅图天气」）。
    reply 是回报方式：resume（默认）做完把结果卡送回来，同一轮派出的都结束后唤醒你合成答复；
    poll 做完不贴卡、不唤醒你，汇报进你的收件箱，你下次开口时系统会附给你，也能用
    check_subconversations 随时读；none 单向派出，做完什么都不回，只存档。
    wake 只对 resume 有效，默认 True；False 只贴结果卡、不唤醒。
    sandbox_env 填 fork_sandbox 返回的 fork id 时，子对话在那个独立沙箱里干活；
    留空用主沙箱。
    子对话继承本对话当前的审批等级。"""
    return spawning.spawn(task, agent, wake, sandbox_env, title, reply)


@tool
@spec.declare("read")
def check_subconversations() -> str:
    """查看本对话派出的子对话们的状态、进度与回报（最近 10 条，加上所有未读的汇报）。
    未读的汇报会全文给出，看过就算已读。"""
    rows = subconversations.recent(runctx.thread_id())
    if not rows:
        return "这个对话还没有派过子对话。"
    lines = []
    for sub_id, ag, task, st, res, prog, rpath, stale, question, unread in rows:
        line = f"[{st}] {sub_id}（{ag or '默认'}）：{task[:50]}"
        if st == "running":
            line += f"\n  进度：{prog or '已启动'}"
            if stale and stale > STALE_HINT_S:
                line += f"（已 {stale}s 无心跳）"
        if question:
            line += f"\n  停着等你答复（用 answer_subconversation 答）：{question}"
        if st != "running" and res:
            line += f"\n  回报{'（未读）' if unread else ''}：{res[:dispatch.RESULT_MAX_CHARS if unread else 700]}"
        if rpath and st == "done":
            line += f"\n  完整回报存档：{rpath}"
        lines.append(line)
    mailbox.mark_reports_read([r[0] for r in rows if r[-1]])
    return "\n".join(lines)


@tool
@spec.declare("read")
def list_custom_agents() -> str:
    """列出家目录 agents/ 里定义的 Custom Agent（名字 + 用途）。"""
    agents = custom_agents.describe_all(home_look("list", "agents"))
    if not agents:
        return "家目录里还没有定义任何 Custom Agent。"
    return "可用的 Custom Agent：\n" + "\n".join(
        f"- {name}：{'（无说明）' if about is None else about}" for name, about in agents)


@tool
@spec.declare("read")
def list_teammates() -> str:
    """列出常驻队友名册：名字、常驻对话 thread_id、累计任务数、最近活动时间。"""
    rows = teammates.listing()
    if not rows:
        return "名册是空的：还没有给任何具名 agent 派过任务。"
    return "常驻队友：\n" + "\n".join(
        f"- {n}：thread {tid or '（已重置，下次派发新建）'}，"
        f"累计 {cnt} 个任务，最近活动 {ts}" for n, tid, cnt, ts in rows)


@tool
@spec.declare("internal")
def reset_teammate(name: str) -> str:
    """清掉某个常驻队友的对话映射：下次派发从一条全新的对话开始，
    它不再记得以前的任务（写进它记忆文件的内容不受影响）。
    老对话不删除，正在跑的任务也不受影响。"""
    known, old_thread = teammates.reset(name)
    if not known:
        return f"名册里没有 {name}。"
    return (f"已重置 {name}：下次派发从新对话开始。"
            f"老对话 {old_thread or '（本来就没有）'} 保留未删。")


@tool
@spec.declare("internal")
def message_subconversation(sub_id: str, text: str) -> str:
    """给一个还没结束的子对话补一句话：补充信息、改要求。正在跑的不会被打断，
    它做完手头这一回合就会读到，照着调整后重新汇报；停着等批准的，批完那一回合之后读到；
    还在排队的，开工时就读到。text 要写成自足的一句（它看不到这里的聊天）。
    已经结束的用 continue_subconversation。"""
    if not text.strip():
        return "没有补上：内容是空的。"
    status = mailbox.amend(runctx.thread_id(), sub_id, text.strip())
    if status is None:
        return f"没有补上：这条对话没有派过 {sub_id}。用 check_subconversations 看有哪些。"
    if status != "running":
        return f"没有补上：{sub_id} 已经结束（{status}）。要接着它做，用 continue_subconversation。"
    return (f"已补给 {sub_id}：它做完手头这一回合就会读到，照着调整后再汇报。"
            "告诉用户话已经带到，然后结束本轮；现在还不能说已经改好。")


@tool
@spec.declare("internal")
def continue_subconversation(sub_id: str, task: str, title: str, reply: str = "resume") -> str:
    """续单：往一个已经结束的子对话原来那条对话里再派一句新活。它记得之前做过什么、说过什么，
    适合「在刚才那份东西上接着改、接着做」。面板上会是一个新任务。
    task 写清这次要做什么；title 是面板上的短名字，20 字以内；reply 同 spawn_subconversation。"""
    return spawning.follow_up(sub_id, task, title, reply)


@tool
@spec.declare("internal")
def answer_subconversation(sub_id: str, answer: str) -> str:
    """答复一个停下来问你的子对话，它收到后从停住的地方接着做。
    answer 写成明确的一句决定（它看不到这里的聊天）。花钱、删除、批准、账号密码这类要用户本人拍板的事，
    不能在这里替用户答应：叫它跳过那一步、在汇报里写明。"""
    if not answer.strip():
        return "没有答复：内容是空的。"
    result, left = mailbox.answer(runctx.thread_id(), sub_id, answer.strip())
    if result == "ok":
        return (f"已答复 {sub_id}，它会接着做" + (f"；它还有 {left} 个问题等你答" if left else "")
                + "。用一句话告诉用户你替它定了什么，然后结束本轮；它还没做完。")
    return {"unknown": f"没有答复：这条对话没有派过 {sub_id}。", "ended": f"没有答复：{sub_id} 已经结束，不再等了。",
            "nothing": f"没有答复：{sub_id} 现在没有在问你。要补充要求，用 message_subconversation。"}[result]


def _not_for_requester(question: str, default: str) -> str | None:
    """注定不能问的先说：自己就是主对话，或该由用户拍板。"""
    if not runctx.sub_id():
        return "没有问：你就是主对话，没有派活的人可问。要问用户就直接在答复里问。"
    if decisions.owner_only(f"{question}\n{default}"):
        return ("没有问：花钱、删除、批准、账号密码这类事只有用户能拍板，不能问主对话。"
                "该做的动作直接调对应的工具，需要批准时系统会让用户在面板上点；没有工具可用、或拿不准该不该做，"
                "就跳过这一步，其余照做，并在汇报里写明。")
    return None


@tool
@spec.declare("internal", precheck=_not_for_requester)
def ask_requester(question: str, default: str = "") -> str:
    """只有被派出的子对话能用：向派你的主对话问一句，停下来等答复，再从这里继续。停着的时间不算你的用时。
    只问主对话才能定的事：做法、格式、取舍、任务里没写的背景。自己能合理决定的不要问，一次问清楚。
    花钱、删除、批准、账号密码不许用它问，那些只能由用户在审批卡上点。
    question 写成自足的一句话，最好列出可选项；default 是你自己倾向的做法。"""
    try:
        got = interrupt({"type": decisions.QUESTION, "question": question, "default": default})
    except BaseException:   # 第一次走到这里会停住整个 run；有答复后从头重跑，interrupt 直接返回答复
        runctx.record_event("question_asked", question=question[:200])
        raise
    notes = "".join(f"\n主对话另外补充：{note}" for note in got.get("notes") or [])
    return f"主对话答复：{got['answer']}{notes}\n照这个接着做。这只是做法上的决定，不代表用户批准了任何动作。"


@tool
@spec.declare("internal")
def stop_subconversation(sub_id: str) -> str:
    """叫停一个正在运行的子对话，它正在跑的命令也一起停。"""
    status = subconversations.request_stop(sub_id)
    if status is None:
        return f"没有 {sub_id} 这个子对话。"
    if status != "running":
        return f"{sub_id} 已经是 {status} 状态，不在运行。"
    pace.wake("stop_subconversation")
    return f"已发出叫停：{sub_id} 几秒内停下并标为 cancelled，它正在跑的命令也一起停。"
