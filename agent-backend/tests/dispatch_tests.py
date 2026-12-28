#!/usr/bin/env python3
"""派单模式的离线测试（护栏、批次唤醒条件、送达顺序）。不连 PG / 网络：
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/dispatch_tests.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from langchain_core.tools import StructuredTool, tool  # noqa: E402

from agent import dispatch as D  # noqa: E402

BAD = 0


def check(name, ok):
    global BAD
    BAD += not ok
    print(("PASS  " if ok else "FAIL  ") + name)


@tool
def sandbox_exec(command: str) -> str:
    """跑命令。"""
    return "ran:" + command


@tool
def list_skills() -> str:
    """列技能。"""
    return "skills"


async def _mcp(x: str):
    return "mcp:" + x, {"raw": x}


mcp = StructuredTool.from_function(coroutine=_mcp, name="mcp_probe", description="d",
                                   response_format="content_and_artifact")
scope = {"tid": "t1"}
blocked = []
D.guard_tools([sandbox_exec, list_skills, mcp], {"mcp_probe"}, lambda: scope["tid"],
              lambda: blocked.append(1))

D.turn_started("t1", "帮我算个数")
outs = [sandbox_exec.invoke({"command": str(i)}) for i in range(D.BUDGET + 1)]
check("预算内照常执行", outs[:D.BUDGET] == [f"ran:{i}" for i in range(D.BUDGET)])
check("超预算不执行并要求派单", "dispatch_required" in outs[-1] and "ran" not in outs[-1] and blocked == [1])
check("只读类工具不受限", list_skills.invoke({}) == "skills")
check("异步 MCP 工具同样受限", "dispatch_required" in asyncio.run(mcp.ainvoke({"x": "a"})))
D.turn_started("t1", "再来")
check("新一轮清零", sandbox_exec.invoke({"command": "x"}) == "ran:x")
check("异步 MCP 工具放行时返回原结果", asyncio.run(mcp.ainvoke({"x": "a"})) == "mcp:a")
D.turn_started("t1", "别派了，就在这里做")
check("用户说别派就不限", all(sandbox_exec.invoke({"command": "x"}) == "ran:x" for _ in range(9)))
D.turn_started("t1", "")
check("审批后续跑沿用豁免", all(sandbox_exec.invoke({"command": "x"}) == "ran:x" for _ in range(9)))
scope["tid"] = ""
check("子对话不受限", all(sandbox_exec.invoke({"command": "x"}) == "ran:x" for _ in range(9)))

ok = ("done", True, False, True)
check("全部结束且已写回 → 唤醒", D.batch_ready([ok, ("failed", True, False, True)]))
check("还有在跑的 → 不唤醒", not D.batch_ready([ok, ("running", False, False, True)]))
check("还有没写回的 → 不唤醒", not D.batch_ready([ok, ("done", False, False, True)]))
check("已唤醒过 → 不再唤醒", not D.batch_ready([("done", True, True, True)]))
check("全被叫停 → 不唤醒", not D.batch_ready([("cancelled", True, False, True)]))
check("都不要唤醒 → 不唤醒", not D.batch_ready([("done", True, False, False)]))
check("唤醒消息带前缀与结果", D.wake_text([("sub-1", "查", "done", "42")]).startswith(D.WAKE_PREFIX))
sys.exit(1 if BAD else 0)
