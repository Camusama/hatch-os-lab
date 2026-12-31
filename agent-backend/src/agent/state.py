"""图的状态：一条对话在图里带着走的东西。两种循环各一份，都以 messages 为主。"""
from typing import NotRequired

from langgraph.graph import MessagesState
from langgraph.managed import RemainingSteps
from langgraph.prebuilt.chat_agent_executor import AgentState


class OmbState(AgentState):
    """AgentState + 非破坏性压缩记录，字段见 nodes/compaction.py 的 fold_if_needed。"""
    compaction: NotRequired[dict]


class ToolCallState(MessagesState):
    """手写的最小循环用的（nodes/toolcall_loop.py）。"""
    remaining_steps: RemainingSteps
