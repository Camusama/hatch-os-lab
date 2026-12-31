"""一个子对话从起跑到有结局。

子对话是独立 thread，由后台线程经负载均衡拉起（任一副本执行）。这里起 run、盯着它、落终态；
派不派得出去在 spawning.py，登记在 subconversations.py，常驻队友的排队在 teammates.py，
结果怎么送回主对话在 child_reports.py。
"""
import logging
import time
import uuid

from agent.clients import lg_client
from agent.common import db, runctx
from agent.policy import decisions
from agent.storage import home_client
from agent.subagents import child_questions, child_reports, dispatch, mailbox, subconversations, teammates
from agent.threads import conversations

_log = logging.getLogger(__name__)
CHILD_POLL_S = 1.5


def dispatch_scope() -> str:
    """派单护栏管哪些 run：主对话与侧聊本身，返回它的 thread id。
    子对话、例行简报、API 直连线程返回空；查不到也返回空，护栏宁可不拦。"""
    tid = runctx.thread_id()
    if not tid or runctx.sub_id():
        return ""
    try:
        return tid if conversations.exists(tid) else ""
    except Exception as exc:
        _log.warning("查不到这条线程是不是对话，派单护栏本次不生效：%s", exc)
        return ""


_WHERE = {
    "host": ("\n\n本任务的命令直接在用户自己的 Mac 上跑，不在沙箱里，从专用文件夹 /Users/Shared/hatch-workspace 开始。"
             "照常用 sandbox_exec，不用传 env；每条新命令系统会先请用户批准，所以尽量合成少数几条。"
             "脚本型技能、沙箱存档和复制在这里用不了；沙箱里的文件这里看不见。"),
    "microvm": "\n\n本任务的命令在 E2B（一台用完就停的微型虚拟机）上跑，从 /workspace 开始，照常用 sandbox_exec，不用传 env；每条命令独立，cwd 和变量不保留。"
               "/workspace 里的文件存在 R2，机器停了、换了都在，也能用 read_file、write_file 直接看和改；装过的包跟着机器走，可能要重装。"
               "不支持硬链接和文件权限位。只连得上少数几个网站（PyPI、Hugging Face 等）。它看不见家目录：要存进家目录的内容，用 write_file 写相对路径。",
    "cloud": "\n\n本任务的命令在 Sprites（云端机器）上跑，从 /workspace 开始，照常用 sandbox_exec，不用传 env；每条命令独立，cwd 和变量不保留；"
             "文件和装好的包一直留在那台机器上。做有风险的改动前先用 create_checkpoint 留个底。本机沙箱里的文件那里看不见，它也看不见家目录：要存进家目录的内容，用 write_file 写。"}


def _task_message(task: str, persona: str, sandbox_env: str) -> str:
    """派给子对话的那条任务消息。"""
    if sandbox_env in _WHERE:
        env = _WHERE[sandbox_env]
    else:
        env = (f"\n\n本任务的沙箱环境是 env={sandbox_env}，调用 sandbox_exec / run_skill "
               f"时必须带参数 env=\"{sandbox_env}\"（只对本任务有效）。" if sandbox_env else "")
    return ((persona + "\n\n") if persona else "") + "任务：" + task + env + (
        "\n\n（你是被主对话派出的子对话，独立完成这个任务，"
        "最后用一段简洁中文汇报结果。不要再派子对话。"
        "缺了派活的主对话才知道或才能定的东西（要哪种格式、选哪个方案、任务里没写的背景），用 ask_requester 问它一句，"
        "系统会停住等答复再继续；自己能合理决定的不要问。花钱、删除、要批准的动作不许用它问："
        "直接去做那一步，需要批准时系统会让用户自己点；做不了就跳过，在汇报里写明。"
        f"如果任务没办成（被拦下、报错、拿不到要的结果），汇报必须以「{decisions.NOT_DONE}」开头再写原因；"
        "办成了就不要写这几个字。）")


def _own_turn(msgs: list[dict], msg_id: str) -> list[dict]:
    """只取本次派发那一轮的消息：从自己那条任务消息之后，到下一条
    human 消息之前。常驻 thread 里的旧回报不能算成这次的。"""
    out, mine = [], False
    for m in msgs:
        if m.get("id") == msg_id:
            mine = True
        elif mine and m.get("type") == "human":
            break
        elif mine:
            out.append(m)
    return out


