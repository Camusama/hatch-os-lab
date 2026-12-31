"""派出一个子对话：查能不能派 → 选帮手 → 登记 → 起后台线程。返回值都是给模型看的一句话。"""
import hashlib
import logging
import threading
import uuid
from dataclasses import dataclass

from agent.background import pace
from agent.common import db, runctx
from agent.compute import computes
from agent.policy import decisions, gate
from agent.subagents import custom_agents, decide, dispatch, subconversations, teammates
from agent.subagents import runner as subagents
from integrations import lg_client

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Request:
    parent: str        # 派它的对话
    task: str
    title: str
    wake: bool         # 完成后唤醒主对话
    sandbox_env: str   # 空 = 主沙箱
    batch: str         # 同一轮派出的算一批，一起唤醒
    chain: int         # 这个请求已经连续派了几轮
    reply: str         # 结果怎么回来，见 dispatch.REPLIES
    compute: str = computes.DEFAULT   # 命令在哪一端跑，派出时定死
    continues: str = ""   # 接着哪个已结束的子对话做
    thread: str = ""      # 那个子对话的线程，这次还在上面跑

    @property
    def fingerprint(self) -> str:
        """同一任务派进不同的 fork 是并行尝试，接着不同的旧任务做也是两件事，都算进指纹。"""
        env = f"\n[env={self.sandbox_env}]" if self.sandbox_env else ""
        env += f"\n[compute={self.compute}]" if self.compute != computes.DEFAULT else ""
        env += f"\n[thread={self.thread}]" if self.thread else ""
        return hashlib.sha256((self.task + env).encode()).hexdigest()


def _refusal(c, req: Request) -> str | None:
    """查事实 → 纯函数裁决。重复派发被合并时，保留后一次的「完成即回报」要求。"""
    facts = subconversations.spawn_facts(c, req.parent, req.fingerprint)
    if facts.duplicate and req.reply == "resume" and req.wake:
        subconversations.require_wake(c, facts.duplicate)
    return decisions.spawn_refusal(facts)


def _pick_agent(task: str) -> tuple[str, str]:
    """没点名时由决策模型在名册里选一个。返回 (名字, 谁定的)；选不中就用默认 agent。"""
    roster = custom_agents.roster()
    if not roster:
        return "", "default"
    names = [name for name, _ in roster]
    try:
        picked = decide.decide(
            "pick-agent", names + ["default"],
            "任务：" + task + "；名册：" + "；".join(f"{name}（{about or ''}）" for name, about in roster),
            fallback="default")
        if picked.get("choice") in names:
            return picked["choice"], f"decide:{picked.get('reason', '')}"[:200]
    except Exception as exc:
        _log.warning("选帮手没选成，用默认的：%s", exc)
    return "", "default"


def _register(req: Request, sub_id: str, agent: str, level: str, decided_by: str) -> tuple[str | None, str | None]:
    """登记这次派发，返回 (不派的理由, 要接着用的 thread：续单的那条，或常驻队友的)。
    同父的派发串行登记：模型一轮里并行调两次 spawn 也能查到重。"""
    provenance = {"parent_thread_id": req.parent, "agent_name": agent or None,
                  "task_sha256": req.fingerprint, "decided_by": decided_by,
                  "batch": req.batch, "chain": req.chain, "title": req.title.strip()[:60]}
    if req.compute != computes.DEFAULT:
        provenance["compute"] = req.compute
    if req.continues:
        provenance["continues"] = req.continues
    with db.connect() as c:
        db.lock_until_commit(c, db.LOCK_SPAWN, req.parent)
        refusal = _refusal(c, req)
        if refusal:
            return refusal, None
        old_thread = req.thread or None
        if agent and not old_thread:
            old_thread, rotated = teammates.thread_for(c, agent, req.parent)
            if rotated:
                provenance["rotated"] = True
        subconversations.register(
            c, sub_id, parent=req.parent, child_thread=old_thread, agent=agent or None, task=req.task,
            reply=req.reply, wake=req.reply == "resume" and req.wake, level=level, provenance=provenance, sandbox_env=req.sandbox_env or None)
    return None, old_thread


def _early_refusal(req: Request) -> str | None:
    """先查一遍注定不派的，省掉选帮手那次模型调用；登记时在锁里还会再查。"""
    elsewhere = req.sandbox_env and computes.wrong_end(req.sandbox_env, req.compute)
    if elsewhere:
        return f"派子对话失败：{elsewhere}"
    with db.connect() as c:
        if req.sandbox_env and not c.execute("select 1 from forks where id=%s and status='running'",
                                             (req.sandbox_env,)).fetchone():
            return f"派子对话失败：沙箱环境 {req.sandbox_env} 不存在或已删除，用 list_forks 看可用的。"
        return _refusal(c, req)


