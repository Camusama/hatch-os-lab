"""常驻队友：具名 agent 复用同一条 thread，所以记得以前的任务；同一队友的多个任务排队一个个做。"""
import time

from agent import db, lg_client, subconversations

MAX_MESSAGES = 80        # 常驻 thread 超过这么多条消息就换一条新的
QUEUE_POLL_S = 3
SETTLE_MAX_POLLS = 40    # 等上一个 run 停下最多等这么多轮（约 2 分钟）


def thread_for(c, agent: str, parent_tid: str) -> tuple[str, bool]:
    """取（或新建）agent 的常驻 thread 并给 task_count 加一，返回 (thread_id, 是否轮换)。
    锁随调用方的事务释放，保证同名队友被并发派发时只会建出一条 thread。"""
    db.lock_until_commit(c, db.LOCK_TEAMMATE, agent)
    row = c.execute("select thread_id from teammates where agent_name=%s",
                    (agent,)).fetchone()
    tid, rotated = (row[0] if row else None), False
    meta = {"subconversation_of": parent_tid, "teammate": agent}
    if tid:
        # 副本的 thread 登记可能丢，checkpoint 在 PG 里；补登记即可续上
        lg_client.ensure_thread(tid, meta)
        if len(lg_client.messages(lg_client.get(f"/threads/{tid}/state"))) > MAX_MESSAGES:
            tid, rotated = None, True
    if not tid:
        tid = lg_client.create_thread(meta)
    c.execute("insert into teammates (agent_name, thread_id, task_count) "
              "values (%s, %s, 1) on conflict (agent_name) do update set "
              "thread_id=excluded.thread_id, "
              "task_count=teammates.task_count + 1, updated_at=now()",
              (agent, tid))
    return tid, rotated


def wait_turn(sub_id: str, tid: str) -> bool:
    """同一常驻 thread 上的派发按登记顺序一个个跑，轮次不交错。
    轮到了返回 True；排队期间被叫停返回 False。"""
    while True:
        with db.connect() as c:
            cancelled = subconversations.cancel_requested(c, sub_id)
            if cancelled is None:
                raise RuntimeError("这次派发的登记不见了，没有开始执行。")
            if cancelled:
                return False
            ahead = subconversations.running_before(c, sub_id, tid)
            subconversations.update(c, sub_id, progress=f"排队中：等 {ahead} 完成" if ahead else "已启动")
        if not ahead:
            return True
        time.sleep(QUEUE_POLL_S)


def settle_thread(tid: str) -> None:
    """派新一轮之前把常驻 thread 收拾到可续的状态：等上一个 run 真正停下；
    上一轮若在工具调用中途被叫停，给没有结果的调用补一条说明，
    否则消息历史不合法，新一轮会直接报错。"""
    for _ in range(SETTLE_MAX_POLLS):
        if not lg_client.has_active_run(tid):
            break
        time.sleep(QUEUE_POLL_S)
    else:
        raise RuntimeError("常驻对话一直有别的 run 在跑，稍后再派。")
    state = lg_client.get(f"/threads/{tid}/state")
    if state.get("interrupts"):
        raise RuntimeError("常驻对话上有一张待批的审批卡，先处理它；"
                           "或用 reset_teammate 换一条新对话再派。")
    missing = _calls_without_result(lg_client.messages(state))
    if missing:
        lg_client.post(f"/threads/{tid}/state", {
            "as_node": "tools",
            "values": {"messages": [
                {"type": "tool", "tool_call_id": call["id"], "name": call["name"],
                 "content": "（上一轮中途停止，这次调用没有拿到结果。）"}
                for call in missing]}})


def _calls_without_result(msgs: list[dict]) -> list[dict]:
    answered = {m.get("tool_call_id") for m in msgs if m.get("type") == "tool"}
    return [call for m in msgs if m.get("type") == "ai"
            for call in (m.get("tool_calls") or []) if call["id"] not in answered]


def listing() -> list[tuple]:
    """[(名字, thread_id, 累计任务数, 最近活动时间)]。"""
    with db.connect() as c:
        return c.execute(
            "select t.agent_name, t.thread_id, t.task_count, "
            "to_char(greatest(t.updated_at, max(s.tick_at)), "
            "'YYYY-MM-DD HH24:MI:SS TZ') "
            "from teammates t left join subconversations s "
            "on s.child_thread_id = t.thread_id "
            "group by t.agent_name order by t.agent_name").fetchall()


def reset(name: str) -> tuple[bool, str | None]:
    """清掉常驻对话的映射，下次派发新建。返回 (名册里有没有他, 原来的 thread_id)。"""
    with db.connect() as c:
        row = c.execute("select thread_id from teammates where agent_name=%s "
                        "for update", (name,)).fetchone()
        if not row:
            return False, None
        c.execute("update teammates set thread_id=null, updated_at=now() "
                  "where agent_name=%s", (name,))
    return True, row[0]
