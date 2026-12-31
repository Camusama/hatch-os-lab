"""进程内的编排服务替身：真的图、真的检查点、真的停住与续跑，只有模型是脚本。给 dialog_db_tests 用。"""
import threading
import time
import urllib.error
import uuid

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from agent.clients import lg_client


class Scripted(GenericFakeChatModel):
    """reply(messages) → 一段文字，或 (工具名, 参数) 的列表。"""
    reply: object
    messages: object = iter(())

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        out = self.reply(messages)
        msg = AIMessage(out) if isinstance(out, str) else AIMessage("", tool_calls=[
            {"name": n, "args": a_, "id": uuid.uuid4().hex, "type": "tool_call"} for n, a_ in out])
        return ChatResult(generations=[ChatGeneration(message=msg)])


class FakeServer:
    def __init__(self, engine, reply, tools):
        g = engine.build(Scripted(reply=reply), tools, "提示")
        g = getattr(g, "bound", g)
        g.checkpointer = MemorySaver()
        self.graph, self.runs, self.posted = g, {}, []
        self.lock = threading.Lock()
        lg_client.request = self.request

    def conf(self, tid, extra=None):
        return {"configurable": {"thread_id": tid, **(extra or {})}, "recursion_limit": 40}

    def request(self, method, path, obj=None, timeout=30):
        parts = path.split("?")[0].strip("/").split("/")
        if parts == ["threads"]:
            tid = obj.get("thread_id") or uuid.uuid4().hex
            self.runs.setdefault(tid, [])
            return {"thread_id": tid}
        tid, what = parts[1], parts[2]
        if what == "state" and method == "GET":
            st = self.graph.get_state(self.conf(tid))
            return {"values": {"messages": [m.model_dump() for m in st.values.get("messages", [])]},
                    "interrupts": [{"id": i.id, "value": i.value} for i in st.interrupts]}
        if what == "state":
            self.posted.append((tid, "state", obj))
            self.graph.update_state(self.conf(tid), obj["values"], as_node=obj.get("as_node", "agent" if "agent" in self.graph.nodes else "model"))
            return {}
        runs = self.runs.setdefault(tid, [])
        if method == "GET" and len(parts) == 3:
            return [dict(r) for r in reversed(runs)]
        if method == "GET":
            found = next((dict(r) for r in runs if r["run_id"] == parts[3]), None)
            if not found:
                raise urllib.error.HTTPError(path, 404, "没有这一轮", {}, None)
            return found
        if parts[-1] == "cancel":
            return {}
        if obj.get("multitask_strategy") == "reject" and any(r["status"] in ("pending", "running") for r in runs):
            raise urllib.error.HTTPError(path, 409, "busy", {}, None)
        self.posted.append((tid, "run", obj))
        run = {"run_id": uuid.uuid4().hex, "status": "pending"}
        before = runs[-1] if runs else None
        runs.append(run)
        threading.Thread(target=self._go, args=(tid, run, before, obj), daemon=True).start()
        return dict(run)

    def _go(self, tid, run, before, obj):
        while before and before["status"] in ("pending", "running"):   # 同一条线程上排队
            time.sleep(0.01)
        run["status"] = "running"
        given = Command(resume=obj["command"]["resume"]) if obj.get("command") else obj["input"]
        try:
            self.graph.invoke(given, self.conf(tid, {**(obj.get("config") or {}).get("configurable", {}), "run_id": run["run_id"]}))
            run["status"] = "success"
        except Exception as exc:
            print("run 出错", type(exc).__name__, exc)
            run["status"] = "error"
