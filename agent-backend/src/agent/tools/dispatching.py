"""派单与队友的工具。子对话怎么跑、怎么回报在 agent/subagents.py。"""
import hashlib
import json
import threading
import uuid

from langchain_core.tools import tool

from agent import db, dispatch, pace, runctx, subagents, tasks
from agent.decide import decide
from agent.policy import decisions, gate
from agent.tools import spec
from agent.tools.home import home_look


def _refusal(c, parent: str, task_sha: str, wake: bool) -> str | None:
    """查事实 → 纯函数裁决 → 合并时补一笔唤醒要求。"""
    one = lambda sql, *a: (c.execute(sql, a).fetchone() or (None,))[0]   # noqa: E731
    facts = decisions.SpawnFacts(
        duplicate=one("select id from subconversations where parent_thread_id=%s and status='running' "
                      "and provenance->>'task_sha256'=%s order by created_at limit 1", parent, task_sha),
        looped=one("select o.id from subconversations me join subconversations o "
                   "on o.parent_thread_id = me.parent_thread_id where me.child_thread_id=%s "
                   "and o.status='running' and o.provenance->>'task_sha256'=%s limit 1", parent, task_sha),
        is_child=bool(one("select 1 from subconversations where child_thread_id=%s limit 1", parent)),
        running=one("select count(*) from subconversations where parent_thread_id=%s and status='running'", parent))
    if facts.duplicate and wake:   # 合并时保留后一次的「完成即回报」要求
        c.execute("update subconversations set wake_parent=true where id=%s", (facts.duplicate,))
    return decisions.spawn_refusal(facts)


