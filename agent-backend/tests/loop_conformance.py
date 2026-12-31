#!/usr/bin/env python3
"""Agent Loop Spec 一致性检查（雏形）—— docs/agent-loop-spec.md 的可执行部分。

用假模型 + 假 VM provider 驱动真实的 loop 代码（agent.graph 里的
_exec_gate 与 create_react_agent 同款装配），断言 loop.spec.yaml 里
钉死的硬不变量 INV-01…INV-06，并用 spec 内的 JSON Schema 校验
spec 自带的真实实例（T0）与运行时现抓的 interrupt 负载（T2）。

跑法（不需要 PG、不需要网络、不需要真模型）：
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/loop_conformance.py

环境处理：import agent.graph 之前先摘掉 DATABASE_URL / LLM_* / VM_BACKEND，
让查库快速失败——这同时让 T7 能验
「登记库不可达时写动作一律拒绝」。
结束时用 os._exit 收尾：
正常退出时它会让解释器收尾刷屏，与检查结果无关。
"""
import hashlib
import itertools
import json
import os
import sys

# --- 环境摘净 + 路径（必须在 import agent.graph 之前） ---
for _k in ("DATABASE_URL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL",
           "VM_BACKEND", "DECIDE_PROVIDERS", "MCP_CONFIG"):
    os.environ.pop(_k, None)
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "src"))

import yaml  # noqa: E402
import jsonschema  # noqa: E402
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage, message_to_dict  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.errors import GraphRecursionError  # noqa: E402
from langgraph.prebuilt import create_react_agent  # noqa: E402
from langgraph.types import Command  # noqa: E402

from agent.common import runctx
from agent.nodes import engines  # noqa: E402
from agent.policy import gate as G  # noqa: E402  （真实 loop 代码，被测对象）

SPEC_PATH = os.path.join(_HERE, "..", "src", "agent", "nodes", "loop.spec.yaml")
SPEC = yaml.safe_load(open(SPEC_PATH, encoding="utf-8"))
SCHEMAS = SPEC["schemas"]

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  —— {detail}" if detail else ""))


class FakeModel(GenericFakeChatModel):
    """脚本化假模型。langchain_core 1.9 的 GenericFakeChatModel.bind_tools
    直接抛 NotImplementedError，这里覆写成原样返回自己——create_react_agent
    只需要 bind_tools 能返回一个可调用的模型。"""

    def bind_tools(self, tools, **kwargs):
        return self


def tc_ai(name, args, cid):
    return AIMessage(content="", tool_calls=[
        {"name": name, "args": args, "id": cid, "type": "tool_call"}])


# 被闸工具：结构照抄 graph.py 里 sandbox_exec 的闸门摆位（先 gate、放行才执行）
BODY = []


@tool
def gated_exec(command: str) -> str:
    """受闸执行（与 tools/spec.py 套闸门的顺序一致：先过闸门）。"""
    gate = G.exec_gate("sandbox_exec", command, "write")
    if gate:
        return gate
    BODY.append(command)
    return "ran: " + command


def t0_spec_examples():
    pairs = [
        ("approval_request_gate_real", "approval_request_gate"),
        ("approval_request_message_real", "approval_request_message"),
        ("subconversation_real", "subconversation_record"),
        ("fork_real", "fork_record"),
    ]
    for ex_name, schema_name in pairs:
        inst = SPEC["examples"][ex_name]["value"]
        try:
            jsonschema.validate(inst, SCHEMAS[schema_name])
            check(f"T0 spec 实例 {ex_name} 过 schema {schema_name}", True)
        except jsonschema.ValidationError as e:
            check(f"T0 spec 实例 {ex_name} 过 schema {schema_name}", False, str(e)[:200])


def t1_sealed_gate():
    BODY.clear()
    G.effective_level = lambda: "sealed"  # noqa: E731
    model = FakeModel(messages=iter([
        tc_ai("gated_exec", {"command": "echo hi"}, "c1"),
        AIMessage(content="final"),
    ]))
    agent = create_react_agent(model, tools=[gated_exec], checkpointer=MemorySaver())
    r = agent.invoke({"messages": [{"role": "user", "content": "go"}]},
                     config={"configurable": {"thread_id": "t1"}})
    tool_msgs = [m for m in r["messages"] if m.type == "tool"]
    check("T1 INV-01 sealed 档执行体零运行", BODY == [], f"BODY={BODY}")
    check("T1 INV-01 拒绝理由回填且 run 正常结束",
          bool(tool_msgs) and "sealed" in tool_msgs[0].content
          and r["messages"][-1].content == "final")
    return r