def _describe_step(msgs: list[dict]) -> str:
    if not msgs:
        return "已启动"
    last = msgs[-1]
    if last.get("type") == "tool":
        return f"第 {len(msgs)} 步：工具 {last.get('name', '')} 已返回"
    if last.get("type") != "ai":
        return f"第 {len(msgs)} 步"
    calls = [call.get("name") for call in (last.get("tool_calls") or [])]
    return f"第 {len(msgs)} 步：调用 {', '.join(calls)}" if calls else "已产出阶段性文字"


def _latest_run_and_state(child_tid: str) -> tuple[dict, dict]:
    """审批后会在同一条线程上起一个新 run 续跑，所以先认最新的 run，再读状态。暂时查不到给空的。"""
    try:
        run = lg_client.get(f"/threads/{child_tid}/runs?limit=1")[0]
        return run, lg_client.get(f"/threads/{child_tid}/state")
    except Exception as exc:
        _log.debug("子对话 %s 的状态暂时查不到：%s", child_tid, exc)
        return {}, {}


def _cancel_run(tid: str, run_id: str) -> None:
    try:
        lg_client.post(f"/threads/{tid}/runs/{run_id}/cancel?action=interrupt", {})
    except Exception as exc:   # 多半是它刚好自己结束了
        _log.info("run %s 没有取消成：%s", run_id, exc)


def _watch(sub_id: str, parent_tid: str, child_tid: str, run_id: str, msg_id: str) -> tuple[str, str, bool]:
    """盯着这一回合直到有结局，返回 (终态, 结果, 是不是自己跑完的)。每一轮：查事实 → 登记进度 → decisions.child_outcome 裁决。
    干活时间与停着等的时间（等主人审批、等主对话答复）分开计，等人不耗干活的钟。"""
    worked = waited = 0.0
    dialog = child_questions.Dialog(sub_id, parent_tid, child_tid)
    while True:
        time.sleep(CHILD_POLL_S)
        with db.connect() as c:
            cancelled = bool(subconversations.cancel_requested(c, sub_id))
        run, state = ({}, {}) if cancelled else _latest_run_and_state(child_tid)
        run_id = run.get("run_id", run_id)
        approvals, questions = decisions.split_cards(lg_client.pending_interrupts(state))
        dialog.tick(questions)
        waiting = bool(approvals or questions)
        if waiting:
            waited += CHILD_POLL_S
        else:
            worked += CHILD_POLL_S
        facts = decisions.ChildFacts(
            run_status=run.get("status", ""), waiting=waiting, worked_s=worked, waited_s=waited,
            messages=_own_turn(lg_client.messages(state), msg_id), cancelled=cancelled,
            asking=not approvals)
        outcome = decisions.child_outcome(facts)
        if not outcome:
            with db.connect() as c:
                subconversations.update(
                    c, sub_id, bool(approvals),
                    progress="等你审批" if approvals else "等主对话答复" if questions else _describe_step(facts.messages))
            continue
        if facts.cancelled or facts.run_status in (*lg_client.ACTIVE_RUN, ""):
            _cancel_run(child_tid, run_id)   # 别让没人等的 run 继续跑、占着线程
        return *outcome, facts.run_status == "success" and not facts.cancelled and not facts.waiting


def _take_turn(sub_id: str, teammate_tid: str) -> bool:
    """在常驻队友的 thread 上排到自己并收拾好。排队期间被叫停返回 False。"""
    ready = False
    try:
        if teammates.wait_turn(sub_id, teammate_tid):
            teammates.settle_thread(teammate_tid)
            ready = True
        return ready
    finally:
        if not ready:   # 没在这条 thread 上跑过，就不留下关联
            with db.connect() as c:
                subconversations.update(c, sub_id, child_thread_id=None)


def _start_run(sub_id: str, child_tid: str, content: str) -> tuple[str, str]:
    """返回 (run_id, 任务消息的 id)。"""
    msg_id = uuid.uuid4().hex
    started = lg_client.post(f"/threads/{child_tid}/runs", {
        "assistant_id": lg_client.ASSISTANT,
        "config": {"configurable": {"subconversation_id": sub_id}},
        "input": {"messages": [{"role": "human", "id": msg_id, "content": content}]}})
    return started["run_id"], msg_id


