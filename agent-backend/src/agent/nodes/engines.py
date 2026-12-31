"""可插拔 agent 引擎：主对话的「模型 ↔ 工具」循环按接口隔离，配置切换，业务代码不动。

分层（别和别的层搞混）：
  - VM_BACKEND                 算力/沙箱层（vmprovider.py），不是本层；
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
  toolcall   对照实现：手写的最小 OpenAI 兼容 tool-calling loop（toolcall_loop.py）。
             没有历史压缩（只做工具结果限长），工具调用经 Send 逐个成任务（interrupt 恢复时
             已完成的调用不会重跑）。能力声明里如实写 context_compaction=False。

没做的（审计原话里的另一半）：Claude Code / Codex / Grok / Copilot 这类「CLI 型原生 agent」
作为引擎、以及原生子 agent 继承——本层只覆盖「OpenAI 兼容端点上的 tool-calling 循环」。
"""
from __future__ import annotations

import os
from typing import Any, Protocol

from langchain_core.runnables import RunnableConfig

from agent.nodes import attachments, loop_settings, profile
from agent.subagents import mailbox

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
    tool_node: str   # 图里执行工具的那个节点叫什么；从外面补写工具结果时要用

    def build(self, llm: Any, tools: list, prompt: str) -> Any: ...


def _plain_hook(state: dict, config: RunnableConfig) -> dict:
    mail = mailbox.material(state["messages"], (config or {}).get("configurable", {}))
    whose = profile.note((config or {}).get("configurable", {}), state["messages"])
    seen = {"llm_input_messages": [*([whose] if whose else []), *attachments.for_model([*state["messages"], *mail])]}
    return {**seen, "messages": mail} if mail else seen


class LangGraphEngine:
    name = "langgraph"
    tool_node = "tools"
    label = "LangGraph ReAct（压缩 + 步数上限 + 事件采集）"
    capabilities = {**COMMON_CAPS, "context_compaction": True, "step_cap_wrapup": True,
                    "parallel_tool_calls": True, "loop_events": True}

    def build(self, llm, tools, prompt):
        if loop_settings.agent_loop() == "omb":
            from agent.nodes import loop_omb
            return loop_omb.build_agent(llm, tools, prompt, engine=self.name)
        from langgraph.prebuilt import create_react_agent
        return create_react_agent(llm, tools=tools, prompt=prompt, pre_model_hook=_plain_hook)


class ToolCallEngine:
    name = "toolcall"
    tool_node = "tool"
    label = "极简 tool-calling loop（手写，对照实现）"
    capabilities = {**COMMON_CAPS, "context_compaction": False, "step_cap_wrapup": True,
                    "parallel_tool_calls": True, "loop_events": True}

    def build(self, llm, tools, prompt):
        from agent.nodes.toolcall_loop import ToolCallLoop
        return ToolCallLoop(llm, tools, prompt).compile(engine=self.name)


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
        "agent_loop": loop_settings.agent_loop(),
        "gate": "policy/gate.py（两个引擎共用，装配时套在每个工具外面）",
        "replica_pid": os.getpid(),
    }
