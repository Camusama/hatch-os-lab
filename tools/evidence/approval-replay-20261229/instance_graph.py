"""一次性实例的图：真循环（ENGINE=langgraph 或 toolcall）、真闸门、真批文表；模型按剧本依次要跑三条命令，执行一次记一行。"""
import os
from typing import Any
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from agent import loop_omb, toolcall_loop
from agent.policy import gate

@tool
def run(cmd: str, config: RunnableConfig) -> str:
    """跑命令"""
    env = "host" if "本地" in cmd else "external"
    if (no := gate.exec_gate("run", f"[env={env}] {cmd}", env)) is not None:
        return no
    with open(os.environ["RAN"], "a") as f: f.write(cmd + "\n")
    return "跑完了 " + cmd

class Script(BaseChatModel):
    def bind_tools(self, tools, **k): return self
    @property
    def _llm_type(self): return "script"
    def _generate(self, messages, stop=None, run_manager=None, **k: Any):
        start = next(i for i in range(len(messages) - 1, -1, -1) if messages[i].type == "human")
        name, done = messages[start].content, sum(m.type == "tool" for m in messages[start:])
        calls = []
        if name.startswith("并排"):
            if not done: calls = [{"name": "run", "args": {"cmd": f"{name}-{i}"}, "id": f"c{i}", "type": "tool_call"} for i in (1, 2)]
        elif done < 3: calls = [{"name": "run", "args": {"cmd": f"{name}-{done + 1}"}, "id": f"c{done}", "type": "tool_call"}]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="" if calls else "完", tool_calls=calls))])

if os.environ["ENGINE"] == "toolcall": graph = toolcall_loop.ToolCallLoop(Script(), [run], "x").compile("toolcall")
else: graph = loop_omb.build_agent(Script(), [run], "x")