def t2_ask_gate_interrupt():
    BODY.clear()
    saved = []
    G.effective_level = lambda: "ask"  # noqa: E731
    G.standing_approval = lambda sha: False
    G.remember_approval = lambda sha, action, content, scope: saved.append((sha, action, scope)) or 1
    model = FakeModel(messages=iter([
        tc_ai("gated_exec", {"command": "echo hi"}, "c1"),
        AIMessage(content="final2"),
    ]))
    agent = create_react_agent(model, tools=[gated_exec], checkpointer=MemorySaver())
    cfg = {"configurable": {"thread_id": "t2"}}
    r1 = agent.invoke({"messages": [{"role": "user", "content": "go"}]}, config=cfg)
    intr = r1.get("__interrupt__") or []
    payload = intr[0].value if intr else {}
    expect_hash = hashlib.sha256("echo hi".encode()).hexdigest()
    check("T2 INV-02 ask 档先 interrupt、执行体未动",
          bool(intr) and BODY == [], f"BODY={BODY}")
    try:
        jsonschema.validate(payload, SCHEMAS["approval_request_gate"])
        schema_ok, schema_err = True, ""
    except jsonschema.ValidationError as e:
        schema_ok, schema_err = False, str(e)[:200]
    check("T2 INV-02 interrupt 负载过 spec schema", schema_ok, schema_err)
    check("T2 INV-02 hash == sha256(content)",
          payload.get("hash") == expect_hash, payload.get("hash", "")[:16])
    r2 = agent.invoke(Command(resume={"decision": "approve"}), config=cfg)
    check("T2 INV-02 批准后执行体恰好运行一次、批文同 hash 落库一次、没说范围就是只这一次",
          BODY == ["echo hi"] and saved == [(expect_hash, "sandbox_exec", "once")]
          and r2["messages"][-1].content == "final2",
          f"BODY={BODY} saved={saved}")


def t3_termination_final_answer():
    model = FakeModel(messages=iter([AIMessage(content="直接答完")]))
    agent = create_react_agent(model, tools=[gated_exec], checkpointer=MemorySaver())
    r = agent.invoke({"messages": [{"role": "user", "content": "问一句"}]},
                     config={"configurable": {"thread_id": "t3"}})
    check("T3 INV-04 无 tool_calls 的回复即终止（succeeded）",
          r["messages"][-1].content == "直接答完" and "__interrupt__" not in r)


def t4_step_cap():
    calls = {"n": 0}

    @tool
    def ping(x: str) -> str:
        """无闸小工具，只为让模型无限调下去。"""
        calls["n"] += 1
        return "pong"

    counter = itertools.count(1)

    def gen():
        while True:
            yield tc_ai("ping", {"x": "1"}, f"c{next(counter)}")

    agent = create_react_agent(FakeModel(messages=gen()), tools=[ping],
                               checkpointer=MemorySaver())
    try:
        agent.invoke({"messages": [{"role": "user", "content": "go"}]},
                     config={"configurable": {"thread_id": "t4"},
                             "recursion_limit": 9})
        check("T4 INV-04 步数上限触发终止", False, "invoke 居然正常返回")
    except GraphRecursionError:
        check("T4 INV-04 步数上限触发 GraphRecursionError 且执行次数有界",
              0 < calls["n"] <= 5, f"recursion_limit=9 时工具执行 {calls['n']} 次")


def t5_message_pairing(state):
    dicts = [message_to_dict(m) for m in state["messages"]]
    proposed, answered = [], {}
    for d in dicts:
        data = d.get("data") or {}
        if d["type"] == "ai":
            proposed += [tc["id"] for tc in (data.get("tool_calls") or [])]
        elif d["type"] == "tool":
            answered[data.get("tool_call_id")] = answered.get(data.get("tool_call_id"), 0) + 1
    ok = all(answered.get(pid) == 1 for pid in proposed) and len(proposed) > 0
    check("T5 INV-03 每个 tool_call 恰配一条 ToolMessage", ok,
          f"proposed={proposed} answered={answered}")


class FakeProvider:
    """假 VM provider：只实现 loop 实际调到的面（name + exec）。"""
    name = "sprites"
    files_apart = staticmethod(lambda cell: False)

    def __init__(self):
        self.exec_calls = []

    def exec(self, cell, command, session=None, timeout=15):
        self.exec_calls.append((cell, command, session))
        return {"exit": 0, "output": "fake-output", "ms": 7}


def t6_provider_boundary():
    from agent.compute import cells, forks, vmops, vmprovider
    from agent.tools.registry import TOOLS
    fake = FakeProvider()
    vmprovider.get_provider = lambda: fake
    seen = []
    vmops._authorize = lambda *a: seen.append(a[:3])
    forks.awake = cells.touch = lambda *a: None
    G.effective_level = lambda: "full"  # noqa: E731
    run = next(t for t in TOOLS if t.name == "sandbox_exec")
    out = run.invoke({"command": "echo hi"})
    check("T6 INV-05 换 provider 不改上层：先授权审计，再经 provider.exec，结果形状合规",
          seen == [(fake.name, "sandbox_exec", "main")] and fake.exec_calls == [("sandbox", "echo hi", "main@")]   # 窗口按对话分开，这里没有对话
         
          and "fake-output" in out and "[exit=0 · 7ms · session=main · env=main]" in out,
          out.replace("\n", " ")[:120])
    vmops._authorize = lambda *a: "没有得到批准"
    out = run.invoke({"command": "echo no"})
    check("T6 INV-05 授权没过，provider 一次都不碰", "没有得到批准" in out and len(fake.exec_calls) == 1, out)


