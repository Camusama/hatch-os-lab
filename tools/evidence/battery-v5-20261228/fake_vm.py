"""给模型检查脚本用：闸门一律放行、VM 是假的，不会叫醒或碰到真的那台。
在 sys.path 里有 agent-backend/src 之后 import，再调 install(每条命令的输出)。"""


def install(output) -> None:
    from agent.compute import cells, forks, vmops
    from agent.policy import gate
    result = lambda *a, **k: {"output": output(), "exit": 0, "ms": 40}
    gate.exec_gate = lambda *a, **k: None
    forks.awake = lambda env: None
    cells.touch = lambda *a, **k: None
    vmops.execute = vmops.run_skill = result
    vmops.skills = lambda: {"skills": [{"name": "weather.py", "bytes": 900}]}
