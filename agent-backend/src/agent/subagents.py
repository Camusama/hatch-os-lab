"""子对话：派出去的任务怎么跑、怎么等审批、怎么把结果送回派它的对话。

主对话把子任务派给子对话：子对话是独立 thread，由后台线程经负载均衡拉起（任一副本执行），
状态与回报登记在 subconversations 表。深度限制 = 1，单主对话并行上限 4（见 policy/decisions.py）。
Custom Agent 是家目录里 agents/<name>/AGENT.md 定义的人格 + 指令，派出时注入子对话。
每次状态有变化都当场映射进任务登记表（tasks.mirror），面板只读那张表。
"""
import json
import logging
import threading
import time
import urllib.error
import uuid

from agent import conversations, db, dispatch, home_client, lg_client, runctx, tasks
from agent.policy import decisions

_log = logging.getLogger(__name__)


def dispatch_scope():
    """派单护栏管哪些 run：主对话与侧聊本身。子对话、例行简报、API 直连线程返回空。"""
    tid = runctx.thread_id()
    if not tid or runctx.sub_id():
        return ""
    try:
        with db.connect() as c:
            return tid if c.execute("select 1 from conversations where thread_id=%s",
                                    (tid,)).fetchone() else ""
    except Exception:
        return ""


def load_custom_agent(name):
    """读家目录 agents/<name>/AGENT.md，返回 (description, persona) 或 None。"""
    raw = home_client.fetch("read", f"agents/{name}/AGENT.md")
    if not home_client.ok(raw):
        return None
    desc, prompt_lines, in_prompt = "", [], False
    for line in raw.splitlines():
        if line.strip() == "---":
            in_prompt = True
            continue
        if in_prompt:
            prompt_lines.append(line)
        elif line.lower().startswith("description:"):
            desc = line.split(":", 1)[1].strip()
    persona = ("【自定义 agent 身份】你现在是自定义 agent「" + name + "」。"
               + "\n" + "\n".join(prompt_lines).strip())
    mem = home_client.fetch("read", f"agents/{name}/memory/notes.md")
    if mem and home_client.ok(mem):
        persona += "\n\n【你的长期记忆（家目录 agents/" + name + "/memory/notes.md）】\n" + mem[:1500]
    return desc, persona


def roster():
    raw = home_client.fetch("list", "agents")
    try:
        names = [e.rstrip("/") for e in json.loads(raw)["entries"]
                 if e.endswith("/") and not e.startswith("_")]
    except Exception:
        return []
    out = []
    for n in names:
        loaded = load_custom_agent(n)
        out.append((n, loaded[0] if loaded else ""))
    return out


# ---- 常驻队友（agent-layer 05）：具名 agent 复用同一条 thread ----
TEAMMATE_MAX_MESSAGES = 80  # 超过就换新 thread


def _new_child_thread(parent_tid, **meta):
    return lg_client.post("/threads", {"metadata": {
        "graph_id": "agent", "subconversation_of": parent_tid, **meta}})["thread_id"]


def teammate_thread(c, agent, parent_tid):
    """取（或新建）agent 的常驻 thread 并给 task_count 加一，
    返回 (thread_id, 是否轮换)。锁随调用方的事务释放，保证同名
    队友被并发派发时只会建出一条 thread。"""
    c.execute("select pg_advisory_xact_lock(2, hashtext(%s))", (agent,))
    row = c.execute("select thread_id from teammates where agent_name=%s",
                    (agent,)).fetchone()
    tid, rotated = (row[0] if row else None), False
    if tid:
        # 副本的 thread 登记可能丢，checkpoint 在 PG 里；补登记即可续上
        lg_client.ensure_thread(tid, {"graph_id": "agent", "subconversation_of": parent_tid,
                                      "teammate": agent})
        state = lg_client.get(f"/threads/{tid}/state")
        msgs = (state.get("values") or {}).get("messages") or []
        if len(msgs) > TEAMMATE_MAX_MESSAGES:
            tid, rotated = None, True
    if not tid:
        tid = _new_child_thread(parent_tid, teammate=agent)
    c.execute("insert into teammates (agent_name, thread_id, task_count) "
              "values (%s, %s, 1) on conflict (agent_name) do update set "
              "thread_id=excluded.thread_id, "
              "task_count=teammates.task_count + 1, updated_at=now()",
              (agent, tid))
    return tid, rotated


