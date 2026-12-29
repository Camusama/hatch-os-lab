"""一个子对话从起跑到有结局。

子对话是独立 thread，由后台线程经负载均衡拉起（任一副本执行）。这里起 run、盯着它、落终态；
派不派得出去在 spawning.py，登记在 subconversations.py，常驻队友的排队在 teammates.py，
结果怎么送回主对话在 child_reports.py。
"""
import logging
import time
import uuid

from agent import (child_reports, conversations, db, dispatch, home_client, lg_client, runctx, subconversations,
                   teammates)
from agent.policy import decisions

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


def _task_message(task: str, persona: str, sandbox_env: str) -> str:
    """派给子对话的那条任务消息。"""
    env = (f"\n\n本任务的沙箱环境是 env={sandbox_env}，调用 sandbox_exec / run_skill "
           f"时必须带参数 env=\"{sandbox_env}\"（只对本任务有效）。" if sandbox_env else "")
    return ((persona + "\n\n") if persona else "") + "任务：" + task + env + (
        "\n\n（你是被主对话派出的子对话，独立完成这个任务，"
        "最后用一段简洁中文汇报结果。不要再派子对话。"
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


def _watch(sub_id: str, child_tid: str, run_id: str, msg_id: str) -> tuple[str, str]:
    """盯着这次任务直到有结局，返回 (终态, 结果)。每一轮：查事实 → 登记进度 → decisions.child_outcome 裁决。
    干活时间与等主人审批的时间分开计，等人不耗干活的钟。"""
    worked = waited = 0.0
    while True:
        time.sleep(CHILD_POLL_S)
        with db.connect() as c:
            cancelled = bool(subconversations.cancel_requested(c, sub_id))
        run, state = ({}, {}) if cancelled else _latest_run_and_state(child_tid)
        run_id = run.get("run_id", run_id)
        waiting = bool(lg_client.pending_interrupts(state))
        if waiting:
            waited += CHILD_POLL_S
        else:
            worked += CHILD_POLL_S
        facts = decisions.ChildFacts(
            run_status=run.get("status", ""), waiting=waiting, worked_s=worked, waited_s=waited,
            messages=_own_turn(lg_client.messages(state), msg_id), cancelled=cancelled)
        outcome = decisions.child_outcome(facts)
        if not outcome:
            with db.connect() as c:
                subconversations.update(c, sub_id, waiting,
                                        progress="等你审批" if waiting else _describe_step(facts.messages))
            continue
        if facts.cancelled or facts.run_status in (*lg_client.ACTIVE_RUN, ""):
            _cancel_run(child_tid, run_id)   # 别让没人等的 run 继续跑、占着线程
        return outcome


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
             is_teammate: bool) -> str:
    """完整回报存进家目录，返回路径。常驻 thread 会跑很多次任务，按 sub_id 分文件，不互相覆盖。"""
    file_name = f"summary-{sub_id}.md" if is_teammate else "summary.md"
    path = f"agents/{agent_name or '_default'}/threads/{child_tid}/{file_name}"
    home_client.archive(path, f"# 子对话回报 {sub_id}\n\n- agent：{agent_name or '默认'}"
                              f"\n- 状态：{status}\n- 任务：{task}\n\n{final}")
    return path


def run(sub_id: str, parent_tid: str, task: str, persona: str, teammate_tid: str | None = None) -> None:
    """一个子对话从头到尾（在后台线程里跑）：先落终态（面板立刻更新），再送回主对话。"""
    agent_name, child_tid = "", None
    try:
        agent_name, sandbox_env = subconversations.agent_and_env(sub_id)
        if teammate_tid and not _take_turn(sub_id, teammate_tid):
            status, summary = "cancelled", "排队期间被主人叫停，没有开始执行。"
            with db.connect() as c:
                subconversations.update(c, sub_id, status=status, result_summary=summary)
        else:
            child_tid = teammate_tid or lg_client.create_thread({"subconversation_of": parent_tid})
            with db.connect() as c:
                subconversations.update(c, sub_id, child_thread_id=child_tid, progress="已启动")
            run_id, msg_id = _start_run(sub_id, child_tid, _task_message(task, persona, sandbox_env))
            status, final = _watch(sub_id, child_tid, run_id, msg_id)
            summary = final[:dispatch.RESULT_MAX_CHARS] or "（子对话没有产出文字结果）"
            path = _archive(sub_id, child_tid, agent_name, task, status, final, bool(teammate_tid))
            with db.connect() as c:
                subconversations.update(c, sub_id, status=status, result_summary=summary, result_path=path)
    except Exception as exc:
        status, summary = "failed", f"子对话执行失败：{exc}"[:500]
        try:
            with db.connect() as c:
                subconversations.update(c, sub_id, status=status, result_summary=summary)
        except Exception as db_exc:   # 没落成终态的，协调器会按没有心跳判停滞
            _log.warning("子对话 %s 失败了但没登记上（%s）：%s", sub_id, db_exc, exc)
    child_reports.deliver(sub_id, parent_tid, agent_name, task, status, summary, child_tid)