def _archive(sub_id: str, child_tid: str, agent_name: str, task: str, status: str, final: str,
             shared: bool) -> str:
    """完整回报存进家目录，返回路径。线程被几次任务共用（队友、续单）的，按 sub_id 分文件，不互相覆盖。"""
    file_name = f"summary-{sub_id}.md" if shared else "summary.md"
    path = f"agents/{agent_name or '_default'}/threads/{child_tid}/{file_name}"
    home_client.archive(path, f"# 子对话回报 {sub_id}\n\n- agent：{agent_name or '默认'}"
                              f"\n- 状态：{status}\n- 任务：{task}\n\n{final}")
    return path


def _close(sub_id: str, status: str, final: str, finished: bool, path: str) -> tuple[list[str], str]:
    """落终态，返回 ([], 给主对话看的结果)。这一回合是正常跑完的、但期间主对话补了话：
    先不收尾，返回 (补的话, "")。锁住登记行，补话要么在这里被看到，要么会看到任务已结束。"""
    with db.connect() as c:
        subconversations.lock(c, sub_id)
        notes = [body for _id, body in mailbox.take(c, sub_id, "amend")]
        if notes and finished:
            return notes, ""
        summary = final[:dispatch.RESULT_MAX_CHARS] or "（子对话没有产出文字结果）"
        if notes:
            summary += dispatch.AMEND_MISSED
        subconversations.update(c, sub_id, status=status, result_summary=summary, result_path=path)
    return [], summary


def _early_notes(sub_id: str) -> str:
    """还没起跑（比如在排队）时主对话补的话，直接并进任务说明。"""
    with db.connect() as c:
        notes = [body for _id, body in mailbox.take(c, sub_id, "amend")]
    return dispatch.amend_text(notes, started=False) if notes else ""


def _work(sub_id: str, parent_tid: str, child_tid: str, agent_name: str, task: str, content: str,
          shared: bool) -> tuple[str, str]:
    """一回合接一回合做到收尾，返回 (终态, 结果)。通常只有一回合；期间主对话补了话，
    就带着补的话再跑一回合（对照 OpenMausBot 的 amendments：不打断正在跑的），10 分钟上限每回合各算各的。"""
    while True:
        run_id, msg_id = _start_run(sub_id, child_tid, content)
        status, final, finished = _watch(sub_id, parent_tid, child_tid, run_id, msg_id)
        path = _archive(sub_id, child_tid, agent_name, task, status, final, shared)
        notes, summary = _close(sub_id, status, final, finished, path)
        if not notes:
            return status, summary
        runctx.record_event_to(child_tid, "amended", notes=len(notes), text=notes[-1][:200])
        content = dispatch.amend_text(notes, started=True)


def run(sub_id: str, parent_tid: str, task: str, persona: str, old_thread: str | None = None) -> None:
    """一个子对话从头到尾（在后台线程里跑）：先落终态（面板立刻更新），再送回主对话。
    old_thread = 接着用的线程：常驻队友的，或续单时原来那条。"""
    agent_name, child_tid = "", None
    try:
        agent_name, sandbox_env = subconversations.agent_and_env(sub_id)
        if old_thread and not _take_turn(sub_id, old_thread):
            status, summary = "cancelled", "排队期间被主人叫停，没有开始执行。"
            with db.connect() as c:
                subconversations.update(c, sub_id, status=status, result_summary=summary)
        else:
            child_tid = old_thread or lg_client.create_thread({"subconversation_of": parent_tid})
            with db.connect() as c:
                subconversations.update(c, sub_id, child_thread_id=child_tid, progress="已启动")
            content = _task_message(task + _early_notes(sub_id), persona, sandbox_env)
            status, summary = _work(sub_id, parent_tid, child_tid, agent_name, task, content, bool(old_thread))
    except Exception as exc:
        status, summary = "failed", f"子对话执行失败：{exc}"[:500]
        try:
            with db.connect() as c:
                subconversations.update(c, sub_id, status=status, result_summary=summary)
        except Exception as db_exc:   # 没落成终态的，协调器会按没有心跳判停滞
            _log.warning("子对话 %s 失败了但没登记上（%s）：%s", sub_id, db_exc, exc)
    child_reports.deliver(sub_id, parent_tid, agent_name, task, status, summary, child_tid)