def _wait_turn(sub_id, tid):
    """同一常驻 thread 上的派发按登记顺序一个个跑，轮次不交错。
    轮到了返回 True；排队期间被叫停返回 False。"""
    while True:
        with db.connect() as c:
            if c.execute("select cancel_requested from subconversations "
                         "where id=%s", (sub_id,)).fetchone()[0]:
                return False
            prev = c.execute(
                "select id from subconversations where child_thread_id=%s "
                "and status='running' and created_at < "
                "(select created_at from subconversations where id=%s) "
                "order by created_at limit 1", (tid, sub_id)).fetchone()
            _set(c, sub_id, progress=f"排队中：等 {prev[0]} 完成" if prev else "已启动")
        if not prev:
            return True
        time.sleep(3)


def _settle_thread(tid):
    """派新一轮之前把常驻 thread 收拾到可续的状态：等上一个 run 真正
    停下；上一轮若在工具调用中途被叫停，给没有结果的调用补一条说明，
    否则消息历史不合法，新一轮会直接报错。"""
    for _ in range(40):
        runs = lg_client.get(f"/threads/{tid}/runs?limit=10")
        if not any(r.get("status") in ("pending", "running") for r in runs):
            break
        time.sleep(3)
    else:
        raise RuntimeError("常驻对话一直有别的 run 在跑，稍后再派。")
    state = lg_client.get(f"/threads/{tid}/state")
    if state.get("interrupts"):
        raise RuntimeError("常驻对话上有一张待批的审批卡，先处理它；"
                           "或用 reset_teammate 换一条新对话再派。")
    msgs = (state.get("values") or {}).get("messages") or []
    answered = {m.get("tool_call_id") for m in msgs if m.get("type") == "tool"}
    missing = [tc for m in msgs if m.get("type") == "ai"
               for tc in (m.get("tool_calls") or []) if tc["id"] not in answered]
    if missing:
        lg_client.post(f"/threads/{tid}/state", {
            "as_node": "tools",
            "values": {"messages": [
                {"type": "tool", "tool_call_id": tc["id"], "name": tc["name"],
                 "content": "（上一轮中途停止，这次调用没有拿到结果。）"}
                for tc in missing]}})


def _own_turn(msgs, msg_id):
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


_REPORT_LABEL = {"done": "已完成", "failed": "失败", "cancelled": "已叫停"}


def _post_report(parent_tid, sub_id, agent_name, task, status, summary):
    """子对话落到终态后，把结果作为一条消息写回派发它的对话。
    父对话正在跑别的 run 时写状态会被拒，重试几次。"""
    label = _REPORT_LABEL.get(status, status)
    lines = [f"**子对话回报 · {label}**（{agent_name or '默认'}，{sub_id}）",
             f"- 任务：{task[:200]}",
             f"- {'结果' if status == 'done' else '原因'}：{summary[:1200]}"]
    msg = {"id": uuid.uuid4().hex, "type": "ai",
           "content": "\n".join(lines),
           "additional_kwargs": {"subconversation_report": {
               "sub_id": sub_id, "agent": agent_name or "默认",
               "task": task[:300], "status": status,
               "summary": summary[:1500]}}}
    for _ in range(5):
        try:
            lg_client.post(f"/threads/{parent_tid}/state", {"values": {"messages": [msg]}})
            return True
        except Exception:
            time.sleep(2)
    return False


CHILD_POLL_S = 1.5
PARENT_WAIT_S = 3600


def _cancel_run(tid, run_id):
    try:
        lg_client.post(f"/threads/{tid}/runs/{run_id}/cancel?action=interrupt", {})
    except Exception:
        pass


_deliver_locks = {}
_deliver_guard = threading.Lock()


def _wait_parent_free(tid):
    """等派活的对话空下来：没有 run 在跑或排队，也没有挂着的审批卡
    （往挂着卡的线程写状态会把那张卡冲掉）。对话没了或等太久返回 False。"""
    end = time.monotonic() + PARENT_WAIT_S
    while time.monotonic() < end:
        try:
            runs = lg_client.get(f"/threads/{tid}/runs?limit=10")
            if (not any(r.get("status") in ("pending", "running") for r in runs)
                    and not lg_client.pending_interrupts(lg_client.get(f"/threads/{tid}/state"))):
                return True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
        except Exception:
            pass
        time.sleep(1)
    return False


