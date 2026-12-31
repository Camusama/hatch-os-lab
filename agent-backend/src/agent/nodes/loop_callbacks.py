"""把 LangGraph / LangChain 的回调翻成统一事件（loop_events），并在新一轮开始时清掉上一轮的账。"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage

from agent.background import pace
from agent.common import loop_events
from agent.nodes.compaction import message_text
from agent.nodes.loop_settings import SETTINGS, agent_loop
from agent.policy import deny_ledger
from agent.subagents import dispatch
from agent.threads import conversations

_log = logging.getLogger(__name__)
INTERRUPTS = ("GraphInterrupt", "NodeInterrupt")   # 停在审批卡上，不是出错
PREVIEW_CHARS = 240
AFTER_RUN: list = []   # 一轮结束后还要做的事（函数，收线程编号），由 server.py 装上
COMMAND_PREVIEW_CHARS = 8000   # 命令要能在任务卡里看全，其余参数只留预览


def _last_typed_text(inputs) -> str:
    """最后一条用户消息（进程内传的消息对象或 ("user", 文字)）。"""
    try:
        for m in reversed(inputs.get("messages", []) if isinstance(inputs, dict) else []):
            if getattr(m, "type", "") == "human" or (isinstance(m, (list, tuple)) and m[0] == "user"):
                return message_text(m) if isinstance(m, BaseMessage) else str(m[1])
    except Exception as exc:
        _log.debug("没认出用户消息：%s", exc)
    return ""


def _last_posted_text(inputs) -> str:
    """最后一条用户消息（经 HTTP 进来的是 dict，不是消息对象）；只用于事件记录。"""
    msgs = inputs.get("messages") if isinstance(inputs, dict) else None
    for m in reversed(msgs if isinstance(msgs, list) else []):
        if isinstance(m, dict) and (m.get("type") or m.get("role")) in ("human", "user"):
            c = m.get("content")
            return c if isinstance(c, str) else " ".join(
                b.get("text") or f"[{b.get('type')}]" for b in c or [] if isinstance(b, dict))
    return ""


def _start_turn(tid: str, user_text: str) -> None:
    """新一轮：拒收账本、复制闩、派单次数清零，并唤醒协调器（pace → busy）。"""
    deny_ledger.reset(tid)
    deny_ledger.fork_latch_reset(tid)
    pace.wake("run_started")
    dispatch.turn_started(tid, user_text)


def _tell_open_pages(tid: str) -> None:
    """一轮结束（办完、停在审批卡、出错、被叫停都算）：对话版本号 +1，开着这条对话的别的页面据此重读。
    检查点这时已经落库。连库要几百毫秒，放到事件循环外面做。"""
    if not os.environ.get("DATABASE_URL"):
        return

    def bump():
        try:
            conversations.bump_rev(tid)
        except Exception as exc:   # 别的页面晚一点看到，不影响这一轮
            _log.warning("对话 %s 的版本号没加上：%s", tid, exc)
        for then in AFTER_RUN:
            try:
                then(tid)
            except Exception as exc:
                _log.warning("对话 %s 这一轮的收尾没做完：%s", tid, exc)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return bump()
    loop.run_in_executor(None, contextvars.copy_context().run, bump)


class LoopEventHandler(BaseCallbackHandler):
    """把 LangGraph/LangChain 回调翻成统一事件。只读、永不抛。"""

    raise_error = False
    run_inline = True

    def __init__(self, engine: str):
        self.engine = engine                 # 由引擎自己报名字，这里不反查引擎注册表
        self._root: dict[str, str] = {}      # run_id -> thread_id（只记根 run）
        self._llm: dict[str, str] = {}       # 模型调用 run_id -> thread_id
        self._tool: dict[str, str] = {}      # 工具调用 run_id -> thread_id

    @staticmethod
    def _tid(meta: dict | None) -> str | None:
        return (meta or {}).get("thread_id")

    def on_chain_start(self, serialized, inputs, *, run_id, parent_run_id=None,
                       metadata=None, **kw):
        tid = self._tid(metadata)
        if parent_run_id is not None or not tid:
            return
        self._root[str(run_id)] = tid
        typed = _last_typed_text(inputs)
        _start_turn(tid, typed)
        text = typed or _last_posted_text(inputs)
        extra = {"resume": True} if type(inputs).__name__ == "Command" else {}
        loop_events.emit("run_started", tid, run_id=run_id, input=loop_events.preview(text), engine=self.engine,
                         loop=agent_loop(), model=os.environ.get("LLM_MODEL"), **extra)
        if text:
            loop_events.emit("message", tid, run_id=run_id, role="user", text=loop_events.preview(text))

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kw):
        self._llm[str(run_id)] = self._tid(metadata)
        loop_events.emit("step", self._tid(metadata), step=(metadata or {}).get("langgraph_step"),
                         run_id=run_id, node=(metadata or {}).get("langgraph_node"),
                         limit=SETTINGS.recursion_limit, input_messages=len(messages[0]) if messages else 0)

    def on_llm_end(self, response, *, run_id, **kw):
        try:
            gen = response.generations[0][0]
            msg = getattr(gen, "message", None)
            calls = [c.get("name") for c in (getattr(msg, "tool_calls", None) or [])]
            text = gen.text if hasattr(gen, "text") else ""
            loop_events.emit("message", self._llm.pop(str(run_id), None), run_id=run_id, role="assistant",
                             text=loop_events.preview(text), tool_calls=calls)
        except Exception as exc:
            _log.debug("模型答复没记进事件日志：%s", exc)

    def on_tool_start(self, serialized, input_str, *, run_id, metadata=None, **kw):
        self._tool[str(run_id)] = self._tid(metadata)
        name = (serialized or {}).get("name") or kw.get("name")
        loop_events.emit("tool_proposed", self._tid(metadata), step=(metadata or {}).get("langgraph_step"),
                         run_id=run_id, tool=name,
                         # 命令要能在任务卡里看全，其余参数只留预览
                         input=loop_events.preview(input_str, COMMAND_PREVIEW_CHARS if name == "sandbox_exec" else PREVIEW_CHARS),
                         **({"tool_call_id": kw["tool_call_id"]} if kw.get("tool_call_id") else {}))

    def on_tool_end(self, output, *, run_id, **kw):
        tid = self._tool.pop(str(run_id), None)
        text = getattr(output, "content", output)
        text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
        loop_events.emit("tool_executed", tid, run_id=run_id, ok=True,
                         bytes=len(text.encode()), output=loop_events.preview(text))

    def on_tool_error(self, error, *, run_id, **kw):
        tid = self._tool.pop(str(run_id), None)
        name = type(error).__name__
        if name in INTERRUPTS:
            loop_events.emit("interrupted", tid, run_id=run_id, kind=name)
        else:
            loop_events.emit("tool_executed", tid, run_id=run_id, ok=False,
                             error=loop_events.preview(f"{name}: {error}"))

    def on_chain_end(self, outputs, *, run_id, parent_run_id=None, **kw):
        tid = self._root.pop(str(run_id), None)
        if tid is not None:
            loop_events.emit("run_finished", tid, run_id=run_id, outcome="succeeded")
            _tell_open_pages(tid)

    def on_chain_error(self, error, *, run_id, parent_run_id=None, **kw):
        tid = self._root.pop(str(run_id), None)
        if tid is None:
            return
        name = type(error).__name__
        if name == "GraphRecursionError":
            loop_events.emit("step_limit", tid, run_id=run_id, phase="hit",
                             limit=SETTINGS.recursion_limit)
            loop_events.emit("run_finished", tid, run_id=run_id, outcome="step_limit",
                             error=loop_events.preview(str(error)))
        elif name in INTERRUPTS:
            loop_events.emit("run_finished", tid, run_id=run_id, outcome="interrupted")
        elif name == "CancelledError":
            loop_events.emit("run_finished", tid, run_id=run_id, outcome="cancelled")
        else:
            loop_events.emit("run_finished", tid, run_id=run_id, outcome="failed",
                             error=loop_events.preview(f"{name}: {error}"))
        _tell_open_pages(tid)
