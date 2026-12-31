"""toolcall 引擎的循环：手写的最小 tool-calling loop，与 loop_omb 对照用（见 engines.py）。

没有历史压缩，只给工具结果限长。每个工具调用经 Send 各成一个任务，
审批 interrupt 恢复时已完成的调用不会重跑。
"""
from __future__ import annotations

import json

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from agent.nodes import attachments, call_order, profile, quiet_turn
from agent.nodes.compaction import bound_tool_views
from agent.nodes.loop_callbacks import LoopEventHandler
from agent.nodes.loop_settings import SETTINGS, tool_error_text, wrapup_note
from agent.state import ToolCallState
from agent.subagents import dispatch, mailbox


class ToolCallLoop:
    def __init__(self, llm, tools: list, prompt: str):
        self.llm = llm
        self.llm_with_tools = llm.bind_tools(tools)
        self.llm_reading = llm.bind_tools(quiet_turn.only_reading(tools))
        self.tools = {t.name: t for t in tools}
        self.system = SystemMessage(content=prompt)

    def call_model(self, state: ToolCallState, config):
        mail = mailbox.material(state["messages"], config.get("configurable", {}))
        whose = profile.note(config.get("configurable", {}), state["messages"])
        msgs = [self.system, *([whose] if whose else []), *bound_tool_views(attachments.for_model([*state["messages"], *mail]))]
        note = wrapup_note(state.get("remaining_steps"))
        if note:   # 临近步数上限：不再绑定工具，模型只能用文字收尾
            return {"messages": [*mail, self.llm.invoke([*msgs, SystemMessage(content=note)], config)]}
        waiting = None if mail else call_order.next_batch(state["messages"])
        if waiting:
            return {"messages": [waiting]}
        quiet = quiet_turn.skill_of(state["messages"])
        if quiet:
            return {"messages": [*mail, call_order.hold_back(quiet_turn.hold(self.llm_reading.invoke([*msgs, quiet_turn.note(quiet)], config)))]}
        said = self.llm_with_tools.invoke(msgs, config)
        return {"messages": [*mail, call_order.hold_back(dispatch.mark_commentary(said, config.get("configurable", {}).get("thread_id")))]}

    def next_step(self, state: ToolCallState):
        last = state["messages"][-1]
        calls = last.tool_calls if isinstance(last, AIMessage) else None
        return [Send("tool", {"call": c}) for c in calls] if calls else END

    def run_tool(self, arg: dict, config):
        call = arg["call"]
        out = self._invoke(call, config)
        if not isinstance(out, str):
            out = json.dumps(out, ensure_ascii=False, default=str)
        return {"messages": [ToolMessage(content=out, tool_call_id=call["id"], name=call["name"])]}

    def _invoke(self, call: dict, config):
        tool = self.tools.get(call["name"])
        if tool is None:
            return f"没有名为 {call['name']} 的工具。"
        try:
            return tool.invoke({"name": call["name"], "args": call.get("args") or {}, "id": call["id"], "type": "tool_call"}, config).content
        except GraphBubbleUp:   # 审批 interrupt 必须原样冒泡
            raise
        except Exception as exc:
            return tool_error_text(exc)

    def compile(self, engine: str):
        g = StateGraph(ToolCallState)
        g.add_node("model", self.call_model)
        g.add_node("tool", self.run_tool)
        g.add_edge(START, "model")
        g.add_conditional_edges("model", self.next_step, ["tool", END])
        g.add_edge("tool", "model")
        return g.compile().with_config(recursion_limit=SETTINGS.recursion_limit,
                                       callbacks=[LoopEventHandler(engine)])
