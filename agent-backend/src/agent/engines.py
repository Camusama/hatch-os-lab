"""可插拔 agent 引擎：主对话的「模型 ↔ 工具」循环按接口隔离，配置切换，业务代码不动。

分层（别和别的层搞混）：
  - VM_BACKEND=local|sprites     算力/沙箱层（vmprovider.py），不是本层；
  - decide() 多供应商兜底链       决策模型层（decide.py），不是本层；
  - LLM_BASE_URL / LLM_MODEL      换端点换模型，引擎无关；
  - AGENT_ENGINE（本模块）         换「谁来跑循环」。

引擎接口（Engine）：
  name / label / capabilities    身份与能力声明（状态接口原样公开，不藏）
  build(llm, tools, prompt)      返回一个可 invoke / stream / astream 的 LangGraph 可运行图，
                                 状态是 messages，由平台注入 checkpointer —— 所以线程、续跑、
                                 审批 interrupt 的恢复、前端流式展示对任何引擎都一样。

业务代码（工具、审批闸门、子对话、协调器）不在引擎里。所有引擎拿到的是同一份工具列表，
闸门在装配时就套在每个工具外面（tools/spec.py 的 arm），所以「换引擎」绕不开闸门；
这也是拒收回落（deny_ledger.py）对两个引擎同样生效的原因。

内置两个互换实现：
  langgraph  现有引擎：create_react_agent + 压缩钩子 + 步数上限 + 事件采集（loop_omb.py）
  toolcall   对照实现：手写的最小 OpenAI 兼容 tool-calling loop（本文件）。
             没有历史压缩（只做工具结果限长），工具调用经 Send 逐个成任务（interrupt 恢复时
             已完成的调用不会重跑）。能力声明里如实写 context_compaction=False。

没做的（审计原话里的另一半）：Claude Code / Codex / Grok / Copilot 这类「CLI 型原生 agent」
作为引擎、以及原生子 agent 继承——本层只覆盖「OpenAI 兼容端点上的 tool-calling 循环」。
"""
from __future__ import annotations

import json
import os
from typing import Any, Protocol

from langgraph.graph import MessagesState
from langgraph.managed import RemainingSteps


class State(MessagesState):
    remaining_steps: RemainingSteps


DEFAULT_ENGINE = "langgraph"

COMMON_CAPS = {
    "streaming": True,                 # 平台 messages 流式
    "tool_calling": "openai-compatible",
    "interrupt_resume": True,          # 审批 interrupt 后可续跑（checkpointer 由平台注入）
    "shared_exec_gate": True,          # 装配时统一套上，见 tools/spec.py
    "deny_fallback": True,             # 拒收回落（deny_ledger）
    "native_subagents": False,         # 没有 CLI 型引擎的原生子 agent 继承
}


class Engine(Protocol):
    name: str
    label: str
    capabilities: dict

    def build(self, llm: Any, tools: list, prompt: str) -> Any: ...


class LangGraphEngine:
    name = "langgraph"
    label = "LangGraph ReAct（压缩 + 步数上限 + 事件采集）"
    capabilities = {**COMMON_CAPS, "context_compaction": True, "step_cap_wrapup": True,
                    "parallel_tool_calls": True, "loop_events": True}

    def build(self, llm, tools, prompt):
        loop = os.environ.get("AGENT_LOOP", "omb").strip().lower()
        if loop == "omb":
            from agent import loop_omb
            return loop_omb.build_agent(llm, tools, prompt, engine=self.name)
        from langgraph.prebuilt import create_react_agent
        return create_react_agent(llm, tools=tools, prompt=prompt)


