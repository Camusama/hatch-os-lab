"""主 agent 的循环（AGENT_LOOP=omb）：以 OpenMausBot 的 loop 行为语义为准绳，对照表见 docs/loop-omb-mapping.md。

这里只做拼装，四条政策各在一处：
  1. 步数上限与临近上限时收尾、模型超时与重试   loop_settings.py
  2. 历史压缩与工具结果限长                    compaction.py
  3. 事件采集                                  loop_callbacks.py
  4. 每次调模型前把前两条套上                  本文件的 make_pre_model_hook
工具、闸门、子对话、动 VM 都不在这里。
"""
from __future__ import annotations

from typing import Any, NotRequired

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langgraph.prebuilt.chat_agent_executor import AgentState

from agent import attachments, call_order, dispatch, loop_events, mailbox, profile, quiet_turn
from agent.compaction import bound_tool_views, fold_if_needed, view_from_record
from agent.loop_callbacks import LoopEventHandler
from agent.loop_settings import SETTINGS, tool_error_text, wrapup_note


class OmbState(AgentState):
    """AgentState + 非破坏性压缩记录，字段见 compaction.fold_if_needed。"""
    compaction: NotRequired[dict]


def make_pre_model_hook(llm=None):
    """每次调模型前算出它该看到的消息。state 里的完整消息从不被改写。"""

    def hook(state: dict, config: RunnableConfig) -> dict:
        configurable = (config or {}).get("configurable", {})
        thread_id = configurable.get("thread_id")
        record: dict | None = state.get("compaction")
        update: dict[str, Any] = {}

        mail = mailbox.material(state["messages"], configurable)
        if mail:
            update["messages"] = mail
        view, summary = view_from_record(attachments.for_model([*state["messages"], *mail]), record)
        fold = fold_if_needed(view, summary, record, llm)
        if fold:
            new_record, kept = fold
            update["compaction"] = new_record
            _emit_compaction(thread_id, new_record, folded=len(view) - len(kept))
            view, summary = kept, new_record["summary"]

        seen: list[BaseMessage] = [m for m in (profile.note(configurable),) if m]
        seen += [HumanMessage(content=summary, name="history_summary")] if summary else []
        seen += bound_tool_views(view)
        quiet = quiet_turn.skill_of(state["messages"])
        if quiet:
            seen.append(quiet_turn.note(quiet))
        note = wrapup_note(state.get("remaining_steps"))
        if note:   # 只加在视图末尾，不写进 state
            seen.append(SystemMessage(content=note))
            loop_events.emit("step_limit", thread_id, remaining_steps=state["remaining_steps"], phase="wrapup")
        update["llm_input_messages"] = seen
        return update

    return hook


def _emit_compaction(thread_id, record: dict, folded: int) -> None:
    loop_events.emit("compaction", thread_id, folded=folded, **{
        k: record[k] for k in ("id", "tokens_before", "tokens_after", "first_kept_id", "source", "thrashing")})


def build_llm(base_url: str, api_key: str, model: str):
    """模型调用超时 / 重试显式写死，不跟 SDK 默认走。"""
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(base_url=base_url, api_key=api_key, model=model,
                      timeout=SETTINGS.model_timeout_s, max_retries=SETTINGS.model_max_retries)


def marking_model(llm, tools):
    """绑好工具的模型，后面接两步：给「已派出」这类过程话打标记；一次要调好几个工具时按顺序放行（call_order.py），
    还有没放行的就不问模型。按「每次现取模型」的写法交给预制图，图的节点不变。"""
    def mark(message, config: RunnableConfig):
        return dispatch.mark_commentary(message, (config.get("configurable") or {}).get("thread_id"))

    marked = llm.bind_tools(tools) | RunnableLambda(mark) | RunnableLambda(call_order.hold_back)
    reading = quiet_turn.only_reading(tools)   # 不唤醒机器的那种技能，这一轮只交这几个工具
    quiet = (llm.bind_tools(reading) if reading else llm) | RunnableLambda(quiet_turn.hold) | RunnableLambda(call_order.hold_back)

    def pick(state, runtime):
        waiting = None if wrapup_note(state.get("remaining_steps")) else call_order.next_batch(state["messages"])
        if waiting:
            return RunnableLambda(lambda _: waiting)
        return quiet if quiet_turn.skill_of(state["messages"]) else marked
    return pick


def build_agent(llm, tools, prompt, *, engine="langgraph", checkpointer=None, summary_llm="same"):
    """create_react_agent + 压缩钩子 + 显式步数上限 + 事件采集。"""
    from langgraph.prebuilt import ToolNode, create_react_agent
    agent = create_react_agent(marking_model(llm, tools), tools=ToolNode(tools, handle_tool_errors=tool_error_text), prompt=prompt,
                               state_schema=OmbState,
                               pre_model_hook=make_pre_model_hook(llm if summary_llm == "same" else summary_llm),
                               checkpointer=checkpointer)
    return agent.with_config(recursion_limit=SETTINGS.recursion_limit,
                             callbacks=[LoopEventHandler(engine)])
