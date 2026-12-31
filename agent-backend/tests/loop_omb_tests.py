#!/usr/bin/env python3
"""主循环 loop_omb.py 的行为测试（对应 docs/loop-omb-mapping.md 的逐项）。

用假模型驱动真实的 loop_omb.build_agent，不连 PG/网络：
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/loop_omb_tests.py
"""
import json
import os
import sys
import tempfile

for _k in ("DATABASE_URL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
    os.environ.pop(_k, None)
_TMP = tempfile.mkdtemp(prefix="omb-loop-test-")
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.path.join(_TMP, "events.jsonl")
os.environ["AGENT_RECURSION_LIMIT"] = "11"
os.environ["AGENT_WRAPUP_REMAINING"] = "4"
os.environ["AGENT_CONTEXT_WINDOW"] = "2000"       # 小窗口，便于触发折叠
os.environ["AGENT_COMPACT_AT"] = "0.5"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.errors import GraphRecursionError  # noqa: E402

from agent.common import loop_events as ev  # noqa: E402
from agent.nodes import compaction as C, loop_omb as L  # noqa: E402
from agent.nodes.loop_settings import SETTINGS  # noqa: E402

L.profile.note = lambda _conf, _messages: None   # 人设和记忆在 recovery_tests.py 里测，这里不去读真的

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  —— {detail}" if detail else ""))


class FakeModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def tcall(name, args, cid):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": cid, "type": "tool_call"}])


RUNS = []


@tool
def probe(x: str) -> str:
    """探针工具。"""
    RUNS.append(x)
    return f"ok:{x}"


@tool
def big(x: str) -> str:
    """返回很长输出的工具。"""
    return "L" * 30000


def cfg(tid):
    return {"configurable": {"thread_id": tid}}


def seq(*msgs):
    return iter(msgs)


def loop_forever():
    i = 0
    while True:
        i += 1
        yield tcall("probe", {"x": str(i)}, f"c{i}")


def o1_step_cap():
    RUNS.clear()
    ag = L.build_agent(FakeModel(messages=loop_forever()), [probe], "p", checkpointer=MemorySaver())
    check("O1 显式步数上限来自 Policy（非框架默认 10007）",
          SETTINGS.recursion_limit == 11 and ag.config.get("recursion_limit") == 11,
          f"policy={SETTINGS.recursion_limit} graph.config.recursion_limit={ag.config.get('recursion_limit')}")
    try:
        ag.invoke({"messages": [("user", "go")]}, cfg("o1"))
        hit = False
    except GraphRecursionError:
        hit = True
    check("O1 死循环模型被步数上限终止（不靠调用方传 limit）", hit and 0 < len(RUNS) <= 6, f"工具执行 {len(RUNS)} 次")
    rows = ev.tail("o1", 200)
    kinds = [r["kind"] for r in rows]
    check("O1 临近上限发过收尾提示事件、触发时记 step_limit + run_finished(step_limit)",
          any(r["kind"] == "step_limit" and r["payload"].get("phase") == "wrapup" for r in rows)
          and any(r["kind"] == "run_finished" and r["payload"].get("outcome") == "step_limit" for r in rows),
          f"事件 kinds={sorted(set(kinds))}")


def o1b_wrapup_note_reaches_model():
    seen = []

    class Spy(FakeModel):
        def _generate(self, messages, *a, **k):
            seen.append([getattr(m, "content", "") for m in messages])
            return super()._generate(messages, *a, **k)

    ag = L.build_agent(Spy(messages=loop_forever()), [probe], "p", checkpointer=MemorySaver())
    try:
        ag.invoke({"messages": [("user", "go")]}, cfg("o1b"))
    except GraphRecursionError:
        pass
    notes = [i for i, ms in enumerate(seen) if any("【步数提醒】" in str(c) for c in ms)]
    check("O1 临近上限时模型视图末尾带“收尾”提示（且早期调用没有）",
          bool(notes) and notes[0] > 0, f"第 {notes[:1]} 次模型调用起带提示（共 {len(seen)} 次）")


def o2_model_timeout():
    llm = L.build_llm("http://127.0.0.1:9/v1", "k", "m")
    t = getattr(llm, "request_timeout", None) or getattr(llm, "timeout", None)
    check("O2 模型调用超时/重试显式设定", t == SETTINGS.model_timeout_s and llm.max_retries == SETTINGS.model_max_retries,
          f"timeout={t} max_retries={llm.max_retries}")


def _long_history(n_turns, chunk=400):
    msgs = []
    for i in range(n_turns):
        msgs.append(HumanMessage(content=f"问题{i}：" + "甲" * chunk))
        msgs.append(AIMessage(content=f"回答{i}：" + "乙" * chunk))
    return msgs


def o3_compaction():
    ag = L.build_agent(FakeModel(messages=seq(AIMessage(content="好的，续聊正常"),
                                              AIMessage(content="第二次也正常"))),
                       [probe], "p", checkpointer=MemorySaver(),
                       summary_llm=FakeModel(messages=iter([AIMessage(content="（模型写的摘要）")] * 9)))
    c = cfg("o3")
    ag.update_state(c, {"messages": _long_history(8)})
    n_before = len(ag.get_state(c).values["messages"])
    tokens_before = C.estimate_tokens(ag.get_state(c).values["messages"])
    out = ag.invoke({"messages": [("user", "继续：总结一下")]}, c)
    st = ag.get_state(c).values
    rec = st.get("compaction")
    check("O3 超阈值触发折叠并落压缩记录",
          bool(rec) and rec["by"] == "harness" and rec["tokens_before"] >= C.compact_threshold(),
          f"before≈{rec and rec['tokens_before']} after≈{rec and rec['tokens_after']} 折叠 {rec and rec['folded_count']} 条 source={rec and rec['source']}")
    check("O3 压缩非破坏：state 里完整历史仍在（只增不删）",
          len(st["messages"]) >= n_before + 2, f"{n_before} → {len(st['messages'])} 条")
    view = st["llm_input_messages"]
    check("O3 模型视图 = 摘要 + 最近 2 个回合，明显短于全量",
          view[0].content.startswith(C.EXCERPT_HEADER) or "摘要" in view[0].content
          and C.estimate_tokens(view) < tokens_before * 0.6,
          f"视图 {len(view)} 条≈{C.estimate_tokens(view)}tok vs 全量≈{tokens_before}tok")
    check("O3 折叠后继续对话正常（拿到模型回复）", out["messages"][-1].content == "好的，续聊正常")
    out2 = ag.invoke({"messages": [("user", "再问一句")]}, c)
    check("O3 再续一轮仍正常、不重复折叠已折部分",
          out2["messages"][-1].content == "第二次也正常"
          and ag.get_state(c).values["compaction"]["first_kept_id"] is not None)
    folds = [r for r in ev.tail("o3", 500) if r["kind"] == "compaction"]
    check("O3 折叠写入统一事件日志", len(folds) >= 1 and folds[0]["payload"]["tokens_before"] > 0,
          json.dumps(folds[0]["payload"], ensure_ascii=False)[:160] if folds else "")


def o3b_pairing_after_fold():
    """INV-03 在视图上也成立：折叠点落在用户消息上，保留段里 tool_call/ToolMessage 成对。"""
    h = []
    for i in range(5):
        h += [HumanMessage(content=f"q{i}" + "x" * 300),
              tcall("probe", {"x": str(i)}, f"id{i}"),
              ToolMessage(content="r" * 300, tool_call_id=f"id{i}"),
              AIMessage(content="a" * 300)]
    for m in h:
        m.id = m.id or os.urandom(4).hex()
    folded, kept_id, cut = C.fold_point(h)
    kept = h[cut:]
    calls = {c["id"] for m in kept if isinstance(m, AIMessage) for c in m.tool_calls}
    ans = {m.tool_call_id for m in kept if isinstance(m, ToolMessage)}
    check("O3 折叠点保证保留段 tool_call 与 ToolMessage 成对", calls == ans and isinstance(kept[0], HumanMessage),
          f"保留 {len(kept)} 条，calls={sorted(calls)} answers={sorted(ans)}")
    check("O3 回合数不足时不折叠（返回 None）", C.fold_point(h[:8]) is None)


def o3c_thrash_guard():
    ag = L.build_agent(FakeModel(messages=seq(AIMessage(content="a"), AIMessage(content="b"), AIMessage(content="c"))),
                       [probe], "p", checkpointer=MemorySaver(), summary_llm=None)
    c = cfg("o3c")
    # 两个巨型回合 + 保留 2 回合：折完仍然很大 → thrashing，后续不再折
    ag.update_state(c, {"messages": [HumanMessage(content="u1"), AIMessage(content="a1"),
                                     HumanMessage(content="u2" + "甲" * 3000), AIMessage(content="a2" + "乙" * 3000)]})
    ag.invoke({"messages": [("user", "x")]}, c)
    rec = ag.get_state(c).values.get("compaction")
    ag.invoke({"messages": [("user", "y")]}, c)
    rec2 = ag.get_state(c).values.get("compaction")
    check("O3 折叠无效（折完仍 ≥90%）被标 thrashing 且不再空转重折",
          bool(rec) and rec["thrashing"] and rec2["id"] == rec["id"], f"thrashing={rec and rec['thrashing']}")


def o5_tool_view_bound():
    ag = L.build_agent(FakeModel(messages=seq(tcall("big", {"x": "1"}, "b1"), AIMessage(content="done"))),
                       [big], "p", checkpointer=MemorySaver())
    c = cfg("o5")
    ag.invoke({"messages": [("user", "跑大输出")]}, c)
    st = ag.get_state(c).values
    full = next(m for m in st["messages"] if isinstance(m, ToolMessage))
    v = next(m for m in st["llm_input_messages"] if isinstance(m, ToolMessage))
    check("O5 工具结果进模型视图前限长；state 里仍保留全文（详情可展开）",
          len(full.content) == 30000 and len(v.content) < SETTINGS.tool_view_max_chars + 200 and "完整输出保存在工具调用详情里" in v.content,
          f"state={len(full.content)}字 view={len(v.content)}字")


def o4_event_log():
    ag = L.build_agent(FakeModel(messages=seq(tcall("probe", {"x": "7"}, "e1"), AIMessage(content="完成"))),
                       [probe], "p", checkpointer=MemorySaver())
    ag.invoke({"messages": [("user", "跑一下探针")]}, cfg("o4"))
    rows = ev.tail("o4", 200)
    kinds = [r["kind"] for r in rows]
    need = ["run_started", "message", "step", "tool_proposed", "tool_executed", "run_finished"]
    check("O4 一轮 run 的关键事件都进同一份日志", all(k in kinds for k in need), f"kinds={kinds}")
    bad = [r for r in rows if not all(k in r for k in ("ts", "thread_id", "kind", "payload"))]
    check("O4 每行符合信封 {ts, thread_id, kind, payload}", not bad and rows[0]["thread_id"] == "o4")
    fin = [r for r in rows if r["kind"] == "run_finished"][-1]
    check("O4 终止事件带 outcome", fin["payload"]["outcome"] == "succeeded")
    print("   样例行:", json.dumps(next(r for r in rows if r["kind"] == "tool_proposed"), ensure_ascii=False))


def o4b_emit_never_raises():
    old = ev._FILE
    ev._FILE = type(old)("/proc/nonexistent/x.jsonl")
    try:
        r = ev.emit("message", "t", text="x")
    finally:
        ev._FILE = old
    check("O4 emit 失败不抛（OMB I10：从不向一轮里抛异常）", r is None)


@tool
def boom(x: str) -> str:
    """总是抛异常的工具。"""
    raise ValueError("内部炸了 /secret/path.py line 3")


@tool
def needs_approval(x: str) -> str:
    """停下来问主人的工具。"""
    from langgraph.types import interrupt
    return f"主人说：{interrupt({'type': 'approval_request'})}"


def o7_interrupted_is_recorded():
    """停在审批卡上要留下一条 interrupted；回调出的错会被框架吞掉，只在日志里看得到。"""
    import logging
    from langgraph.types import Command
    swallowed = []
    handler = logging.Handler()
    handler.emit = lambda record: swallowed.append(record.getMessage())
    log = logging.getLogger("langchain_core.callbacks.manager")
    log.addHandler(handler)
    for engine in ("langgraph", "toolcall"):
        tid = f"interrupt-{engine}"
        model = FakeModel(messages=seq(tcall("needs_approval", {"x": "1"}, "c1"), AIMessage(content="好")))
        if engine == "langgraph":
            app = L.build_agent(model, [needs_approval], "s", checkpointer=MemorySaver())
        else:
            from agent.nodes.toolcall_loop import ToolCallLoop
            app = ToolCallLoop(model, [needs_approval], "s").compile(engine)
            app.checkpointer = MemorySaver()
        app.invoke({"messages": [("user", "办件事")]}, cfg(tid))
        rows = [r for r in ev.tail(tid, 100) if r["kind"] == "interrupted"]
        check(f"O7 {engine}：停在审批卡时记下一条「中断」",
              [r["payload"] for r in rows] == [{"kind": "GraphInterrupt"}], str(rows))
        app.invoke(Command(resume="批准"), cfg(tid))
        after = [r["kind"] for r in ev.tail(tid, 100)]
        check(f"O7 {engine}：批准后照常做完，不多记", after.count("interrupted") == 1 and "tool_executed" in after, str(after))
    log.removeHandler(handler)
    check("O7 回调没有报错被吞掉", not swallowed, str(swallowed))


def o6_tool_error_is_a_result():
    """OMB：工具失败是结果，回给模型自己判断，整轮不崩，回给模型的不带 traceback。"""
    model = FakeModel(messages=seq(tcall("boom", {"x": "1"}, "e1"), AIMessage(content="那个工具失败了，我换个办法。")))
    agent = L.build_agent(model, [boom], "t", checkpointer=MemorySaver(), summary_llm=None)
    out = agent.invoke({"messages": [HumanMessage(content="go")]}, cfg("o6"))
    tms = [m for m in out["messages"] if isinstance(m, ToolMessage)]
    check("O6 工具异常不崩整轮，作为 ToolMessage 回给模型", len(tms) == 1 and out["messages"][-1].content.startswith("那个工具失败了"))
    check("O6 回给模型的错误不含 Traceback", "Traceback" not in tms[0].content and "ValueError" in tms[0].content, tms[0].content[:80])


def main():
    for f in (o1_step_cap, o1b_wrapup_note_reaches_model, o2_model_timeout, o3_compaction,
              o3b_pairing_after_fold, o3c_thrash_guard, o5_tool_view_bound, o4_event_log, o4b_emit_never_raises, o6_tool_error_is_a_result,
              o7_interrupted_is_recorded):
        try:
            f()
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{f.__name__} 未抛异常", False, repr(e))
    ok = sum(1 for _, o, _ in RESULTS if o)
    print(f"\n== {ok}/{len(RESULTS)} PASS" + ("，全过" if ok == len(RESULTS) else "，有失败"))
    sys.stdout.flush()
    os._exit(0 if ok == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
