"""主 agent 的装配：模型 + 工具 + 提示词 + 引擎。只装配，不含业务；import 没有副作用。

- 环境变量 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 齐全时是真模型；
- 缺任何一项时退回规则演示图，保证随时能跑。

业务都在别处：工具 tools/，审批与决策 policy/，子对话 subagents/runner.py，例行任务 routines.py，
协调器 warden.py，动 VM 的统一入口 vmops.py，提示词 prompts.py。进程入口是 server.py。
"""
import functools
import os

from agent import prompts
from agent.common import runctx
from agent.nodes import engines, loop_settings
from agent.policy import gate
from agent.subagents import dispatch
from agent.subagents import runner as subagents
from agent.tools import mcp_tools
from agent.tools.registry import TOOLS


def _build_llm(base_url: str, api_key: str, model: str):
    if loop_settings.agent_loop() == "omb":
        from agent.nodes import loop_omb
        return loop_omb.build_llm(base_url, api_key, model)   # 显式 timeout / max_retries
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(base_url=base_url, api_key=api_key, model=model)


@functools.lru_cache(maxsize=1)   # 护栏是就地套在工具上的，只能装配一次
def build_graph():
    base_url, api_key, model = (os.environ.get(k) for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"))
    if not (base_url and api_key and model):
        return _demo_graph()
    mcp = mcp_tools.load_mcp_tools({t.name for t in TOOLS}, gate.exec_gate)
    extra = [t for ts in mcp.values() for t in ts]
    tools = dispatch.guard_tools(
        TOOLS + extra, {t.name for t in extra}, subagents.dispatch_scope,
        lambda: runctx.record_event("dispatch_required", budget=dispatch.BUDGET))
    return engines.build_agent(_build_llm(base_url, api_key, model), tools, prompts.system_prompt(mcp))


def _demo_graph():
    """没配模型时的规则路由演示图。"""
    from langchain_core.messages import AIMessage
    from langgraph.graph import END, START, MessagesState, StateGraph

    from agent.tools.orders import check_order

    def respond(state: MessagesState):
        text = state["messages"][-1].content
        if isinstance(text, list):
            text = " ".join(
                str(part.get("text", "")) for part in text if isinstance(part, dict)
            )
        if "订单" in text or "order" in text.lower():
            reply = check_order.invoke({})
        else:
            reply = f"收到：{text}（演示模式，未配置模型；带“订单”二字可触发安全盒工具）"
        return {"messages": [AIMessage(content=reply)]}

    return (
        StateGraph(MessagesState)
        .add_node("respond", respond)
        .add_edge(START, "respond")
        .add_edge("respond", END)
        .compile()
    )