def _turn_facts(reply: str) -> tuple[str, str, int]:
    """(不派的理由, 本轮的批次, 连续派了几轮)。理由为空才能接着派。"""
    batch, chain = runctx.turn_ref()
    if reply not in dispatch.REPLIES:
        return f"派子对话失败：reply 只能是 {' / '.join(dispatch.REPLIES)}。", batch, chain
    if chain >= dispatch.MAX_CHAIN:
        return (f"没有派出：这个请求已经连续派了 {chain} 轮，到上限了。"
                "用已有结果答复用户，说明还差什么，由用户决定要不要继续。"), batch, chain
    return "", batch, chain


def spawn(task: str, agent: str, wake: bool, sandbox_env: str, title: str, reply: str = "resume") -> str:
    parent = runctx.thread_id()
    if not parent:
        return "派子对话失败：拿不到当前对话的 thread。"
    refusal, batch, chain = _turn_facts(reply)
    if refusal:
        return refusal
    agent = "" if agent in ("default", "_default") else agent
    req = Request(parent, task, title, wake, "" if sandbox_env == "main" else sandbox_env, batch, chain, reply,
                  computes.current())
    refusal = _early_refusal(req)
    if refusal:
        return refusal

    agent, decided_by = (agent, "user") if agent else _pick_agent(task)
    persona = ""
    if agent:
        loaded = custom_agents.load(agent)
        if loaded is None:
            return f"派子对话失败：家目录里没有 agents/{agent}/AGENT.md 这个 Custom Agent。"
        persona = loaded[1]
    return _launch(req, agent, persona, decided_by)


def follow_up(sub_id: str, task: str, title: str, reply: str) -> str:
    """续单：在已结束的子对话原来那条线程上再派一句新活，它记得之前做过什么。登记成一个新任务。"""
    parent = runctx.thread_id()
    if not parent:
        return "派子对话失败：拿不到当前对话的 thread。"
    refusal, batch, chain = _turn_facts(reply)
    if refusal:
        return refusal
    old = subconversations.ended(parent, sub_id)
    if not old:
        return f"没有派出：这条对话没有派过 {sub_id}。用 check_subconversations 看有哪些。"
    status, thread, agent, sandbox_env = old
    if status == "running":
        return f"没有派出：{sub_id} 还在跑。要补充或改要求，用 message_subconversation 把话补给它。"
    if not thread:
        return f"没有派出：{sub_id} 没有真正开始过，没有上下文可接。用 spawn_subconversation 新派一个。"
    req = Request(parent, task, title, True, sandbox_env, batch, chain, reply, computes.current(),
                  continues=sub_id, thread=thread)
    refusal = _early_refusal(req)
    if refusal:
        return refusal
    lg_client.ensure_thread(thread, {"subconversation_of": parent})   # 副本重启后线程登记可能丢了
    return _launch(req, agent, "", "continue")


def _launch(req: Request, agent: str, persona: str, decided_by: str) -> str:
    """登记并起后台线程。persona 为空 = 用默认帮手，或续单（旧对话里已经有了）。"""
    level = gate.effective_level()
    if level is None:
        return "派子对话失败：查不到当前的审批等级（登记库连不上），稍后再试。"

    sub_id = "sub-" + uuid.uuid4().hex[:8]
    try:
        refusal, old_thread = _register(req, sub_id, agent, level, decided_by)
    except Exception as exc:
        return f"派子对话失败：{exc}"[:300]
    if refusal:
        return refusal
    threading.Thread(target=subagents.run, args=(sub_id, req.parent, req.task, persona, old_thread),
                     daemon=True).start()
    dispatch.note_dispatched(req.parent)
    pace.wake("child_spawned")
    runctx.record_event("child_spawned", sub_id=sub_id, task=req.task[:200], agent=agent or None,
                        reply=req.reply, wake=req.wake, continues=req.continues or None, level=level, decided_by=decided_by)
    back = dispatch.REPLIES[req.reply] if req.wake or req.reply != "resume" else "做完只贴结果卡"
    return (f"已派出子对话 {sub_id}（agent：{agent or '默认'}，继承等级 {level}，回报方式 {req.reply}：{back}"
            f"{'，接着 ' + req.continues + ' 原来的对话做，之前的过程它都记得' if req.continues else ''}"
            f"{'，沙箱环境 ' + req.sandbox_env if req.sandbox_env else ''}"
            f"{'，命令在' + computes.LABEL[req.compute] + '跑' if req.compute != computes.DEFAULT else ''}）。它独立执行中；"
            "现在告诉用户派了什么，然后结束本轮，不要轮询。")
