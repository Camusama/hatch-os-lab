"""复制一台 VM 出来用的工具。机器与登记的活在 agent/compute/forks.py。"""
import json
from typing import Annotated

from langchain_core.tools import InjectedToolArg, tool

from agent.compute import computes, forks, vmops
from agent.policy import approval
from agent.policy import approval
from agent.tools import spec


@tool
@spec.declare("write", content=lambda name, from_checkpoint, env, **_: vmops.content_of(
                  "vm_fork", {"name": name, "checkpoint": from_checkpoint.strip()}, env),
              precheck=lambda from_checkpoint, **_: forks.precheck(from_checkpoint, computes.machine_env()), pin=computes.pin_machine,
              track=("fork", lambda name="", from_checkpoint="", **_: f"fork 沙箱 {name}"[:200],
                     lambda out: out.startswith("已建好独立沙箱")))
def fork_sandbox(name: str, from_checkpoint: str = "", env: Annotated[str, InjectedToolArg] = "main") -> str:
    """把这条对话用的那台机器（HatchOS VM 或 Sprites，E2B 没有这个功能）克隆出一套独立的（独立容器 + 独立的 /workspace 与 /skills），
    与主沙箱互不影响，适合拿来试有风险的改动或给子对话单独用。
    from_checkpoint 填 list_checkpoints 里 sandbox 的检查点 id；留空 = 主沙箱当前的文件。
    只复制文件，不复制运行中的进程。返回 fork id，之后把它当 env 参数传给
    sandbox_exec / run_skill，或当 sandbox_env 传给 spawn_subconversation。
    用完要 drop_fork，它会一直占着内存和磁盘。"""
    return forks.create(name, from_checkpoint, env)


@tool
@spec.declare("read")
def list_forks() -> str:
    """列出 fork 出来的沙箱（最近 20 个）：id、名字、来源检查点、状态、创建与删除时间。"""
    rows = forks.recent()
    if not rows:
        return "没有 fork 过沙箱。"
    return "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)


@tool
@spec.declare("write", content=lambda fork_id, **_: approval.action_content("vm_fork_drop", {"fork_id": fork_id}),
              precheck=lambda fork_id, **_: forks.drop_precheck(fork_id))
def drop_fork(fork_id: str) -> str:
    """删掉一个 fork 沙箱：容器和它的 /workspace、/skills 全部删除，不能恢复。
    主沙箱不受影响。"""
    return forks.drop(fork_id)