def t7_level_fail_closed():
    # import 时已摘掉 DATABASE_URL 且未打任何补丁的原始函数才算数；
    # 前面的用例改过 G.effective_level，这里重新加载一份原函数。
    import importlib
    importlib.reload(G)
    BODY.clear()
    out = gated_exec.invoke({"command": "echo hi"})
    check("T7 INV-06 登记库不可达时查不到等级，按拒绝处理",
          G.effective_level() is None and "level_unavailable" in out and not BODY, out)


def t8_gate_events_and_switch():
    """新增（对照表 §事件日志 / §开关）：omb 开启时闸门裁决进统一事件日志；开关选对实现。"""
    import tempfile
    from pathlib import Path
    from agent.common import loop_events
    loop_events._FILE = Path(tempfile.mkdtemp(prefix="conf-ev-")) / "ev.jsonl"
    old_on = runctx.EVENTS_ON
    runctx.EVENTS_ON = True
    try:
        BODY.clear()
        G.effective_level = lambda: "sealed"  # noqa: E731
        ag = create_react_agent(FakeModel(messages=iter([
            tc_ai("gated_exec", {"command": "echo hi"}, "c1"), AIMessage(content="f")])),
            tools=[gated_exec], checkpointer=MemorySaver())
        ag.invoke({"messages": [{"role": "user", "content": "go"}]},
                  config={"configurable": {"thread_id": "t8a"}})
        a = [r for r in loop_events.tail("t8a") if r["kind"] == "tool_gated"]
        check("T8 sealed 拒绝写入 tool_gated(deny)",
              len(a) == 1 and a[0]["payload"]["verdict"] == "deny" and a[0]["payload"]["action"] == "sandbox_exec",
              json.dumps(a[0], ensure_ascii=False)[:150] if a else "")
        G.effective_level = lambda: "ask"  # noqa: E731
        G.standing_approval = lambda sha: False
        G.remember_approval = lambda sha, action, content, scope: 1
        ag = create_react_agent(FakeModel(messages=iter([
            tc_ai("gated_exec", {"command": "echo hi"}, "c1"), AIMessage(content="f")])),
            tools=[gated_exec], checkpointer=MemorySaver())
        cfg = {"configurable": {"thread_id": "t8b"}}
        ag.invoke({"messages": [{"role": "user", "content": "go"}]}, config=cfg)
        ag.invoke(Command(resume={"decision": "approve"}), config=cfg)
        vs = [r["payload"]["verdict"] for r in loop_events.tail("t8b") if r["kind"] == "tool_gated"]
        check("T8 ask 档：先 ask、批准后 allow(owner_approved)，顺序正确", vs[:1] == ["ask"] and vs[-1] == "allow", f"verdicts={vs}")
        os.environ["AGENT_LOOP"] = "omb"
        omb = engines.build_agent(FakeModel(messages=iter([AIMessage(content="x")])), [gated_exec], "p")
        os.environ["AGENT_LOOP"] = "legacy"
        old = engines.build_agent(FakeModel(messages=iter([AIMessage(content="x")])), [gated_exec], "p")
        check("T9 AGENT_LOOP 开关：omb 带显式 recursion_limit，legacy 保持旧装配",
              omb.config.get("recursion_limit") is not None and not (old.config or {}).get("recursion_limit"),
              f"omb={omb.config.get('recursion_limit')} legacy={(old.config or {}).get('recursion_limit')}")
    finally:
        runctx.EVENTS_ON = old_on
        os.environ.pop("AGENT_LOOP", None)


def main():
    print(f"loop.spec.yaml: version {SPEC['spec']['version']}，"
          f"不变量 {len(SPEC['invariants'])} 条，超时常量 {len(SPEC['policies']['timeouts'])} 项")
    t0_spec_examples()
    state1 = t1_sealed_gate()
    t2_ask_gate_interrupt()
    t3_termination_final_answer()
    t4_step_cap()
    t5_message_pairing(state1)
    t6_provider_boundary()
    t7_level_fail_closed()
    t8_gate_events_and_switch()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n== {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS"
          + (f"，失败：{[f[0] for f in failed]}" if failed else "，全过"))
    sys.stdout.flush()
    os._exit(1 if failed else 0)


if __name__ == "__main__":
    main()