def deliver(sub_id, parent_tid, agent_name, task, status, summary, child_tid):
    """把终态结果送回派活的对话：等它空闲 → 写结果卡 → 同一轮派出的都齐了就唤醒它合成答复。
    同一父对话串行，保证最后一张卡写完才唤醒，且只唤醒一次。"""
    with _deliver_guard:
        lock = _deliver_locks.setdefault(parent_tid, threading.Lock())
    try:
        with lock:
            with db.connect() as c:   # 结果卡用面板上的短名字，没有才用任务全文
                row = c.execute("select nullif(provenance->>'title', '') "
                                "from subconversations where id=%s", (sub_id,)).fetchone()
            echoed = _wait_parent_free(parent_tid) and _post_report(
                parent_tid, sub_id, agent_name, (row and row[0]) or task, status, summary)
            with db.connect() as c:
                c.execute("update subconversations set reported_at=now() where id=%s", (sub_id,))
            runctx.record_event_to(parent_tid, "child_finished", sub_id=sub_id, status=status,
                   echoed=bool(echoed), child_thread=child_tid)
            if echoed:
                conversations.bump_rev(parent_tid)
                _wake_parent(parent_tid, sub_id)
    except Exception as exc:
        _log.warning("子对话 %s 的结果没能送回 %s：%s", sub_id, parent_tid, exc)
    try:
        conversations.drop_leftover(sub_id)
    except Exception as exc:
        _log.warning("子对话 %s 的残留没清掉，留给 tools/hub_cleanup.py：%s", sub_id, exc)


def _wake_parent(parent_tid, sub_id):
    with db.connect() as c:
        c.execute("select pg_advisory_xact_lock(3, hashtext(%s))", (parent_tid,))
        me = c.execute("select provenance->>'batch', coalesce((provenance->>'chain')::int, 0) "
                       "from subconversations where id=%s", (sub_id,)).fetchone()
        if not me or not me[0]:
            return
        rows = c.execute(
            "select id, task, status, result_summary, reported_at is not null, "
            "woke_at is not null, wake_parent from subconversations "
            "where parent_thread_id=%s and provenance->>'batch'=%s order by created_at",
            (parent_tid, me[0])).fetchall()
        if not dispatch.batch_ready([(r[2], r[4], r[5], r[6]) for r in rows]):
            return
        c.execute("update subconversations set woke_at=now() where id = any(%s)",
                  ([r[0] for r in rows],))
    # id 前缀让前端不把这条系统消息画成用户气泡
    run = lg_client.post(f"/threads/{parent_tid}/runs", {
        "assistant_id": "agent", "multitask_strategy": "enqueue",
        "config": {"configurable": {"dispatch_chain": me[1] + 1}},
        "input": {"messages": [{"role": "human",
                                "id": "do-not-render-wake-" + uuid.uuid4().hex,
                                "content": dispatch.wake_text([r[:4] for r in rows])}]}})
    runctx.record_event_to(parent_tid, "parent_woken", children=[r[0] for r in rows], run=run["run_id"])
    for _ in range(600):
        time.sleep(1)
        try:
            st = lg_client.get(f"/threads/{parent_tid}/runs/{run['run_id']}").get("status")
        except Exception:
            continue
        if st not in ("pending", "running"):
            break
    conversations.bump_rev(parent_tid)


def _set(c, sub_id: str, waiting: bool = False, **cols) -> None:
    """改登记行，并在同一个事务里映射进任务登记表。每次都算一次心跳。"""
    if cols.get("status"):
        c.execute("update subconversations set finished_at=now() where id=%s", (sub_id,))
    c.execute("update subconversations set tick_at=now()" + "".join(f", {k}=%s" for k in cols)
              + " where id=%s", (*cols.values(), sub_id))
    tasks.mirror(c, sub_id, waiting)


def _brief(task: str, persona: str, sandbox_env: str) -> str:
    """派给子对话的那条任务消息。"""
    env = (f"\n\n本任务的沙箱环境是 env={sandbox_env}，调用 sandbox_exec / run_skill "
           f"时必须带参数 env=\"{sandbox_env}\"（只对本任务有效）。" if sandbox_env else "")
    return ((persona + "\n\n") if persona else "") + "任务：" + task + env + (
        "\n\n（你是被主对话派出的子对话，独立完成这个任务，"
        "最后用一段简洁中文汇报结果。不要再派子对话。"
        f"如果任务没办成（被拦下、报错、拿不到要的结果），汇报必须以「{decisions.NOT_DONE}」开头再写原因；"
        "办成了就不要写这几个字。）")