class ToolCallEngine:
    name = "toolcall"
    label = "极简 tool-calling loop（手写，对照实现）"
    capabilities = {**COMMON_CAPS, "context_compaction": False, "step_cap_wrapup": True,
                    "parallel_tool_calls": True, "loop_events": True}

    def build(self, llm, tools, prompt):
        from langchain_core.messages import (AIMessage, SystemMessage, ToolMessage)
        from langgraph.errors import GraphBubbleUp
        from langgraph.graph import END, START, StateGraph
        from langgraph.types import Send
        from agent import loop_omb

        by_name = {t.name: t for t in tools}
        bound = llm.bind_tools(tools)
        system = SystemMessage(content=prompt)

        def model(state: State, config):
            msgs = loop_omb._bound_tool_views(state["messages"])
            remaining = state.get("remaining_steps")
            if isinstance(remaining, int) and remaining <= loop_omb.POLICY.wrapup_remaining:
                # 临近步数上限：不再绑定工具，模型只能用文字收尾
                note = SystemMessage(content=(
                    f"【步数提醒】本轮只剩约 {remaining} 步。不要再开新的工具调用；"
                    "用大白话告诉用户已经完成了什么、还剩什么没做、下一步建议，然后结束本轮。"))
                return {"messages": [llm.invoke([system, *msgs, note], config)]}
            return {"messages": [bound.invoke([system, *msgs], config)]}

        def route(state: State):
            last = state["messages"][-1]
            calls = getattr(last, "tool_calls", None) if isinstance(last, AIMessage) else None
            if not calls:
                return END
            return [Send("tool", {"call": c}) for c in calls]

        def run_tool(arg: dict, config):
            call = arg["call"]
            t = by_name.get(call["name"])
            if t is None:
                out = f"没有名为 {call['name']} 的工具。"
            else:
                try:
                    out = t.invoke(call.get("args") or {}, config)
                except GraphBubbleUp:           # 审批 interrupt 必须原样冒泡
                    raise
                except Exception as e:          # 工具失败是结果，不是整轮崩溃
                    out = f"工具执行失败（{type(e).__name__}）：{str(e)[:300]}"
            if not isinstance(out, str):
                out = json.dumps(out, ensure_ascii=False, default=str)
            return {"messages": [ToolMessage(content=out, tool_call_id=call["id"],
                                             name=call["name"])]}

        g = StateGraph(State)
        g.add_node("model", model)
        g.add_node("tool", run_tool)
        g.add_edge(START, "model")
        g.add_conditional_edges("model", route, ["tool", END])
        g.add_edge("tool", "model")
        return g.compile().with_config(
            recursion_limit=loop_omb.POLICY.recursion_limit,
            callbacks=[loop_omb.LoopEventHandler(self.name)])


ENGINES: dict[str, Engine] = {e.name: e for e in (LangGraphEngine(), ToolCallEngine())}

_requested = os.environ.get("AGENT_ENGINE", DEFAULT_ENGINE).strip().lower() or DEFAULT_ENGINE
if _requested in ENGINES:
    ACTIVE = _requested
    FALLBACK_REASON = None
else:
    ACTIVE = DEFAULT_ENGINE
    FALLBACK_REASON = f"AGENT_ENGINE={_requested!r} 不是已注册的引擎，回落到 {DEFAULT_ENGINE}"


def build_agent(llm, tools, prompt):
    return ENGINES[ACTIVE].build(llm, tools, prompt)


def status() -> dict:
    """状态接口（GET /hub/engine）用。当前引擎、能力声明、可选引擎、怎么切换，全部公开。"""
    e = ENGINES[ACTIVE]
    return {
        "engine": ACTIVE, "label": e.label, "capabilities": e.capabilities,
        "requested": _requested, "fallback_reason": FALLBACK_REASON,
        "available": [{"name": n, "label": x.label, "capabilities": x.capabilities}
                      for n, x in ENGINES.items()],
        "switch": "环境变量 AGENT_ENGINE=" + "|".join(ENGINES) + "，重启编排副本生效"
                  "（run-cluster.sh stop && AGENT_ENGINE=… run-cluster.sh start）",
        "agent_loop": os.environ.get("AGENT_LOOP", "omb"),
        "gate": "policy/gate.py（两个引擎共用，装配时套在每个工具外面）",
        "replica_pid": os.getpid(),
    }