@tool
@spec.declare("internal")
def spawn_subconversation(task: str, agent: str = "", wake: bool = True,
                          sandbox_env: str = "", title: str = "") -> str:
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
    wake 默认 True：同一轮派出的全部结束后唤醒你合成答复；False 只贴结果卡。
    sandbox_env 填 fork_sandbox 返回的 fork id 时，子对话在那个独立沙箱里干活；
    留空用主沙箱。
    子对话继承本对话当前的审批等级。"""
    parent = runctx.thread_id()
    if not parent:
        return "派子对话失败：拿不到当前对话的 thread。"
    batch, chain = runctx.turn_ref()
    if chain >= dispatch.MAX_CHAIN:
        return (f"没有派出：这个请求已经连续派了 {chain} 轮，到上限了。"
                "用已有结果答复用户，说明还差什么，由用户决定要不要继续。")
    if agent in ("default", "_default"):
        agent = ""
    if sandbox_env == "main":
        sandbox_env = ""
    # 同一任务派进不同的 fork 是并行尝试，不是重复派发，所以环境也算进指纹
    task_sha = hashlib.sha256(
        (task + (f"\n[env={sandbox_env}]" if sandbox_env else "")).encode()).hexdigest()
    with db.connect() as c:  # 先查一遍，省掉注定不派的 decide
        if sandbox_env and not c.execute(
                "select 1 from forks where id=%s and status='running'",
                (sandbox_env,)).fetchone():
            return f"派子对话失败：沙箱环境 {sandbox_env} 不存在或已删除，用 list_forks 看可用的。"
        refusal = _refusal(c, parent, task_sha, wake)
    if refusal:
        return refusal
    decided_by = "user" if agent else "default"
    if not agent:
        roster = subagents.roster()
        if roster:
            try:
                names = [n for n, _ in roster]
                res = decide("pick-agent", names + ["default"],
                              "任务：" + task + "；名册：" +
                              "；".join(f"{n}（{d}）" for n, d in roster),
                              fallback="default")
                if res.get("choice") in names:
                    agent = res["choice"]
                    decided_by = f"decide:{res.get('reason', '')}"[:200]
            except Exception:
                pass
    persona = ""
    if agent:
        loaded = subagents.load_custom_agent(agent)
        if loaded is None:
            return f"派子对话失败：家目录里没有 agents/{agent}/AGENT.md 这个 Custom Agent。"
        persona = loaded[1]
    lvl = gate.effective_level()
    if lvl is None:
        return "派子对话失败：查不到当前的审批等级（登记库连不上），稍后再试。"
    sub_id = "sub-" + uuid.uuid4().hex[:8]
    prov = {"parent_thread_id": parent, "agent_name": agent or None,
            "task_sha256": task_sha, "decided_by": decided_by,
            "batch": batch, "chain": chain, "title": title.strip()[:60]}
    teammate_tid = None
    try:
        with db.connect() as c:
            # 同父的派发串行登记：模型一轮里并行调两次 spawn 也能查到重
            c.execute("select pg_advisory_xact_lock(1, hashtext(%s))", (parent,))
            refusal = _refusal(c, parent, task_sha, wake)
            if refusal:
                return refusal
            if agent:
                teammate_tid, rotated = subagents.teammate_thread(c, agent, parent)
                if rotated:
                    prov["rotated"] = True
            # created_at 用拿到锁之后的时钟，常驻 thread 的排队顺序靠它；
            # tick_at 从登记起就有值，副本此刻死掉也能被协调器判停滞
            c.execute("insert into subconversations "
                      "(id, parent_thread_id, child_thread_id, agent_name, "
                      "task, status, wake_parent, level, provenance, "
                      "sandbox_env, created_at, tick_at) values (%s, %s, %s, %s, %s, "
                      "'running', %s, %s, %s, %s, clock_timestamp(), now())",
                      (sub_id, parent, teammate_tid, agent or None, task, wake,
                       lvl, json.dumps(prov), sandbox_env or None))
            tasks.mirror(c, sub_id)
    except Exception as e:
        return f"派子对话失败：{e}"[:300]
    threading.Thread(target=subagents.run,
                      args=(sub_id, parent, task, persona, teammate_tid),
                      daemon=True).start()
    pace.wake("child_spawned")
    runctx.record_event("child_spawned", sub_id=sub_id, task=task[:200], agent=agent or None,
        wake=wake, level=lvl, decided_by=decided_by)
    return (f"已派出子对话 {sub_id}（agent：{agent or '默认'}，继承等级 {lvl}"
            f"{'，结束后自动唤醒你' if wake else ''}"
            f"{'，沙箱环境 ' + sandbox_env if sandbox_env else ''}）。它独立执行中；"
            "现在告诉用户派了什么，然后结束本轮，不要轮询。")


@tool
@spec.declare("read")
def check_subconversations() -> str:
    """查看本对话派出的子对话们的状态、进度与回报（最近 10 条）。"""
    parent = runctx.thread_id()
    with db.connect() as c:
        rows = c.execute(
            "select id, agent_name, task, status, result_summary, progress, "
            "result_path, extract(epoch from (now() - tick_at))::int "
            "from subconversations where parent_thread_id=%s "
            "order by created_at desc limit 10", (parent,)).fetchall()
    if not rows:
        return "这个对话还没有派过子对话。"
    lines = []
    for sub_id, ag, task, st, res, prog, rpath, stale in rows:
        line = f"[{st}] {sub_id}（{ag or '默认'}）：{task[:50]}"
        if st == "running":
            line += f"\n  进度：{prog or '已启动'}"
            if stale and stale > 90:
                line += f"（已 {stale}s 无心跳）"
        if st in ("done", "failed", "cancelled") and res:
            line += f"\n  回报：{res[:700]}"
        if rpath and st == "done":
            line += f"\n  完整回报存档：{rpath}"
        lines.append(line)
    return "\n".join(lines)


@tool
@spec.declare("read")
def list_custom_agents() -> str:
    """列出家目录 agents/ 里定义的 Custom Agent（名字 + 用途）。"""
    raw = home_look("list", "agents")
    try:
        names = [e.rstrip("/") for e in json.loads(raw)["entries"]
                 if e.endswith("/") and not e.startswith("_")]
    except Exception:
        return "家目录里还没有定义任何 Custom Agent。"
    if not names:
        return "家目录里还没有定义任何 Custom Agent。"
    out = []
    for n in names:
        loaded = subagents.load_custom_agent(n)
        out.append(f"- {n}：{loaded[0] if loaded else '（无说明）'}")
    return "可用的 Custom Agent：\n" + "\n".join(out)


@tool
@spec.declare("read")
def list_teammates() -> str:
    """列出常驻队友名册：名字、常驻对话 thread_id、累计任务数、最近活动时间。"""
    with db.connect() as c:
        rows = c.execute(
            "select t.agent_name, t.thread_id, t.task_count, "
            "to_char(greatest(t.updated_at, max(s.tick_at)), "
            "'YYYY-MM-DD HH24:MI:SS TZ') "
            "from teammates t left join subconversations s "
            "on s.child_thread_id = t.thread_id "
            "group by t.agent_name order by t.agent_name").fetchall()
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
    with db.connect() as c:
        old = c.execute("select thread_id from teammates where agent_name=%s "
                        "for update", (name,)).fetchone()
        if not old:
            return f"名册里没有 {name}。"
        c.execute("update teammates set thread_id=null, updated_at=now() "
                  "where agent_name=%s", (name,))
    return (f"已重置 {name}：下次派发从新对话开始。"
            f"老对话 {old[0] or '（本来就没有）'} 保留未删。")


@tool
@spec.declare("internal")
def stop_subconversation(sub_id: str) -> str:
    """叫停一个正在运行的子对话（它会在下一步之前停下）。"""
    with db.connect() as c:
        row = c.execute("select status from subconversations where id=%s",
                        (sub_id,)).fetchone()
        if not row:
            return f"没有 {sub_id} 这个子对话。"
        if row[0] != "running":
            return f"{sub_id} 已经是 {row[0]} 状态，不在运行。"
        c.execute("update subconversations set cancel_requested=true where id=%s",
                  (sub_id,))
    pace.wake("stop_subconversation")
    return f"已发出叫停：{sub_id} 会在下一步之前停下并标为 cancelled。"