def _watch(sub_id: str, child_tid: str, run_id: str, msg_id: str) -> tuple[str, str]:
    """盯着这次任务直到有结局。每一轮：查事实 → 登记进度 → decisions.child_outcome 裁决。
    干活时间与等主人审批的时间分开计，等人不耗干活的钟。"""
    worked = waited = 0.0
    while True:
        time.sleep(CHILD_POLL_S)
        with db.connect() as c:
            row = c.execute("select cancel_requested from subconversations where id=%s", (sub_id,)).fetchone()
        run, state = {}, {}
        if not (row and row[0]):
            try:
                # 审批后会在同一条线程上起一个新 run 续跑，所以先认最新的 run，再读状态
                run = lg_client.get(f"/threads/{child_tid}/runs?limit=1")[0]
                state = lg_client.get(f"/threads/{child_tid}/state")
            except Exception:
                run, state = {}, {}
        run_id = run.get("run_id", run_id)
        waiting = bool(lg_client.pending_interrupts(state))
        worked, waited = (worked, waited + CHILD_POLL_S) if waiting else (worked + CHILD_POLL_S, waited)
        facts = decisions.ChildFacts(
            run_status=run.get("status", ""), waiting=waiting, worked_s=worked, waited_s=waited,
            messages=_own_turn((state.get("values") or {}).get("messages") or [], msg_id),
            cancelled=bool(row and row[0]))
        outcome = decisions.child_outcome(facts)
        if not outcome:
            with db.connect() as c:
                _set(c, sub_id, waiting, progress="等你审批" if waiting else _describe_step(facts.messages))
            continue
        if facts.cancelled or facts.run_status in ("pending", "running", ""):
            _cancel_run(child_tid, run_id)   # 别让没人等的 run 继续跑、占着线程
        return outcome


def run(sub_id, parent_tid, task, persona, teammate_tid=None):
    """一个子对话从头到尾（在后台线程里跑）。"""
    agent_name, child_tid = "", None
    try:
        with db.connect() as c:
            row = c.execute("select agent_name, sandbox_env from subconversations "
                            "where id=%s", (sub_id,)).fetchone() or ("", "")
        agent_name, sandbox_env = row[0] or "", row[1] or ""
        if teammate_tid:
            ready = False
            try:
                if _wait_turn(sub_id, teammate_tid):
                    _settle_thread(teammate_tid)
                    ready = True
            finally:
                if not ready:  # 没在这条 thread 上跑过，就不留下关联
                    with db.connect() as c:
                        _set(c, sub_id, child_thread_id=None)
            if not ready:
                why = "排队期间被主人叫停，没有开始执行。"
                with db.connect() as c:
                    _set(c, sub_id, status="cancelled", result_summary=why)
                deliver(sub_id, parent_tid, agent_name, task, "cancelled", why, None)
                return
            child_tid = teammate_tid
        else:
            child_tid = _new_child_thread(parent_tid)
        with db.connect() as c:
            _set(c, sub_id, child_thread_id=child_tid, progress="已启动")
        msg_id = uuid.uuid4().hex
        started = lg_client.post(f"/threads/{child_tid}/runs", {
            "assistant_id": "agent",
            "config": {"configurable": {"subconversation_id": sub_id}},
            "input": {"messages": [{"role": "human", "id": msg_id,
                                    "content": _brief(task, persona, sandbox_env)}]}})
        status, final = _watch(sub_id, child_tid, started["run_id"], msg_id)
        summary = final[:2000] or "（子对话没有产出文字结果）"
        # 常驻 thread 会跑很多次任务，回报按 sub_id 分文件，不互相覆盖
        fname = f"summary-{sub_id}.md" if teammate_tid else "summary.md"
        result_path = f"agents/{agent_name or '_default'}/threads/{child_tid}/{fname}"
        home_client.archive(result_path,
                            f"# 子对话回报 {sub_id}\n\n- agent：{agent_name or '默认'}"
                            f"\n- 状态：{status}\n- 任务：{task}\n\n{final}")
        with db.connect() as c:   # 先落终态（面板立刻更新），再送回主对话
            _set(c, sub_id, status=status, result_summary=summary, result_path=result_path)
    except Exception as e:
        status, summary = "failed", f"子对话执行失败：{e}"[:500]
        try:
            with db.connect() as c:
                _set(c, sub_id, status="failed", result_summary=summary)
        except Exception:
            pass
    deliver(sub_id, parent_tid, agent_name, task, status, summary, child_tid)


def _describe_step(msgs):
    if not msgs:
        return "已启动"
    last = msgs[-1]
    t = last.get("type")
    if t == "ai":
        calls = [cc.get("name") for cc in (last.get("tool_calls") or [])]
        if calls:
            return f"第 {len(msgs)} 步：调用 {', '.join(calls)}"
        return "已产出阶段性文字"
    if t == "tool":
        return f"第 {len(msgs)} 步：工具 {last.get('name', '')} 已返回"
    return f"第 {len(msgs)} 步"
