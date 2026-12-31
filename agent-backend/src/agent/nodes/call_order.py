"""模型一次要调好几个工具时，按它写的顺序来：连着的、互不影响的一起跑，会改东西的单独跑完再跑后面的。

执行层（ToolNode 和 toolcall 引擎）会把一条消息里的调用全部同时跑，「先写后读」就可能读到旧内容。
做法：每次只放行最前面能一起跑的一批，剩下的记在那条消息上；这批跑完，直接放行下一批，不再问一遍模型。
对话记录里每个调用都有自己的结果，停下来等批准再接着跑也照旧。对照 OpenMausBot：只有连着的只读调用才并行。
"""
import uuid

from langchain_core.messages import AIMessage

HELD = "held_calls"
_together: set[str] = set()   # 谁先谁后都一样的：只读的，和互不相干的（各派各的任务、各取各的网址）


def may_run_together(name: str) -> None:
    _together.add(name)


def _first_batch(calls: list) -> int:
    n = next((i for i, c in enumerate(calls) if c["name"] not in _together), len(calls))
    return max(n, 1)


def hold_back(message: AIMessage) -> AIMessage:
    """只留最前面能一起跑的一批，其余记在消息上。就地改并返回原消息。"""
    calls = message.tool_calls
    n = _first_batch(calls) if calls else 0
    if n < len(calls):
        message.additional_kwargs[HELD] = calls[n:]
        message.additional_kwargs.pop("tool_calls", None)   # 网关原样带回来的那份，留着会和上面对不上
        message.tool_calls = calls[:n]
    return message


def next_batch(messages: list) -> AIMessage | None:
    """上一批跑完了、还有没放行的：下一批。没有就是 None，照常去问模型。用户插了新话，剩下的就不跑了，由模型重新决定。"""
    for m in reversed(messages):
        if m.type == "tool":
            continue
        held = m.additional_kwargs.get(HELD) if m.type == "ai" else None
        return hold_back(AIMessage(content="", id=f"held-{uuid.uuid4()}", tool_calls=held)) if held else None
    return None
