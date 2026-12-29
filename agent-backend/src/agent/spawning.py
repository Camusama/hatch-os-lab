"""派出一个子对话：查能不能派 → 选帮手 → 登记 → 起后台线程。返回值都是给模型看的一句话。"""
import hashlib
import logging
import threading
import uuid
from dataclasses import dataclass

from agent import (custom_agents, db, decide, dispatch, pace, runctx, subagents, subconversations,
                   teammates)
from agent.policy import decisions, gate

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

    @property
    def fingerprint(self) -> str:
        """同一任务派进不同的 fork 是并行尝试，不是重复派发，所以环境也算进指纹。"""
        env = f"\n[env={self.sandbox_env}]" if self.sandbox_env else ""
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
    """登记这次派发，返回 (不派的理由, 常驻队友的 thread)。
    同父的派发串行登记：模型一轮里并行调两次 spawn 也能查到重。"""
    provenance = {"parent_thread_id": req.parent, "agent_name": agent or None,
                  "task_sha256": req.fingerprint, "decided_by": decided_by,
                  "batch": req.batch, "chain": req.chain, "title": req.title.strip()[:60]}
    with db.connect() as c:
        db.lock_until_commit(c, db.LOCK_SPAWN, req.parent)
        refusal = _refusal(c, req)
        if refusal:
            return refusal, None
        teammate_tid = None
        if agent:
            teammate_tid, rotated = teammates.thread_for(c, agent, req.parent)
            if rotated:
                provenance["rotated"] = True
        subconversations.register(
            c, sub_id, parent=req.parent, child_thread=teammate_tid, agent=agent or None, task=req.task,
            reply=req.reply, wake=req.reply == "resume" and req.wake, level=level, provenance=provenance, sandbox_env=req.sandbox_env or None)
    return None, teammate_tid


def _early_refusal(req: Request) -> str | None:
    """先查一遍注定不派的，省掉选帮手那次模型调用；登记时在锁里还会再查。"""
    with db.connect() as c:
        if req.sandbox_env and not c.execute("select 1 from forks where id=%s and status='running'",
                                             (req.sandbox_env,)).fetchone():
            return f"派子对话失败：沙箱环境 {req.sandbox_env} 不存在或已删除，用 list_forks 看可用的。"
        return _refusal(c, req)


def spawn(task: str, agent: str, wake: bool, sandbox_env: str, title: str, reply: str = "resume") -> str:
    parent = runctx.thread_id()
    if not parent:
        return "派子对话失败：拿不到当前对话的 thread。"
    if reply not in dispatch.REPLIES:
        return f"派子对话失败：reply 只能是 {' / '.join(dispatch.REPLIES)}。"
    batch, chain = runctx.turn_ref()
    if chain >= dispatch.MAX_CHAIN:
        return (f"没有派出：这个请求已经连续派了 {chain} 轮，到上限了。"
                "用已有结果答复用户，说明还差什么，由用户决定要不要继续。")
    agent = "" if agent in ("default", "_default") else agent
    req = Request(parent, task, title, wake, "" if sandbox_env == "main" else sandbox_env, batch, chain, reply)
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
    level = gate.effective_level()
    if level is None:
        return "派子对话失败：查不到当前的审批等级（登记库连不上），稍后再试。"

    sub_id = "sub-" + uuid.uuid4().hex[:8]
    try:
        refusal, teammate_tid = _register(req, sub_id, agent, level, decided_by)
    except Exception as exc:
        return f"派子对话失败：{exc}"[:300]
    if refusal:
        return refusal
    threading.Thread(target=subagents.run, args=(sub_id, parent, task, persona, teammate_tid),
                     daemon=True).start()
    pace.wake("child_spawned")
    runctx.record_event("child_spawned", sub_id=sub_id, task=task[:200], agent=agent or None,
                        reply=reply, wake=wake, level=level, decided_by=decided_by)
    return (f"已派出子对话 {sub_id}（agent：{agent or '默认'}，继承等级 {level}"
            f"，回报方式 {reply}：{dispatch.REPLIES[reply] if wake or reply != 'resume' else '做完只贴结果卡'}"
            f"{'，沙箱环境 ' + req.sandbox_env if req.sandbox_env else ''}）。它独立执行中；"
            "现在告诉用户派了什么，然后结束本轮，不要轮询。")
